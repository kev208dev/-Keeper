import cv2
import numpy as np
from keeper.live_overlay import MotionOverlay
from keeper.video_analysis import OverlaySnapshot
from keeper.pose import PersonPose, Keypoint


def test_live_frame_requires_auth_and_isolates_stores(store, make_store):
    path='/ingest/cameras/cam-01/live-frame'
    _, encoded=cv2.imencode('.jpg', np.zeros((16,16,3),np.uint8))
    data=encoded.tobytes()
    assert store.client.post(path,content=data).status_code==401
    assert store.client.post(path,content=data,headers={'X-Device-Key':store.device_key}).status_code==204
    response=store.client.get('/api/cameras/cam-01/live-frame',headers=store.login())
    assert response.content==data
    assert response.headers['cache-control']=='no-store'
    other=make_store('other')
    assert store.client.get('/api/cameras/cam-01/live-frame',headers=other.login()).status_code==404


def test_joints_follow_frame_translation_and_expire():
    rng=np.random.default_rng(42)
    image=rng.integers(0,256,(360,640,3),dtype=np.uint8)
    gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
    pose=PersonPose((Keypoint('nose',200,150,1),))
    snapshot=OverlaySnapshot({1:(150,100,100,200,1)}, {1:pose},frozenset(),{1:0})
    moved=cv2.warpAffine(image,np.float32([[1,0,6],[0,1,3]]),(640,360))
    flow=MotionOverlay()
    packet=(snapshot,gray,0)
    result=flow.update(moved,packet,.1)
    point=result.poses[1].keypoints[0]
    assert abs(point.x-206)<1
    assert abs(point.y-153)<1
    assert flow.update(moved,packet,2) is None
