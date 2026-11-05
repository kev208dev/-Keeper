"""Synthetic video and model stand-ins for analysis tests.

These replace only what cannot run in CI (real CCTV footage and ONNX models). Tracking,
payment linking, posture rules, door estimation and drawing all run for real.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Sequence

import cv2
import numpy as np

from keeper.pose import COCO_KEYPOINTS, Keypoint, PersonPose

Box = tuple[int, int, int, int]  # x, y, width, height
Color = tuple[int, int, int]

RED: Color = (40, 40, 220)
BLUE: Color = (220, 80, 30)
WHITE: Color = (255, 255, 255)

STANDING = {
    "nose": (0.5, 0.08),
    "left_eye": (0.45, 0.06),
    "right_eye": (0.55, 0.06),
    "left_ear": (0.4, 0.08),
    "right_ear": (0.6, 0.08),
    "left_shoulder": (0.3, 0.22),
    "right_shoulder": (0.7, 0.22),
    "left_elbow": (0.25, 0.4),
    "right_elbow": (0.75, 0.4),
    "left_wrist": (0.22, 0.55),
    "right_wrist": (0.78, 0.55),
    "left_hip": (0.38, 0.55),
    "right_hip": (0.62, 0.55),
    "left_knee": (0.38, 0.75),
    "right_knee": (0.62, 0.75),
    "left_ankle": (0.38, 0.95),
    "right_ankle": (0.62, 0.95),
}


def pose_in_box(
    box: Sequence[float],
    lying: bool = False,
    score: float = 0.9,
    scores: dict[str, float] | None = None,
) -> PersonPose:
    x, y, width, height = box[:4]
    points = []
    for name in COCO_KEYPOINTS:
        rx, ry = STANDING[name]
        if lying:
            rx, ry = ry, rx  # head on the left, feet on the right
        points.append(Keypoint(name, x + rx * width, y + ry * height, (scores or {}).get(name, score)))
    return PersonPose(tuple(points))


class BoxPoseEstimator:
    """Pose model stand-in: one skeleton per box, standing unless the box is wide."""

    def __init__(self, lying_when_wide: bool = True) -> None:
        self.lying_when_wide = lying_when_wide
        self.calls: list[int] = []

    def estimate(self, frame, boxes):
        self.calls.append(len(boxes))
        return [
            pose_in_box(box, lying=self.lying_when_wide and box[2] > box[3]) for box in boxes
        ]


class ColorBlobDetector:
    """Person detector stand-in: one detection per configured colour blob."""

    def __init__(self, colors: Sequence[Color], confidence: float = 0.9, tolerance: int = 45) -> None:
        self.colors = colors
        self.confidence = confidence
        self.tolerance = tolerance

    def detect(self, frame):
        detections = []
        for color in self.colors:
            difference = np.abs(frame.astype(np.int16) - np.array(color, dtype=np.int16)).max(axis=2)
            mask = (difference < self.tolerance).astype(np.uint8)
            count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
            blobs = [stats[index] for index in range(1, count) if stats[index][cv2.CC_STAT_AREA] >= 80]
            if blobs:
                left, top, width, height, _ = max(blobs, key=lambda item: item[cv2.CC_STAT_AREA])
                detections.append((int(left), int(top), int(width), int(height), self.confidence))
        return detections


def write_video(
    path: Path,
    frames: int,
    draw: Callable[[np.ndarray, int], None],
    size: tuple[int, int] = (320, 180),
    fps: int = 10,
) -> Path:
    width, height = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    assert writer.isOpened()
    for index in range(frames):
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        draw(frame, index)
        writer.write(frame)
    writer.release()
    return path


def draw_box(frame: np.ndarray, box: Box | None, color: Color) -> None:
    if box is None:
        return
    x, y, width, height = box
    cv2.rectangle(frame, (x, y), (x + width - 1, y + height - 1), color, -1)


def textured(height: int, width: int, seed: int) -> np.ndarray:
    """A deterministic, edge-rich grey texture (door glass, shelf contents)."""
    rng = np.random.default_rng(seed)
    cells = rng.integers(40, 200, size=(max(1, height // 8), max(1, width // 8)), dtype=np.uint8)
    pattern = cv2.resize(cells, (width, height), interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(pattern, cv2.COLOR_GRAY2BGR)
