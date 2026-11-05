"""Move measured joints with optical flow between neural-network observations."""
from dataclasses import replace
import cv2
import numpy as np
from .pose import PersonPose


class MotionOverlay:
    def __init__(self):
        self.packet = None
        self.gray = None
        self.snapshot = None

    def update(self, frame, packet, at_seconds):
        gray = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (640, 360))
        if packet is not self.packet:
            self.packet = packet
            self.snapshot, reference, self.observed_at = packet
            self.gray = reference
        if at_seconds - self.observed_at > 1.0:
            return None
        sx, sy = frame.shape[1] / 640, frame.shape[0] / 360
        poses = {}
        boxes = dict(self.snapshot.visible)
        for track_id, pose in self.snapshot.poses.items():
            points = np.float32([[[p.x / sx, p.y / sy]] for p in pose.keypoints])
            moved, valid, _ = cv2.calcOpticalFlowPyrLK(self.gray, gray, points, None, winSize=(25,25), maxLevel=3)
            if moved is None:
                continue
            back, back_valid, _ = cv2.calcOpticalFlowPyrLK(gray, self.gray, moved, None, winSize=(25,25), maxLevel=3)
            if back is None:
                continue
            good = (valid[:,0] > 0) & (back_valid[:,0] > 0) & (np.linalg.norm(back[:,0]-points[:,0],axis=1)<2)
            poses[track_id] = PersonPose(tuple(replace(p, x=float(moved[i,0,0]*sx), y=float(moved[i,0,1]*sy), score=p.score if good[i] else 0) for i,p in enumerate(pose.keypoints)))
            if good.any() and track_id in boxes:
                delta=np.median((moved[:,0]-points[:,0])[good],axis=0)
                x,y,w,h,score=boxes[track_id]
                boxes[track_id]=(int(x+delta[0]*sx),int(y+delta[1]*sy),w,h,score)
        self.snapshot=replace(self.snapshot,poses=poses,visible=boxes)
        self.gray=gray
        return self.snapshot
