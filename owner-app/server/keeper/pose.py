"""Top-down human pose estimation on YOLOX person boxes.

YOLOX only returns person boxes. Joint coordinates come from a separate pose model that runs
once per person box, so every keypoint set is tied to the detection (and therefore the track)
it was cropped from.

Default model: RTMPose (OpenMMLab MMPose, Apache-2.0), COCO 17 keypoints, SimCC head,
256x192 input. The ONNX file is downloaded separately (scripts/download-pose-model.sh) and is
never committed. When no model is configured the analyzer runs without joints; it never
fabricates keypoints.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence

import cv2
import numpy as np


Detection = tuple[int, int, int, int, float]

COCO_KEYPOINTS: tuple[str, ...] = (
    "nose",
    "left_eye",
    "right_eye",
    "left_ear",
    "right_ear",
    "left_shoulder",
    "right_shoulder",
    "left_elbow",
    "right_elbow",
    "left_wrist",
    "right_wrist",
    "left_hip",
    "right_hip",
    "left_knee",
    "right_knee",
    "left_ankle",
    "right_ankle",
)

HEAD_KEYPOINTS = ("nose", "left_eye", "right_eye", "left_ear", "right_ear")

# Limb connections drawn on the overlay. The head is drawn as one point (see PersonPose.head)
# connected to the shoulder midpoint by the overlay code.
SKELETON: tuple[tuple[str, str], ...] = (
    ("left_shoulder", "right_shoulder"),
    ("left_shoulder", "left_elbow"),
    ("left_elbow", "left_wrist"),
    ("right_shoulder", "right_elbow"),
    ("right_elbow", "right_wrist"),
    ("left_shoulder", "left_hip"),
    ("right_shoulder", "right_hip"),
    ("left_hip", "right_hip"),
    ("left_hip", "left_knee"),
    ("left_knee", "left_ankle"),
    ("right_hip", "right_knee"),
    ("right_knee", "right_ankle"),
)


@dataclass(frozen=True)
class Keypoint:
    name: str
    x: float
    y: float
    score: float


@dataclass(frozen=True)
class PersonPose:
    keypoints: tuple[Keypoint, ...]

    def get(self, name: str, min_score: float) -> Keypoint | None:
        point = next((item for item in self.keypoints if item.name == name), None)
        return point if point is not None and point.score >= min_score else None

    def visible(self, min_score: float) -> tuple[Keypoint, ...]:
        return tuple(item for item in self.keypoints if item.score >= min_score)

    def head(self, min_score: float) -> tuple[float, float] | None:
        points = [self.get(name, min_score) for name in HEAD_KEYPOINTS]
        found = [point for point in points if point is not None]
        if not found:
            return None
        return (
            sum(point.x for point in found) / len(found),
            sum(point.y for point in found) / len(found),
        )

    def fraction_inside(self, box: Detection, min_score: float, margin: float = 0.15) -> float:
        visible = self.visible(min_score)
        if not visible:
            return 0.0
        x, y, width, height, _ = box
        left, right = x - width * margin, x + width * (1 + margin)
        top, bottom = y - height * margin, y + height * (1 + margin)
        inside = sum(1 for point in visible if left <= point.x <= right and top <= point.y <= bottom)
        return inside / len(visible)


class PoseEstimator(Protocol):
    def estimate(self, frame: np.ndarray, boxes: Sequence[Detection]) -> list[PersonPose | None]:
        """Return one pose (or None) per input box, in the same order."""
        ...


class _OpenCvSession:
    """Adapter so OpenCV DNN can stand in for onnxruntime when it is not installed."""

    def __init__(self, path: Path) -> None:
        self.net = cv2.dnn.readNet(str(path))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)

    def run(self, _names, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.net.setInput(next(iter(feeds.values())))
        names = self.net.getUnconnectedOutLayersNames()
        return list(self.net.forward(names))

    def get_inputs(self):
        return [type("Input", (), {"name": "input"})()]


def _load_session(path: Path):
    try:
        import onnxruntime  # type: ignore[import-not-found]
    except ImportError:
        return _OpenCvSession(path)
    options = onnxruntime.SessionOptions()
    # Idle ORT worker threads spin by default and starve the YOLOX OpenCV DNN call that runs
    # right after on the same CPU (measured ≈0.25 s → 0.4–0.9 s per sampled frame).
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.add_session_config_entry("session.inter_op.allow_spinning", "0")
    return onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


class RtmPoseEstimator:
    """RTMPose SimCC ONNX model applied to each person box (top-down)."""

    input_width = 192
    input_height = 256
    split_ratio = 2.0
    padding = 1.25
    mean = np.array([123.675, 116.28, 103.53], dtype=np.float32)
    std = np.array([58.395, 57.12, 57.375], dtype=np.float32)

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        session=None,
        min_keypoint_score: float = 0.3,
        min_inside_fraction: float = 0.6,
        bgr_to_rgb: bool = True,
    ) -> None:
        if session is None:
            if model_path is None:
                raise ValueError("Pose 모델 경로가 필요합니다.")
            path = Path(model_path)
            if not path.is_file():
                raise ValueError(f"Pose 모델 파일을 찾을 수 없습니다: {path}")
            session = _load_session(path)
        self.session = session
        self.input_name = session.get_inputs()[0].name
        self.min_keypoint_score = min_keypoint_score
        self.min_inside_fraction = min_inside_fraction
        self.bgr_to_rgb = bgr_to_rgb

    def _box_center_scale(self, box: Detection) -> tuple[np.ndarray, np.ndarray]:
        x, y, width, height, _ = box
        center = np.array([x + width / 2, y + height / 2], dtype=np.float32)
        w, h = width * self.padding, height * self.padding
        aspect = self.input_width / self.input_height
        if w > h * aspect:
            h = w / aspect
        else:
            w = h * aspect
        return center, np.array([w, h], dtype=np.float32)

    def _crop(self, frame: np.ndarray, center: np.ndarray, scale: np.ndarray) -> np.ndarray:
        source = np.array(
            [
                center - scale / 2,
                [center[0] + scale[0] / 2, center[1] - scale[1] / 2],
                [center[0] - scale[0] / 2, center[1] + scale[1] / 2],
            ],
            dtype=np.float32,
        )
        target = np.array(
            [[0, 0], [self.input_width, 0], [0, self.input_height]],
            dtype=np.float32,
        )
        matrix = cv2.getAffineTransform(source, target)
        crop = cv2.warpAffine(
            frame,
            matrix,
            (self.input_width, self.input_height),
            flags=cv2.INTER_LINEAR,
        )
        if self.bgr_to_rgb:
            crop = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        normalized = (crop.astype(np.float32) - self.mean) / self.std
        return np.transpose(normalized, (2, 0, 1))[np.newaxis, ...]

    def _split_outputs(self, outputs: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        x_bins = int(self.input_width * self.split_ratio)
        y_bins = int(self.input_height * self.split_ratio)
        by_width = {int(np.asarray(item).shape[-1]): np.asarray(item) for item in outputs}
        if x_bins not in by_width or y_bins not in by_width:
            shapes = [tuple(np.asarray(item).shape) for item in outputs]
            raise ValueError(f"RTMPose SimCC 출력 형식이 아닙니다: {shapes}")
        return by_width[x_bins][0], by_width[y_bins][0]

    def decode(
        self,
        simcc_x: np.ndarray,
        simcc_y: np.ndarray,
        center: np.ndarray,
        scale: np.ndarray,
    ) -> PersonPose:
        x_locations = np.argmax(simcc_x, axis=1).astype(np.float32) / self.split_ratio
        y_locations = np.argmax(simcc_y, axis=1).astype(np.float32) / self.split_ratio
        # MMPose get_simcc_maximum: the weaker axis decides the keypoint confidence.
        scores = np.minimum(np.max(simcc_x, axis=1), np.max(simcc_y, axis=1))
        input_size = np.array([self.input_width, self.input_height], dtype=np.float32)
        locations = np.stack([x_locations, y_locations], axis=1)
        original = locations / input_size * scale + center - scale / 2
        return PersonPose(
            tuple(
                Keypoint(name, float(original[index, 0]), float(original[index, 1]), float(scores[index]))
                for index, name in enumerate(COCO_KEYPOINTS[: len(scores)])
            )
        )

    def estimate(self, frame: np.ndarray, boxes: Sequence[Detection]) -> list[PersonPose | None]:
        poses: list[PersonPose | None] = []
        for box in boxes:
            center, scale = self._box_center_scale(box)
            outputs = self.session.run(None, {self.input_name: self._crop(frame, center, scale)})
            simcc_x, simcc_y = self._split_outputs(outputs)
            pose = self.decode(simcc_x, simcc_y, center, scale)
            poses.append(validate_pose_for_box(pose, box, self.min_keypoint_score, self.min_inside_fraction))
        return poses


def validate_pose_for_box(
    pose: PersonPose | None,
    box: Detection,
    min_keypoint_score: float,
    min_inside_fraction: float = 0.6,
) -> PersonPose | None:
    """Drop a pose whose confident joints mostly fall outside its own person box.

    A padded top-down crop can contain a neighbouring person; if the model latched onto the
    neighbour, those joints must not be attributed to this track.
    """
    if pose is None or len(pose.visible(min_keypoint_score)) < 3:
        return None
    if pose.fraction_inside(box, min_keypoint_score) < min_inside_fraction:
        return None
    return pose


@dataclass(frozen=True)
class PostureConfig:
    min_keypoint_score: float = 0.3
    standing_torso_degrees: float = 30.0
    lying_torso_degrees: float = 65.0
    lying_score_threshold: float = 0.6
    lying_aspect_ratio: float = 1.2


@dataclass(frozen=True)
class PostureAssessment:
    lying: bool
    score: float
    confidence: float
    basis: str  # "pose" | "box_fallback"
    torso_angle_degrees: float | None = None


def _midpoint(points: list[Keypoint]) -> tuple[float, float] | None:
    if not points:
        return None
    return sum(p.x for p in points) / len(points), sum(p.y for p in points) / len(points)


def _clip01(value: float) -> float:
    return max(0.0, min(1.0, value))


def assess_pose_posture(
    pose: PersonPose,
    config: PostureConfig,
    on_floor: bool | None = None,
) -> PostureAssessment | None:
    """Joint-based lying score. Returns None when the torso cannot be measured."""
    threshold = config.min_keypoint_score
    shoulders = [p for p in (pose.get("left_shoulder", threshold), pose.get("right_shoulder", threshold)) if p]
    hips = [p for p in (pose.get("left_hip", threshold), pose.get("right_hip", threshold)) if p]
    shoulder_mid, hip_mid = _midpoint(shoulders), _midpoint(hips)
    if shoulder_mid is None or hip_mid is None:
        return None
    dx, dy = hip_mid[0] - shoulder_mid[0], hip_mid[1] - shoulder_mid[1]
    torso_length = math.hypot(dx, dy)
    if torso_length < 1:
        return None
    angle = math.degrees(math.atan2(abs(dx), abs(dy)))
    span = max(1e-6, config.lying_torso_degrees - config.standing_torso_degrees)
    features: list[tuple[float, float]] = [
        (0.5, _clip01((angle - config.standing_torso_degrees) / span))
    ]

    # Left/right shoulder (and hip) height difference: an upright body keeps each pair
    # roughly level; a body lying across the image stacks the pair vertically.
    pair_scores = []
    for pair in (shoulders, hips):
        if len(pair) == 2:
            pair_dx, pair_dy = pair[1].x - pair[0].x, pair[1].y - pair[0].y
            length = math.hypot(pair_dx, pair_dy)
            if length >= torso_length * 0.15:
                pair_scores.append(abs(pair_dy) / length)
    if pair_scores:
        features.append((0.2, sum(pair_scores) / len(pair_scores)))

    # Vertical distribution of the major joints: standing people are tall, lying people wide.
    visible = pose.visible(threshold)
    if len(visible) >= 5:
        xs, ys = [p.x for p in visible], [p.y for p in visible]
        width, height = max(xs) - min(xs), max(ys) - min(ys)
        ratio = height / max(1.0, width)
        features.append((0.2, _clip01((1.3 - ratio) / 0.8)))

    if on_floor is not None:
        features.append((0.1, 1.0 if on_floor else 0.0))

    weight = sum(item[0] for item in features)
    score = sum(item[0] * item[1] for item in features) / weight
    used = shoulders + hips
    keypoint_confidence = sum(p.score for p in used) / len(used)
    lying = score >= config.lying_score_threshold
    confidence = min(0.99, 0.5 * score + 0.5 * min(1.0, keypoint_confidence))
    return PostureAssessment(lying, round(score, 4), round(confidence, 4), "pose", round(angle, 1))


def assess_box_posture(box: Detection, config: PostureConfig) -> PostureAssessment:
    """Low-confidence fallback used only when no usable pose exists for the person."""
    _, _, width, height, _ = box
    ratio = width / height if height > 0 else 0.0
    lying = ratio >= config.lying_aspect_ratio
    return PostureAssessment(lying, round(ratio, 4), round(min(0.5, ratio / 4), 4), "box_fallback")


def assess_posture(
    box: Detection,
    pose: PersonPose | None,
    config: PostureConfig,
    on_floor: bool | None = None,
) -> PostureAssessment:
    if pose is not None:
        assessment = assess_pose_posture(pose, config, on_floor)
        if assessment is not None:
            return assessment
    return assess_box_posture(box, config)
