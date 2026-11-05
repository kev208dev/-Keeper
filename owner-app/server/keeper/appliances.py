"""Per-camera calibrated refrigerator / freezer door state estimation.

The COCO YOLOX model cannot see fridge doors. Instead, a fixed CCTV camera is calibrated
once: every appliance and every door (or lid) gets an ROI plus a reference image of the
door fully closed. The current ROI is compared with that reference (intensity and edge
structure), smoothed over several samples, and turned into an *open percentage estimate
relative to the calibration*. It is not a physical door angle: perspective, lighting and
glass reflections all change the score, so thresholds must be tuned per camera.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

import cv2
import numpy as np


Box = tuple[int, int, int, int]  # x1, y1, x2, y2 in frame pixels
Detection = tuple[int, int, int, int, float]

APPLIANCE_TYPES = ("display_fridge", "freezer", "ice_cream_freezer")
DOOR_STATES = ("open", "closed", "unknown")


@dataclass(frozen=True)
class DoorConfig:
    door_id: str
    box: Box
    closed_reference: Path | None = None
    closed_reference_at_seconds: float | None = None
    open_threshold: float = 30.0
    close_threshold: float = 15.0
    fully_open_score: float = 0.5
    occlusion_ratio: float = 0.35
    smoothing_window: int = 5


@dataclass(frozen=True)
class ApplianceConfig:
    appliance_id: str
    appliance_type: str
    label: str
    box: Box
    doors: tuple[DoorConfig, ...]


@dataclass(frozen=True)
class ApplianceSetup:
    appliances: tuple[ApplianceConfig, ...]
    open_alert_seconds: float = 10.0


@dataclass(frozen=True)
class DoorObservation:
    appliance_id: str
    appliance_type: str
    appliance_label: str
    door_id: str
    state: str
    open_percentage: float | None
    confidence: float
    observed_at_seconds: float


@dataclass(frozen=True)
class DoorOpenAlert:
    observation: DoorObservation
    opened_at_seconds: float
    doors: tuple[DoorObservation, ...]


def _parse_box(value, name: str) -> Box:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError(f"{name}의 box는 [x1, y1, x2, y2] 형식이어야 합니다.")
    x1, y1, x2, y2 = (int(item) for item in value)
    if x2 <= x1 or y2 <= y1 or x1 < 0 or y1 < 0:
        raise ValueError(f"{name}의 box 좌표가 올바르지 않습니다: {value}")
    return x1, y1, x2, y2


def load_appliance_setup(path: str | Path) -> ApplianceSetup:
    source = Path(path)
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("appliances"), list):
        raise ValueError("기기 설정 JSON에는 appliances 배열이 필요합니다.")
    appliances: list[ApplianceConfig] = []
    seen_ids: set[str] = set()
    for item in payload["appliances"]:
        appliance_id = str(item["applianceId"])
        if appliance_id in seen_ids:
            raise ValueError(f"중복된 applianceId: {appliance_id}")
        seen_ids.add(appliance_id)
        appliance_type = str(item["type"])
        if appliance_type not in APPLIANCE_TYPES:
            raise ValueError(f"지원하지 않는 기기 유형: {appliance_type}")
        doors: list[DoorConfig] = []
        for door in item.get("doors") or []:
            door_id = str(door["doorId"])
            name = f"{appliance_id}/{door_id}"
            reference = door.get("closedReference")
            reference_at = door.get("closedReferenceAtSeconds")
            if reference is None and reference_at is None:
                raise ValueError(f"{name}: closedReference 또는 closedReferenceAtSeconds가 필요합니다.")
            open_threshold = float(door.get("openThreshold", 30))
            close_threshold = float(door.get("closeThreshold", 15))
            if not 0 <= close_threshold < open_threshold <= 100:
                raise ValueError(f"{name}: 0 <= closeThreshold < openThreshold <= 100 이어야 합니다.")
            fully_open = float(door.get("fullyOpenScore", 0.5))
            if not 0 < fully_open <= 1:
                raise ValueError(f"{name}: fullyOpenScore는 0과 1 사이여야 합니다.")
            doors.append(
                DoorConfig(
                    door_id=door_id,
                    box=_parse_box(door["box"], name),
                    closed_reference=(source.parent / reference) if reference else None,
                    closed_reference_at_seconds=float(reference_at) if reference_at is not None else None,
                    open_threshold=open_threshold,
                    close_threshold=close_threshold,
                    fully_open_score=fully_open,
                    occlusion_ratio=float(door.get("occlusionRatio", 0.35)),
                    smoothing_window=max(1, int(door.get("smoothingWindow", 5))),
                )
            )
        if not doors:
            raise ValueError(f"{appliance_id}: 문 또는 뚜껑 ROI(doors)가 하나 이상 필요합니다.")
        appliances.append(
            ApplianceConfig(
                appliance_id,
                appliance_type,
                str(item.get("label") or appliance_id),
                _parse_box(item["box"], appliance_id),
                tuple(doors),
            )
        )
    return ApplianceSetup(tuple(appliances), float(payload.get("openAlertSeconds", 10.0)))


def _crop_gray(frame: np.ndarray, box: Box) -> np.ndarray:
    x1, y1, x2, y2 = box
    crop = frame[y1:y2, x1:x2]
    if crop.ndim == 3:
        crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    return crop


def _prepare(gray: np.ndarray, size: int = 64) -> np.ndarray:
    """Downscale with area averaging and blur: removes compression blocks and sensor noise."""
    height, width = gray.shape[:2]
    scale = size / max(height, width)
    resized = cv2.resize(
        gray,
        (max(8, int(round(width * scale))), max(8, int(round(height * scale)))),
        interpolation=cv2.INTER_AREA,
    ).astype(np.float32)
    return cv2.GaussianBlur(resized, (3, 3), 0)


def _gradient(image: np.ndarray) -> np.ndarray:
    return cv2.magnitude(cv2.Sobel(image, cv2.CV_32F, 1, 0), cv2.Sobel(image, cv2.CV_32F, 0, 1))


def roi_change_score(reference: np.ndarray, current: np.ndarray, mask: np.ndarray | None = None) -> float:
    """0 (same as reference) .. 1 (completely different) appearance change score.

    Combines structural dissimilarity (1 - normalized cross-correlation, insensitive to
    brightness and contrast drift), edge/gradient change and mean intensity change.
    With `mask` (True inside the ROI) only pixels inside the ROI are compared.
    """
    if reference.shape != current.shape:
        current = cv2.resize(current, (reference.shape[1], reference.shape[0]))
    if mask is not None:
        # Outside pixels copy the reference so they can never contribute a difference.
        current = np.where(mask, current, reference).astype(reference.dtype)
    ref, cur = _prepare(reference), _prepare(current)
    inside = (
        np.ones(ref.shape, dtype=bool)
        if mask is None
        else _prepare(mask.astype(np.uint8) * 255) > 127
    )
    if not inside.any():
        return 0.0
    ref_inside, cur_inside = ref[inside], cur[inside]
    ref_zero, cur_zero = ref_inside - ref_inside.mean(), cur_inside - cur_inside.mean()
    denominator = float(np.sqrt((ref_zero * ref_zero).sum() * (cur_zero * cur_zero).sum()))
    correlation = float((ref_zero * cur_zero).sum() / denominator) if denominator > 1e-6 else 1.0
    structural = min(1.0, max(0.0, 1.0 - correlation))
    ref_edges, cur_edges = _gradient(ref)[inside], _gradient(cur)[inside]
    edge_total = float((ref_edges + cur_edges).sum())
    edge_change = float(np.abs(ref_edges - cur_edges).sum()) / edge_total if edge_total > 1e-6 else 0.0
    # Remove a global brightness offset so lighting drift alone does not read as "open".
    intensity = float(
        np.mean(np.abs(cur_inside - cur_inside.mean() + ref_inside.mean() - ref_inside))
    ) / 255.0
    return float(0.5 * structural + 0.3 * edge_change + 0.2 * min(1.0, intensity / 0.25))


def occlusion_fraction(box: Box, people: Iterable[Detection], mask: np.ndarray | None = None) -> float:
    """Share of the ROI covered by person boxes; with `mask`, of the polygon area only."""
    x1, y1, x2, y2 = box
    covered = np.zeros((y2 - y1, x2 - x1), dtype=bool)
    for x, y, width, height, _ in people:
        left, top = max(x1, x), max(y1, y)
        right, bottom = min(x2, x + width), min(y2, y + height)
        if right > left and bottom > top:
            covered[top - y1 : bottom - y1, left - x1 : right - x1] = True
    if mask is not None:
        area = int(np.count_nonzero(mask))
        return float(np.count_nonzero(covered & mask)) / area if area else 0.0
    return float(covered.mean()) if covered.size else 0.0


class DoorStateEstimator:
    def __init__(self, appliance: ApplianceConfig, door: DoorConfig) -> None:
        self.appliance = appliance
        self.door = door
        self.reference: np.ndarray | None = None
        if door.closed_reference is not None:
            self.reference = self._load_reference(door.closed_reference)
        self._window: deque[float] = deque(maxlen=door.smoothing_window)
        self._previous: np.ndarray | None = None
        self.state = "unknown"
        self.last_known_state = "unknown"

    def _load_reference(self, path: Path) -> np.ndarray:
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is None:
            raise ValueError(f"닫힘 기준 영상을 읽을 수 없습니다: {path}")
        x1, y1, x2, y2 = self.door.box
        if image.shape == (y2 - y1, x2 - x1):
            return image
        if image.shape[0] >= y2 and image.shape[1] >= x2:
            return image[y1:y2, x1:x2]
        raise ValueError(f"닫힘 기준 영상 크기가 문 ROI와 맞지 않습니다: {path}")

    def set_reference(self, frame: np.ndarray) -> None:
        self.reference = _crop_gray(frame, self.door.box).copy()

    def _observation(self, state: str, percentage: float | None, confidence: float, at: float) -> DoorObservation:
        return DoorObservation(
            self.appliance.appliance_id,
            self.appliance.appliance_type,
            self.appliance.label,
            self.door.door_id,
            state,
            None if percentage is None else round(percentage, 1),
            round(confidence, 3),
            round(at, 3),
        )

    def observe(self, frame: np.ndarray, people: Iterable[Detection], at_seconds: float) -> DoorObservation:
        door = self.door
        if self.reference is None:
            if door.closed_reference_at_seconds is not None and at_seconds >= door.closed_reference_at_seconds:
                self.set_reference(frame)
            else:
                return self._observation("unknown", None, 0.0, at_seconds)

        current = _crop_gray(frame, door.box)
        previous, self._previous = self._previous, current
        if occlusion_fraction(door.box, people) >= door.occlusion_ratio:
            # A person covers the door: report 판단 불가 and keep the smoothing history intact.
            self.state = "unknown"
            return self._observation("unknown", None, 0.0, at_seconds)

        raw = roi_change_score(self.reference, current)
        self._window.append(min(1.0, raw / door.fully_open_score) * 100)
        smoothed = sum(self._window) / len(self._window)
        inter_frame = roi_change_score(previous, current) if previous is not None else 0.0

        if len(self._window) < min(3, door.smoothing_window):
            self.state = "unknown"
            return self._observation("unknown", smoothed, 0.3, at_seconds)

        known = self.last_known_state
        if smoothed >= door.open_threshold:
            known = "open"
        elif smoothed <= door.close_threshold:
            known = "closed"
        elif known == "unknown":
            known = "open" if smoothed >= (door.open_threshold + door.close_threshold) / 2 else "closed"
        self.last_known_state = self.state = known

        if smoothed >= door.open_threshold:
            margin = smoothed - door.open_threshold
        elif smoothed <= door.close_threshold:
            margin = door.close_threshold - smoothed
        else:
            margin = 0.0
        confidence = (0.55 + 0.45 * min(1.0, margin / 25)) * (1 - min(0.5, inter_frame))
        return self._observation(known, smoothed, confidence, at_seconds)


class ApplianceMonitor:
    def __init__(self, setup: ApplianceSetup) -> None:
        self.setup = setup
        self.estimators = [
            DoorStateEstimator(appliance, door)
            for appliance in setup.appliances
            for door in appliance.doors
        ]
        self.latest: dict[tuple[str, str], DoorObservation] = {}
        self.changes: list[DoorObservation] = []
        self._opened_at: dict[tuple[str, str], float] = {}
        self._alerted: set[tuple[str, str, float]] = set()

    def observe(
        self,
        frame: np.ndarray,
        people: Iterable[Detection],
        at_seconds: float,
        camera_moved: bool = False,
    ) -> tuple[list[DoorObservation], list[DoorOpenAlert]]:
        """Return 판단 불가 without updating calibrated state after camera movement."""
        boxes = list(people)
        observations: list[DoorObservation] = []
        alerts: list[DoorOpenAlert] = []
        for estimator in self.estimators:
            observation = (
                estimator._observation("unknown", None, 0.0, at_seconds)
                if camera_moved
                else estimator.observe(frame, boxes, at_seconds)
            )
            key = (observation.appliance_id, observation.door_id)
            previous = self.latest.get(key)
            if previous is None or previous.state != observation.state:
                self.changes.append(observation)
            self.latest[key] = observation
            observations.append(observation)

            # Only observed opening time counts. Unknown/occluded samples end the
            # episode; a later visible-open sample starts a new evidence window.
            if observation.state == "open":
                opened_at = self._opened_at.setdefault(key, at_seconds)
                episode = (*key, opened_at)
                if at_seconds - opened_at >= self.setup.open_alert_seconds and episode not in self._alerted:
                    self._alerted.add(episode)
                    alerts.append(DoorOpenAlert(observation, opened_at, ()))
            else:
                self._opened_at.pop(key, None)
        return observations, [
            DoorOpenAlert(
                alert.observation,
                alert.opened_at_seconds,
                tuple(
                    item
                    for item in observations
                    if item.appliance_id == alert.observation.appliance_id
                ),
            )
            for alert in alerts
        ]

    def summary(self) -> tuple[DoorObservation, ...]:
        return tuple(self.latest.values())


class CameraMotionGuard:
    """Detect a moved fixed camera so calibrated appliance ROIs are not trusted."""

    def __init__(self, max_shift_fraction: float = 0.03, min_response: float = 0.05, width: int = 160) -> None:
        self.max_shift_fraction = max_shift_fraction
        self.min_response = min_response
        self.width = width
        self.reference: np.ndarray | None = None

    def _small(self, frame: np.ndarray) -> np.ndarray:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        height = max(8, round(gray.shape[0] * self.width / gray.shape[1]))
        return cv2.resize(gray, (self.width, height), interpolation=cv2.INTER_AREA).astype(np.float32)

    def moved(self, frame: np.ndarray) -> bool:
        small = self._small(frame)
        if self.reference is None:
            self.reference = small
            return False
        window = cv2.createHanningWindow((small.shape[1], small.shape[0]), cv2.CV_32F)
        (dx, dy), response = cv2.phaseCorrelate(self.reference, small, window)
        shift = float(np.hypot(dx, dy)) / self.width
        return shift > self.max_shift_fraction or response < self.min_response


def polygon_box(polygon: Iterable[tuple[int, int]]) -> Box:
    points = np.asarray(list(polygon), dtype=np.int32)
    x, y, width, height = cv2.boundingRect(points)
    return x, y, x + width, y + height


class FixtureChangeWatch:
    """Flags a lasting appearance change of a watched fixture after a person touched it.

    Used for `기물 파손 의심`: the ROI is compared with a baseline captured while nobody
    covered it. After a person interacted with the ROI and left it, a change that persists
    for `persist_seconds` is reported for review. It cannot prove damage; it only says the
    fixture looks different than before the interaction.
    """

    def __init__(
        self,
        polygon: Iterable[tuple[int, int]],
        change_threshold: float = 0.2,
        persist_seconds: float = 1.0,
        person_overlap: float = 0.1,
    ) -> None:
        self.polygon = tuple((int(x), int(y)) for x, y in polygon)
        # The bounding box is only a crop for speed; the polygon mask decides what counts.
        self.box = polygon_box(self.polygon)
        x1, y1, x2, y2 = self.box
        mask = np.zeros((y2 - y1, x2 - x1), dtype=np.uint8)
        points = np.asarray(self.polygon, dtype=np.int32) - np.array([x1, y1], dtype=np.int32)
        cv2.fillPoly(mask, [points], 1)
        self.mask = mask.astype(bool)
        self.change_threshold = change_threshold
        self.persist_seconds = persist_seconds
        self.person_overlap = person_overlap
        self.baseline: np.ndarray | None = None
        self._interacting_track: int | None = None
        self._changed_since: float | None = None
        self._emitted = False

    @property
    def emitted(self) -> bool:
        return self._emitted

    def rearm(self) -> None:
        """Watch again from a fresh baseline after a live incident was reported."""
        self.baseline = None
        self._interacting_track = None
        self._changed_since = None
        self._emitted = False

    def observe(
        self,
        frame: np.ndarray,
        people: Mapping[int, Detection],
        at_seconds: float,
    ) -> tuple[int | None, float] | None:
        if self._emitted:
            return None
        crop = _crop_gray(frame, self.box)
        overlaps = {
            track_id: occlusion_fraction(self.box, [detection], self.mask)
            for track_id, detection in people.items()
        }
        covered = occlusion_fraction(self.box, people.values(), self.mask)
        if self.baseline is None:
            if covered < self.person_overlap:
                self.baseline = crop.astype(np.float32)
            return None
        if covered >= self.person_overlap:
            self._interacting_track = max(overlaps, key=overlaps.get)
            self._changed_since = None
            return None

        score = roi_change_score(self.baseline.astype(np.uint8), crop, self.mask)
        if self._interacting_track is None:
            if score < self.change_threshold / 2:
                # Slow drift (lighting) is absorbed while nobody is touching the fixture.
                self.baseline = 0.9 * self.baseline + 0.1 * crop.astype(np.float32)
            return None
        if score < self.change_threshold:
            self._changed_since = None
            self._interacting_track = None
            return None
        if self._changed_since is None:
            self._changed_since = at_seconds
        if at_seconds - self._changed_since >= self.persist_seconds:
            self._emitted = True
            return self._interacting_track, score
        return None
