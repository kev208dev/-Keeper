import numpy as np
import pytest

from keeper.pose import (
    COCO_KEYPOINTS,
    PostureConfig,
    RtmPoseEstimator,
    assess_posture,
    validate_pose_for_box,
)
from keeper.video_analysis import (
    BehaviorDetectionConfig,
    BehaviorDetector,
    CentroidTracker,
    associate_poses,
)

from .video_fixtures import BoxPoseEstimator, pose_in_box


def test_joints_follow_their_own_track_when_detection_order_changes():
    tracker = CentroidTracker()
    estimator = BoxPoseEstimator()
    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    left, right = (20, 40, 40, 120, 0.9), (220, 40, 40, 120, 0.9)

    first = [left, right]
    visible = tracker.update(first, estimator.estimate(frame, first))
    poses = associate_poses(tracker, visible, estimator.estimate(frame, first))
    assert poses[1].get("nose", 0.3).x < 100 and poses[2].get("nose", 0.3).x > 200

    # The detector now lists the people in the opposite order and both moved a little.
    moved_left, moved_right = (26, 42, 40, 120, 0.9), (214, 42, 40, 120, 0.9)
    second = [moved_right, moved_left]
    detection_poses = estimator.estimate(frame, second)
    visible = tracker.update(second, detection_poses)
    poses = associate_poses(tracker, visible, detection_poses)

    assert set(poses) == {1, 2}
    for track_id, box in ((1, moved_left), (2, moved_right)):
        assert visible[track_id] == box
        assert poses[track_id].fraction_inside(box, 0.3, margin=0.0) == 1.0


def test_pose_of_a_neighbour_is_not_attributed_to_the_box():
    own_box = (20, 40, 40, 120, 0.9)
    neighbour_pose = pose_in_box((200, 40, 40, 120))

    assert validate_pose_for_box(neighbour_pose, own_box, 0.3) is None
    assert validate_pose_for_box(pose_in_box(own_box), own_box, 0.3) is not None


def test_low_confidence_joints_are_excluded():
    pose = pose_in_box((0, 0, 50, 100), scores={"left_wrist": 0.1, "right_knee": 0.29})

    names = {point.name for point in pose.visible(0.3)}

    assert "left_wrist" not in names
    assert "right_knee" not in names
    assert pose.get("left_wrist", 0.3) is None
    assert len(names) == len(COCO_KEYPOINTS) - 2


def test_posture_uses_joints_and_falls_back_to_box_only_without_pose():
    config = PostureConfig()
    wide_box = (0, 0, 160, 100, 0.9)  # arms spread: wide box, upright body

    upright = assess_posture(wide_box, pose_in_box(wide_box), config)
    lying = assess_posture((0, 0, 60, 120, 0.9), pose_in_box((0, 0, 60, 120), lying=True), config)
    fallback = assess_posture(wide_box, None, config)

    assert (upright.lying, upright.basis) == (False, "pose")
    assert (lying.lying, lying.basis) == (True, "pose")
    assert lying.torso_angle_degrees == pytest.approx(90.0)
    assert (fallback.lying, fallback.basis) == (True, "box_fallback")
    assert fallback.confidence <= 0.5


def _run_lying(detector, seconds, lying=True):
    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    box = (40, 100, 120, 50, 0.9)
    events = []
    for at_seconds in seconds:
        poses = {1: pose_in_box(box, lying=lying)}
        events.extend(detector.observe(frame, {1: box}, float(at_seconds), [], poses))
    return events


def test_joint_based_lying_event_requires_sustained_posture():
    config = BehaviorDetectionConfig(lying_seconds=3, lying_min_observations=3)

    assert _run_lying(BehaviorDetector(config), range(3)) == []  # 0..2 s: too short
    events = _run_lying(BehaviorDetector(config), range(5))
    assert [event.kind for event in events] == ["person_lying"]
    assert events[0].at_seconds == pytest.approx(3.0)
    assert events[0].details == {"detectionBasis": "pose"}
    assert "possible fall or lying down" in events[0].reason and "Review the video" in events[0].reason

    # A single lying frame inside an otherwise upright sequence never confirms.
    detector = BehaviorDetector(config)
    assert _run_lying(detector, [0]) == []
    assert _run_lying(detector, [1, 2, 3, 4], lying=False) == []


def test_wide_box_with_upright_joints_does_not_trigger_lying():
    detector = BehaviorDetector(BehaviorDetectionConfig(lying_seconds=2))
    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    box = (40, 60, 200, 120, 0.9)
    events = []
    for at_seconds in range(6):
        events.extend(detector.observe(frame, {1: box}, float(at_seconds), [], {1: pose_in_box(box)}))
    assert events == []


class _FakeOnnxInput:
    name = "input"


class _FakeSession:
    """Mimics onnxruntime output layout: simcc_x (1,17,384), simcc_y (1,17,512)."""

    def __init__(self, x_bin: int, y_bin: int) -> None:
        self.x_bin, self.y_bin = x_bin, y_bin
        self.inputs = []

    def get_inputs(self):
        return [_FakeOnnxInput()]

    def run(self, _names, feeds):
        self.inputs.append(feeds["input"].shape)
        simcc_x = np.zeros((1, 17, 384), dtype=np.float32)
        simcc_y = np.zeros((1, 17, 512), dtype=np.float32)
        simcc_x[0, :, self.x_bin] = 0.9
        simcc_y[0, :, self.y_bin] = 0.8
        return [simcc_y, simcc_x]


def test_rtmpose_decoding_maps_keypoints_back_into_the_person_box():
    # Centre of the 192x256 input -> bins (96*2, 128*2).
    session = _FakeSession(192, 256)
    estimator = RtmPoseEstimator(session=session)
    box = (100, 50, 60, 160, 0.9)

    poses = estimator.estimate(np.zeros((300, 300, 3), dtype=np.uint8), [box])

    assert session.inputs == [(1, 3, 256, 192)]
    point = poses[0].keypoints[0]
    assert point.x == pytest.approx(130, abs=1)
    assert point.y == pytest.approx(130, abs=1)
    assert point.score == pytest.approx(0.8)


def test_rtmpose_requires_a_model_file(tmp_path):
    with pytest.raises(ValueError, match="Pose 모델"):
        RtmPoseEstimator(tmp_path / "missing.onnx")


def test_onnxruntime_session_does_not_spin_cpu_between_inferences(monkeypatch, tmp_path):
    """Spinning ORT worker threads starved the YOLOX OpenCV DNN call (≈0.25 s → 0.9 s per frame)."""
    onnxruntime = pytest.importorskip("onnxruntime")
    created = {}

    class RecordingSession:
        def __init__(self, path, options, providers):
            created["options"] = options
            created["providers"] = providers

        def get_inputs(self):
            return [type("Input", (), {"name": "input"})()]

    monkeypatch.setattr(onnxruntime, "InferenceSession", RecordingSession)
    model = tmp_path / "pose.onnx"
    model.write_bytes(b"onnx")

    RtmPoseEstimator(model)

    options = created["options"]
    assert options.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    assert options.get_session_config_entry("session.inter_op.allow_spinning") == "0"
    assert created["providers"] == ["CPUExecutionProvider"]
