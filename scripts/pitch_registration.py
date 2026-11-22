"""Register measurement ROIs, leaving the displayed source image unwarped.

This is a local handheld-footage calibration aid, not a fixed-CCTV validation.
Failed registration produces unknown door states rather than an opening.
"""
from dataclasses import replace
import cv2
import numpy as np
from keeper.appliances import ApplianceMonitor, CameraMotionGuard, roi_change_score, occlusion_fraction


class RoiRegistration:
    def __init__(self,region=None,exclude=()):
        self.orb=cv2.ORB_create(nfeatures=2500)
        self.reference=None
        self.points=None
        self.descriptors=None
        self.last_matrix=np.eye(3)
        self.good=False
        self.region=region
        self.exclude=exclude

    def align(self,frame,people):
        gray=cv2.cvtColor(cv2.resize(frame,(960,540)),cv2.COLOR_BGR2GRAY)
        mask=None
        if self.region is not None:
            mask=np.zeros(gray.shape,np.uint8)
            x1,y1,x2,y2=self.region
            mask[max(0,y1//2):min(540,y2//2),max(0,x1//2):min(960,x2//2)]=255
            for x1,y1,x2,y2 in self.exclude:
                mask[max(0,y1//2):min(540,y2//2),max(0,x1//2):min(960,x2//2)]=0
        points,descriptors=self.orb.detectAndCompute(gray,mask)
        if self.reference is None:
            self.reference=gray
            self.points,self.descriptors=points,descriptors
        if descriptors is None or self.descriptors is None:
            self.good=False
            return frame,list(people),None
        pairs=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(descriptors,self.descriptors,k=2)
        matches=[a for pair in pairs if len(pair)==2 for a,b in [pair] if a.distance<0.7*b.distance]
        if len(matches)<30:
            self.good=False
            return frame,list(people),None
        current=np.float32([points[m.queryIdx].pt for m in matches])
        reference=np.float32([self.points[m.trainIdx].pt for m in matches])
        affine,inliers=cv2.estimateAffinePartial2D(current,reference,method=cv2.RANSAC,ransacReprojThreshold=2.5)
        if affine is None or inliers.sum()<25 or inliers.mean()<0.4:
            self.good=False
            return frame,list(people),None
        matrix=np.vstack([affine,[0,0,1]])
        matrix[:2,2]*=2
        scale=np.hypot(matrix[0,0],matrix[0,1])
        if not 0.8<scale<1.25:
            self.good=False
            return frame,list(people),None
        self.good=True
        self.last_matrix=matrix
        aligned=cv2.warpPerspective(frame,matrix,(frame.shape[1],frame.shape[0]))
        aligned_people=[]
        for x,y,w,h,score in people:
            box=project_box((x,y,x+w,y+h),matrix)
            aligned_people.append((box[0],box[1],box[2]-box[0],box[3]-box[1],score))
        return aligned,aligned_people,matrix


def project_box(box,matrix):
    x1,y1,x2,y2=box
    corners=np.float32([[[x1,y1],[x2,y1],[x2,y2],[x1,y2]]])
    moved=cv2.perspectiveTransform(corners,matrix)[0]
    return (int(moved[:,0].min()),int(moved[:,1].min()),int(moved[:,0].max()),int(moved[:,1].max()))


class RegisteredAppliances:
    def __init__(self,setup):
        self.original_setup=setup
        self.monitors=[ApplianceMonitor(replace(setup,appliances=(a,))) for a in setup.appliances]
        self.registrations=[RoiRegistration(a.box,[d.box for d in a.doors]) for a in setup.appliances]
        self.matrices=[None]*len(setup.appliances)

    @property
    def setup(self):
        appliances=[]
        for a,matrix in zip(self.original_setup.appliances,self.matrices):
            if matrix is None:
                appliances.append(a)
            else:
                inverse=np.linalg.inv(matrix)
                appliances.append(replace(a,box=project_box(a.box,inverse),doors=tuple(replace(d,box=project_box(d.box,inverse)) for d in a.doors)))
        return replace(self.original_setup,appliances=tuple(appliances))

    @property
    def latest(self):return {k:v for monitor in self.monitors for k,v in monitor.latest.items()}
    @property
    def changes(self):return [o for monitor in self.monitors for o in monitor.changes]
    def summary(self):return tuple(self.latest.values())

    def observe(self,frame,people,at_seconds,camera_moved=False):
        observations,alerts=[],[]
        boxes=list(people)
        for i,(registration,monitor) in enumerate(zip(self.registrations,self.monitors)):
            aligned,aligned_boxes,matrix=registration.align(frame,boxes)
            self.matrices[i]=matrix
            found,opened=monitor.observe(aligned,aligned_boxes,at_seconds,camera_moved=matrix is None)
            observations.extend(found)
            alerts.extend(opened)
        return observations,alerts

class RegisteredFixture:
    def __init__(self,watch):
        self.watch=watch
        self.registration=RoiRegistration()
        self.diagnostics=[]

    @property
    def emitted(self):return self.watch.emitted
    def rearm(self):self.watch.rearm()
    def observe(self,frame,people,at_seconds):
        ids=list(people)
        aligned,boxes,matrix=self.registration.align(frame,list(people.values()))
        if matrix is None:return None
        result=self.watch.observe(aligned,dict(zip(ids,boxes)),at_seconds)
        if self.watch.baseline is not None:
            x1,y1,x2,y2=self.watch.box
            gray=cv2.cvtColor(aligned[y1:y2,x1:x2],cv2.COLOR_BGR2GRAY)
            score=roi_change_score(self.watch.baseline.astype(np.uint8),gray,self.watch.mask)
            covered=occlusion_fraction(self.watch.box,boxes,self.watch.mask)
            self.diagnostics.append({"t":at_seconds,"score":score,"covered":covered,"interacting":self.watch._interacting_track})
        return result
