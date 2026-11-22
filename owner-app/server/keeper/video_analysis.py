"""Local CCTV file analysis for the Keeper demo.

Roles are split deliberately:

- OpenCV: video I/O, frame processing, coordinate transforms, drawing the analysis video.
- YOLOX (or the bundled HOG fallback): person boxes only.
- A separate pose model (RTMPose, see keeper.pose): joints per person box.
- CentroidTracker: Human IDs, dwell time and payment state across the whole visit.

A person is marked paid only when an explicit kiosk payment notification arrives while
exactly one tracked person is in the configured kiosk ROI; the analyzer never infers payment
from the image. Every event is a review request, never a confirmed incident. OpenCV is
Apache-2.0 licensed; ffmpeg remains a separately installed system dependency whose codec
licensing depends on the local build.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

import cv2
import numpy as np

from .appliances import (
    ApplianceMonitor,
    ApplianceSetup,
    CameraMotionGuard,
    DoorObservation,
    FixtureChangeWatch,
    load_appliance_setup,
)
from .overlay import draw_appliances, draw_person
from .pose import PersonPose, PoseEstimator, PostureConfig, RtmPoseEstimator, assess_posture


Detection = tuple[int, int, int, int, float]


@dataclass(frozen=True)
class VideoZone:
    name: str
    polygon: tuple[tuple[int, int], ...]

    def contains(self, point: tuple[int, int]) -> bool:
        contour = np.asarray(self.polygon, dtype=np.int32)
        return cv2.pointPolygonTest(contour, point, False) >= 0


@dataclass(frozen=True)
class Transition:
    track_id: int
    from_zone: str
    to_zone: str
    at_seconds: float
    confidence: float


@dataclass(frozen=True)
class PaymentNotification:
    event_id: str
    at_seconds: float


@dataclass(frozen=True)
class PaymentLink:
    event_id: str
    at_seconds: float
    status: str  # linked | no_candidate | multiple_candidates | already_paid
    track_id: int | None
    candidates: tuple[int, ...]


@dataclass(frozen=True)
class PersonSummary:
    track_id: int
    first_seen_seconds: float
    last_seen_seconds: float
    dwell_seconds: float
    payment_status: str
    payment_event_id: str | None
    payment_linked_at_seconds: float | None = None
    exited_at_seconds: float | None = None
    exit_status: str = "present_at_end"  # paid_exit | payment_check_required | tracking_lost
    last_position: tuple[int, int] | None = None
    last_zone: str | None = None

    @property
    def entered_at_seconds(self) -> float:
        return self.first_seen_seconds


@dataclass(frozen=True)
class BehaviorEvent:
    kind: str
    at_seconds: float
    confidence: float
    track_id: int | None
    reason: str
    details: dict | None = None


@dataclass(frozen=True)
class BehaviorDetectionConfig:
    # CCTV 훼손·가림 자동 감지는 기본 비활성화. 화면 전체 변화와 사람 검출 단절만으로는
    # 잘못 촬영된 영상과 실제 훼손을 구분할 수 없다.
    camera_tampering_enabled: bool = False
    camera_motion_threshold: float = 55.0
    camera_motion_seconds: float = 2.0
    lying_aspect_ratio: float = 1.2
    lying_seconds: float = 4.0
    lying_min_observations: int = 3
    lying_pose_threshold: float = 0.6
    min_keypoint_score: float = 0.3
    floor_zone: str | None = None
    door_zone: str | None = None
    door_interaction_seconds: float = 15.0
    # 진열대→출입구 이동만으로 도난을 분류하던 규칙은 제거됐다. 호환을 위해 키만 허용한다.
    shelf_zone: str | None = None
    exit_zone: str | None = None
    damage_zone: str | None = None
    damage_change_threshold: float = 0.2
    damage_seconds: float = 1.0
    damage_person_overlap: float = 0.1


@dataclass(frozen=True)
class VideoMetadata:
    duration_seconds: float
    width: int
    height: int
    fps: float


@dataclass(frozen=True)
class AnalysisReport:
    source: str
    duration_seconds: float
    frames_processed: int
    transitions: tuple[Transition, ...]
    people: tuple[PersonSummary, ...] = ()
    behavior_events: tuple[BehaviorEvent, ...] = ()
    door_observations: tuple[DoorObservation, ...] = ()
    payment_links: tuple[PaymentLink, ...] = ()


class ObjectDetector(Protocol):
    def detect(self, frame: np.ndarray) -> list[Detection]: ...


def _centroid(detection: Detection) -> tuple[int, int]:
    return detection[0] + detection[2] // 2, detection[1] + detection[3] // 2


def _find_zone(zones: list[VideoZone] | None, name: str | None, purpose: str) -> VideoZone | None:
    if not name:
        return None
    zone = next((item for item in zones or [] if item.name == name), None)
    if zone is None:
        raise ValueError(f"{purpose} ROI를 찾을 수 없습니다: {name}")
    return zone


@dataclass
class _LyingState:
    since: float
    count: int = 0
    confidence_total: float = 0.0
    basis: str = "box_fallback"


class BehaviorDetector:
    """Small, explainable rules layered on top of person detections and joints.

    These rules produce review-required events. They do not claim that a crime or
    accident occurred; the owner still confirms the attached video.
    """

    def __init__(
        self,
        config: BehaviorDetectionConfig,
        zones: list[VideoZone] | None = None,
    ) -> None:
        self.config = config
        self.door_zone = _find_zone(zones, config.door_zone, "문")
        self.floor_zone = _find_zone(zones, config.floor_zone, "바닥")
        damage_zone = _find_zone(zones, config.damage_zone, "기물 파손 감시")
        self.damage_watch = (
            FixtureChangeWatch(
                damage_zone.polygon,
                config.damage_change_threshold,
                config.damage_seconds,
                config.damage_person_overlap,
            )
            if damage_zone is not None
            else None
        )
        self.posture = PostureConfig(
            min_keypoint_score=config.min_keypoint_score,
            lying_score_threshold=config.lying_pose_threshold,
            lying_aspect_ratio=config.lying_aspect_ratio,
        )
        self._previous_gray: np.ndarray | None = None
        self._camera_motion_since: float | None = None
        self._lying: dict[int, _LyingState] = {}
        self._door_since: float | None = None
        self._emitted: set[tuple[str, int | None]] = set()

    def _emit_once(
        self,
        kind: str,
        at_seconds: float,
        confidence: float,
        track_id: int | None,
        reason: str,
        details: dict | None = None,
    ) -> list[BehaviorEvent]:
        global_kinds = {"camera_tampering", "person_lying", "door_open_suspected", "product_damage"}
        key = (kind, None if kind in global_kinds else track_id)
        if key in self._emitted:
            return []
        self._emitted.add(key)
        return [BehaviorEvent(kind, at_seconds, confidence, track_id, reason, details)]

    def rearm(self) -> None:
        """Live mode lets conditions report again; the incident tracker applies cooldown."""
        self._emitted.clear()
        if self.damage_watch is not None and self.damage_watch.emitted:
            self.damage_watch.rearm()

    def _observe_camera(self, frame: np.ndarray, visible: dict[int, Detection], at_seconds: float) -> list[BehaviorEvent]:
        gray = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90))
        motion = (
            0.0
            if self._previous_gray is None
            else float(np.mean(cv2.absdiff(gray, self._previous_gray)))
        )
        self._previous_gray = gray
        if not self.config.camera_tampering_enabled:
            return []
        if motion >= self.config.camera_motion_threshold and not visible:
            if self._camera_motion_since is None:
                self._camera_motion_since = at_seconds
            if at_seconds - self._camera_motion_since >= self.config.camera_motion_seconds:
                return self._emit_once(
                    "camera_tampering",
                    at_seconds,
                    min(0.99, motion / 128),
                    None,
                    "A sustained scene change interrupted person detection. Check the camera.",
                )
        else:
            self._camera_motion_since = None
        return []

    def _observe_lying(
        self,
        visible: dict[int, Detection],
        poses: dict[int, PersonPose],
        at_seconds: float,
    ) -> list[BehaviorEvent]:
        events: list[BehaviorEvent] = []
        for track_id, detection in visible.items():
            on_floor = (
                self.floor_zone.contains(_centroid(detection)) if self.floor_zone is not None else None
            )
            posture = assess_posture(detection, poses.get(track_id), self.posture, on_floor)
            if not posture.lying:
                self._lying.pop(track_id, None)
                continue
            state = self._lying.setdefault(track_id, _LyingState(at_seconds))
            state.count += 1
            state.confidence_total += posture.confidence
            state.basis = posture.basis
            if (
                at_seconds - state.since >= self.config.lying_seconds
                and state.count >= self.config.lying_min_observations
            ):
                if state.basis == "pose":
                    reason = (
                        "Sustained torso tilt and pose suggest a possible fall or lying down. Review the video."
                    )
                else:
                    reason = (
                        "Pose was unavailable, so the system used the person box ratio (lower confidence). "
                        "Possible fall or lying down. Review the video."
                    )
                events.extend(
                    self._emit_once(
                        "person_lying",
                        at_seconds,
                        min(0.99, state.confidence_total / state.count),
                        track_id,
                        reason,
                        {"detectionBasis": state.basis},
                    )
                )
        return events

    def _observe_door_zone(self, visible: dict[int, Detection], at_seconds: float) -> list[BehaviorEvent]:
        """Legacy proxy: a person staying at the fridge ROI. Prefer calibrated door ROIs."""
        if self.door_zone is None:
            return []
        at_door = [
            track_id for track_id, detection in visible.items() if self.door_zone.contains(_centroid(detection))
        ]
        if not at_door:
            self._door_since = None
            return []
        if self._door_since is None:
            self._door_since = at_seconds
        if at_seconds - self._door_since < self.config.door_interaction_seconds:
            return []
        return self._emit_once(
            "door_open_suspected",
            at_seconds,
            0.75,
            at_door[0],
            "Sustained activity near the fridge or freezer. Check whether the door is closed.",
        )

    def observe(
        self,
        frame: np.ndarray,
        visible: dict[int, Detection],
        at_seconds: float,
        newly_paid_track_ids: list[int],
        poses: dict[int, PersonPose] | None = None,
    ) -> list[BehaviorEvent]:
        events = self._observe_camera(frame, visible, at_seconds)
        events.extend(self._observe_lying(visible, poses or {}, at_seconds))
        events.extend(self._observe_door_zone(visible, at_seconds))

        if self.damage_watch is not None:
            found = self.damage_watch.observe(frame, visible, at_seconds)
            if found is not None:
                track_id, score = found
                events.extend(
                    self._emit_once(
                        "product_damage",
                        at_seconds,
                        min(0.95, 0.4 + score),
                        track_id,
                        "Possible property damage detected. Review the video.",
                        {"target": "property"},
                    )
                )

        for track_id in newly_paid_track_ids:
            events.extend(
                self._emit_once(
                    "payment_confirmed",
                    at_seconds,
                    1.0,
                    track_id,
                    "A kiosk payment was linked to the tracked person in the kiosk area.",
                )
            )
        return events


def person_exit_details(person: PersonSummary) -> dict:
    return {
        "personId": f"Human {person.track_id}",
        "enteredAtSeconds": round(person.first_seen_seconds, 2),
        "exitedAtSeconds": None if person.exited_at_seconds is None else round(person.exited_at_seconds, 2),
        "dwellSeconds": round(person.dwell_seconds, 1),
        "lastPosition": list(person.last_position) if person.last_position else None,
        "lastZone": person.last_zone,
        "paymentStatus": person.payment_status,
        "paymentEventId": person.payment_event_id,
        "paymentLinkedAtSeconds": (
            None if person.payment_linked_at_seconds is None else round(person.payment_linked_at_seconds, 2)
        ),
        "exitStatus": person.exit_status,
    }


def classify_transition_events(
    transitions: list[Transition] | tuple[Transition, ...],
    people: list[PersonSummary] | tuple[PersonSummary, ...],
    config: BehaviorDetectionConfig,
) -> list[BehaviorEvent]:
    """Visit-level events. Movement alone never produces a theft classification.

    `transitions` and `config` are accepted for API compatibility; the shelf→exit theft rule
    was removed because ROI movement without a payment link is not evidence of theft.
    """
    del transitions, config
    events: list[BehaviorEvent] = []
    for person in people:
        if person.payment_status == "paid":
            events.append(
                BehaviorEvent(
                    "payment_confirmed",
                    person.payment_linked_at_seconds
                    if person.payment_linked_at_seconds is not None
                    else person.last_seen_seconds,
                    1.0,
                    person.track_id,
                    "A kiosk payment was linked to the tracked person in the kiosk area.",
                )
            )
        if person.exit_status == "paid_exit":
            reason = "The tracked person exited after a linked kiosk payment."
        elif person.exit_status == "payment_check_required":
            reason = (
                "The tracked person exited without a linked kiosk payment. Verify the payment records and footage. "
                "Video alone cannot establish theft."
            )
        else:
            continue
        events.append(
            BehaviorEvent(
                "entrance_exit",
                person.exited_at_seconds if person.exited_at_seconds is not None else person.last_seen_seconds,
                1.0 if person.payment_status == "paid" else 0.7,
                person.track_id,
                reason,
                person_exit_details(person),
            )
        )
    return events


@dataclass
class _Track:
    detection: Detection
    missing: int = 0
    velocity: tuple[float, float] = (0.0, 0.0)
    hits: int = 1
    histogram: np.ndarray | None = None
    pose: PersonPose | None = None

    @property
    def centroid(self) -> tuple[int, int]:
        x, y, width, height, _ = self.detection
        return x + width // 2, y + height // 2

    @property
    def predicted_centroid(self) -> tuple[float, float]:
        steps = self.missing + 1
        return (
            self.centroid[0] + self.velocity[0] * steps,
            self.centroid[1] + self.velocity[1] * steps,
        )


def _box_iou(left: Detection, right: Detection) -> float:
    lx, ly, lw, lh, _ = left
    rx, ry, rw, rh, _ = right
    overlap_width = max(0, min(lx + lw, rx + rw) - max(lx, rx))
    overlap_height = max(0, min(ly + lh, ry + rh) - max(ly, ry))
    overlap = overlap_width * overlap_height
    union = lw * lh + rw * rh - overlap
    return overlap / union if union else 0.0


def _intersection_over_smaller(left: Detection, right: Detection) -> float:
    lx, ly, lw, lh, _ = left
    rx, ry, rw, rh, _ = right
    overlap_width = max(0, min(lx + lw, rx + rw) - max(lx, rx))
    overlap_height = max(0, min(ly + lh, ry + rh) - max(ly, ry))
    smaller = min(lw * lh, rw * rh)
    return overlap_width * overlap_height / smaller if smaller else 0.0


def coalesce_person_detections(
    detections: list[Detection], overlap_threshold: float = 0.15
) -> list[Detection]:
    """Merge overlapping HOG sub-boxes that describe the same person."""
    kept: list[Detection] = []
    for candidate in sorted(detections, key=lambda item: item[4], reverse=True):
        match = next(
            (
                index
                for index, existing in enumerate(kept)
                if _intersection_over_smaller(candidate, existing) >= overlap_threshold
            ),
            None,
        )
        if match is None:
            kept.append(candidate)
            continue
        existing = kept[match]
        x = min(candidate[0], existing[0])
        y = min(candidate[1], existing[1])
        right = max(candidate[0] + candidate[2], existing[0] + existing[2])
        bottom = max(candidate[1] + candidate[3], existing[1] + existing[3])
        kept[match] = (x, y, right - x, bottom - y, max(candidate[4], existing[4]))
    return kept


def appearance_histogram(frame: np.ndarray | None, detection: Detection) -> np.ndarray | None:
    """Hue/saturation histogram of the torso area: a simple clothing-colour cue."""
    if frame is None:
        return None
    x, y, width, height, _ = detection
    x1, x2 = max(0, int(x + width * 0.2)), min(frame.shape[1], int(x + width * 0.8))
    y1, y2 = max(0, int(y + height * 0.15)), min(frame.shape[0], int(y + height * 0.6))
    if x2 - x1 < 4 or y2 - y1 < 4:
        return None
    hsv = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    histogram = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
    cv2.normalize(histogram, histogram, 1, 0, cv2.NORM_L1)
    return histogram


def _pose_distance(left: PersonPose | None, right: PersonPose | None, scale: float, min_score: float = 0.3) -> float | None:
    if left is None or right is None or scale <= 0:
        return None
    pairs = [
        (point, right.get(point.name, min_score))
        for point in left.visible(min_score)
    ]
    matched = [(a, b) for a, b in pairs if b is not None]
    if len(matched) < 4:
        return None
    return sum(math.dist((a.x, a.y), (b.x, b.y)) for a, b in matched) / len(matched) / scale


class CentroidTracker:
    """Keeps one Human ID per visitor.

    Matching cost combines centroid distance (with a velocity-predicted position), box IoU,
    box size change, joint positions and a torso colour histogram when available. Tracks
    survive `max_missing` sampled frames without a detection so short occlusions behind a
    fridge or shelf do not create new IDs.
    """

    def __init__(
        self,
        max_distance: float = 90,
        max_missing: int = 12,
        min_confirmed: int = 1,
    ) -> None:
        if min_confirmed < 1:
            raise ValueError("min_confirmed must be positive")
        self.max_distance = max_distance
        self.max_missing = max_missing
        self.min_confirmed = min_confirmed
        self._tracks: dict[int, _Track] = {}
        self._next_id = 1
        self.assignments: dict[int, int] = {}
        self.removed: list[int] = []

    def update(
        self,
        detections: list[Detection],
        poses: list[PersonPose | None] | None = None,
        frame: np.ndarray | None = None,
    ) -> dict[int, Detection]:
        poses = poses if poses is not None else [None] * len(detections)
        histograms = [appearance_histogram(frame, detection) for detection in detections]
        unmatched_tracks = set(self._tracks)
        unmatched_detections = set(range(len(detections)))
        visible: dict[int, Detection] = {}
        self.assignments = {}
        self.removed = []
        candidates: list[tuple[float, int, int]] = []
        for track_id, track in self._tracks.items():
            for index, detection in enumerate(detections):
                x, y, width, height, _ = detection
                centroid = (x + width / 2, y + height / 2)
                old_width, old_height = track.detection[2:4]
                person_scale = max(
                    math.hypot(old_width, old_height),
                    math.hypot(width, height),
                )
                allowed_distance = max(self.max_distance, person_scale * 0.65) * (
                    1 + min(track.missing, 4) * 0.2
                )
                # Velocity helps through short smooth dropouts, but a detector can
                # re-acquire a person after they reverse direction. Keep the last
                # observed centroid as a second gate so extrapolation cannot create
                # a new identity by itself.
                distance = min(
                    math.dist(track.predicted_centroid, centroid),
                    math.dist(track.centroid, centroid),
                )
                iou = _box_iou(track.detection, detection)
                if distance > allowed_distance and iou < 0.05:
                    continue
                old_area = max(1, old_width * old_height)
                size_ratio = max(1, width * height) / old_area
                size_change = abs(math.log(size_ratio))
                if size_change > math.log(4) and iou < 0.05:
                    continue
                appearance = (
                    float(cv2.compareHist(track.histogram, histograms[index], cv2.HISTCMP_BHATTACHARYYA))
                    if track.histogram is not None and histograms[index] is not None
                    else None
                )
                if appearance is not None and appearance > 0.75 and iou < 0.2:
                    continue
                cost = distance / allowed_distance - iou * 0.35 + min(1.0, size_change / math.log(3)) * 0.25
                if appearance is not None:
                    cost += appearance * 0.4
                pose_distance = _pose_distance(track.pose, poses[index], person_scale)
                if pose_distance is not None:
                    cost += min(1.0, pose_distance) * 0.3
                # Global candidate ordering avoids the track-iteration bias of a
                # per-track greedy match.
                candidates.append((cost, track_id, index))

        for _, track_id, index in sorted(candidates):
            if track_id not in unmatched_tracks or index not in unmatched_detections:
                continue
            track = self._tracks[track_id]
            old_x, old_y = track.centroid
            x, y, width, height, _ = detections[index]
            new_centroid = (x + width // 2, y + height // 2)
            steps = track.missing + 1
            observed_velocity = ((new_centroid[0] - old_x) / steps, (new_centroid[1] - old_y) / steps)
            track.velocity = (
                track.velocity[0] * 0.35 + observed_velocity[0] * 0.65,
                track.velocity[1] * 0.35 + observed_velocity[1] * 0.65,
            )
            track.detection = detections[index]
            track.missing = 0
            track.hits += 1
            if histograms[index] is not None:
                track.histogram = (
                    histograms[index]
                    if track.histogram is None
                    else track.histogram * 0.7 + histograms[index] * 0.3
                )
            if poses[index] is not None:
                track.pose = poses[index]
            unmatched_tracks.remove(track_id)
            unmatched_detections.remove(index)
            self.assignments[track_id] = index
            if track.hits >= self.min_confirmed:
                visible[track_id] = track.detection

        for track_id in list(unmatched_tracks):
            track = self._tracks[track_id]
            track.missing += 1
            if track.missing > self.max_missing:
                del self._tracks[track_id]
                self.removed.append(track_id)

        for index in sorted(unmatched_detections):
            track_id = self._next_id
            self._next_id += 1
            track = _Track(detections[index], histogram=histograms[index], pose=poses[index])
            self._tracks[track_id] = track
            self.assignments[track_id] = index
            if track.hits >= self.min_confirmed:
                visible[track_id] = track.detection
        return visible

    @property
    def active_track_ids(self) -> tuple[int, ...]:
        return tuple(self._tracks)

    def retire(self, track_id: int) -> None:
        """End a visit explicitly so a later detection cannot inherit its state."""
        if self._tracks.pop(track_id, None) is not None and track_id not in self.removed:
            self.removed.append(track_id)


def associate_poses(
    tracker: CentroidTracker,
    visible: dict[int, Detection],
    detection_poses: list[PersonPose | None],
) -> dict[int, PersonPose]:
    """A pose belongs to the detection it was estimated from, and that detection belongs to
    exactly one track in the last tracker update; this is the joint-to-Human association."""
    return {
        track_id: pose
        for track_id, index in tracker.assignments.items()
        if track_id in visible and index < len(detection_poses) and (pose := detection_poses[index]) is not None
    }


@dataclass
class _PersonState:
    first_seen_seconds: float
    last_seen_seconds: float
    payment_event_id: str | None = None
    payment_linked_at_seconds: float | None = None
    last_position: tuple[int, int] | None = None
    last_zone: str | None = None
    lost: bool = False
    visited_non_exit: bool = False


def _format_duration(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60:02}:{whole % 60:02}"


class PaymentLinker:
    """Links an external kiosk payment event to exactly one person in the kiosk ROI."""

    def __init__(self, kiosk: VideoZone) -> None:
        self.kiosk = kiosk

    def candidates(self, visible: dict[int, Detection]) -> tuple[int, ...]:
        return tuple(
            sorted(track_id for track_id, detection in visible.items() if self.kiosk.contains(_centroid(detection)))
        )

    def link(
        self,
        notification: PaymentNotification,
        visible: dict[int, Detection],
        people: dict[int, _PersonState],
        at_seconds: float,
    ) -> PaymentLink:
        candidates = self.candidates(visible)
        if not candidates:
            return PaymentLink(notification.event_id, notification.at_seconds, "no_candidate", None, ())
        if len(candidates) > 1:
            return PaymentLink(
                notification.event_id, notification.at_seconds, "multiple_candidates", None, candidates
            )
        track_id = candidates[0]
        person = people[track_id]
        if person.payment_event_id is not None:
            return PaymentLink(notification.event_id, notification.at_seconds, "already_paid", track_id, candidates)
        person.payment_event_id = notification.event_id
        person.payment_linked_at_seconds = at_seconds
        return PaymentLink(notification.event_id, notification.at_seconds, "linked", track_id, candidates)


def _summarize_person(
    track_id: int,
    state: _PersonState,
    exit_zone: VideoZone | None,
) -> PersonSummary:
    paid = state.payment_event_id is not None
    exited_at: float | None = None
    if not state.lost:
        exit_status = "present_at_end"
    elif exit_zone is None or state.last_position is None or not exit_zone.contains(state.last_position):
        # Lost somewhere inside the store (long occlusion): do not call it an exit.
        exit_status = "tracking_lost"
    else:
        exit_status = "paid_exit" if paid else "payment_check_required"
        exited_at = state.last_seen_seconds
    return PersonSummary(
        track_id,
        state.first_seen_seconds,
        state.last_seen_seconds,
        max(0.0, state.last_seen_seconds - state.first_seen_seconds),
        "paid" if paid else "unknown",
        state.payment_event_id,
        state.payment_linked_at_seconds,
        exited_at,
        exit_status,
        state.last_position,
        state.last_zone,
    )


@dataclass
class _ZoneState:
    current: str | None = None
    candidate: str | None = None
    count: int = 0


class RoiTransitionDetector:
    def __init__(self, zones: list[VideoZone], stable_frames: int = 2) -> None:
        if stable_frames < 1:
            raise ValueError("stable_frames must be positive")
        self.zones = zones
        self.stable_frames = stable_frames
        self._states: dict[int, _ZoneState] = {}

    def _zone_at(self, point: tuple[int, int]) -> str | None:
        return next((zone.name for zone in self.zones if zone.contains(point)), None)

    def observe(
        self,
        track_id: int,
        point: tuple[int, int],
        at_seconds: float,
        confidence: float,
    ) -> Transition | None:
        zone = self._zone_at(point)
        state = self._states.setdefault(track_id, _ZoneState())
        if zone == state.current:
            state.candidate, state.count = None, 0
            return None
        if zone != state.candidate:
            state.candidate, state.count = zone, 1
        else:
            state.count += 1
        if state.count < self.stable_frames:
            return None

        previous = state.current
        state.current, state.candidate, state.count = zone, None, 0
        if previous is None or zone is None:
            return None
        return Transition(track_id, previous, zone, at_seconds, confidence)


class HogPersonDetector:
    """OpenCV's bundled, pre-trained HOG/SVM pedestrian detector."""

    def __init__(self, hit_threshold: float = 0.0) -> None:
        self.hit_threshold = hit_threshold
        self.hog = cv2.HOGDescriptor()
        self.hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    def detect(self, frame: np.ndarray) -> list[Detection]:
        boxes, weights = self.hog.detectMultiScale(
            frame,
            hitThreshold=self.hit_threshold,
            winStride=(8, 8),
            padding=(8, 8),
            scale=1.05,
        )
        detections = [
            (int(x), int(y), int(width), int(height), max(0.0, min(1.0, float(weight))))
            for (x, y, width, height), weight in zip(boxes, weights, strict=True)
        ]
        return coalesce_person_detections(detections)


class YoloXPersonDetector:
    """OpenCV Zoo YOLOX-S COCO detector restricted to the person class.

    The model is downloaded separately and remains outside Git. Model and reference
    implementation: OpenCV Zoo, Apache-2.0.
    """

    input_size = 640
    strides = (8, 16, 32)

    def __init__(
        self,
        model_path: str | Path,
        confidence_threshold: float = 0.45,
        nms_threshold: float = 0.5,
    ) -> None:
        path = Path(model_path)
        if not path.is_file():
            raise ValueError(f"YOLOX 모델 파일을 찾을 수 없습니다: {path}")
        self.confidence_threshold = confidence_threshold
        self.nms_threshold = nms_threshold
        self.net = cv2.dnn.readNet(str(path))
        self.net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
        self.net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
        grids: list[np.ndarray] = []
        expanded_strides: list[np.ndarray] = []
        for stride in self.strides:
            size = self.input_size // stride
            grid_x, grid_y = np.meshgrid(np.arange(size), np.arange(size))
            grid = np.stack((grid_x, grid_y), axis=2).reshape(1, -1, 2)
            grids.append(grid)
            expanded_strides.append(np.full((*grid.shape[:2], 1), stride))
        self.grids = np.concatenate(grids, axis=1)[0]
        self.expanded_strides = np.concatenate(expanded_strides, axis=1)[0]

    def detect(self, frame: np.ndarray) -> list[Detection]:
        ratio = min(self.input_size / frame.shape[0], self.input_size / frame.shape[1])
        resized = cv2.resize(
            cv2.cvtColor(frame, cv2.COLOR_BGR2RGB),
            (int(frame.shape[1] * ratio), int(frame.shape[0] * ratio)),
            interpolation=cv2.INTER_LINEAR,
        ).astype(np.float32)
        padded = np.full(
            (self.input_size, self.input_size, 3), 114, dtype=np.float32
        )
        padded[: resized.shape[0], : resized.shape[1]] = resized
        self.net.setInput(np.transpose(padded, (2, 0, 1))[np.newaxis, ...])
        raw = self.net.forward(self.net.getUnconnectedOutLayersNames())[0][0]
        raw[:, :2] = (raw[:, :2] + self.grids) * self.expanded_strides
        raw[:, 2:4] = np.exp(raw[:, 2:4]) * self.expanded_strides

        boxes = np.empty_like(raw[:, :4])
        boxes[:, 0] = raw[:, 0] - raw[:, 2] / 2
        boxes[:, 1] = raw[:, 1] - raw[:, 3] / 2
        boxes[:, 2:4] = raw[:, 2:4]
        person_scores = raw[:, 4] * raw[:, 5]
        keep = cv2.dnn.NMSBoxes(
            boxes.tolist(),
            person_scores.tolist(),
            self.confidence_threshold,
            self.nms_threshold,
        )
        detections: list[Detection] = []
        for index in np.asarray(keep).reshape(-1):
            x, y, width, height = boxes[index] / ratio
            left = max(0, int(round(x)))
            top = max(0, int(round(y)))
            right = min(frame.shape[1], int(round(x + width)))
            bottom = min(frame.shape[0], int(round(y + height)))
            if right <= left or bottom <= top:
                continue
            detections.append(
                (
                    left,
                    top,
                    right - left,
                    bottom - top,
                    float(person_scores[index]),
                )
            )
        return detections


def door_open_event(alert, open_alert_seconds: float) -> BehaviorEvent:
    observation = alert.observation
    return BehaviorEvent(
        "door_open_suspected",
        observation.observed_at_seconds,
        observation.confidence,
        None,
        (
            f"{observation.appliance_label} {observation.door_id} remained open relative to its calibrated baseline for "
            f"at least {open_alert_seconds:g} seconds. Check the door."
        ),
        {
            "applianceId": observation.appliance_id,
            "applianceLabel": observation.appliance_label,
            "applianceType": observation.appliance_type,
            "doorId": observation.door_id,
            "openPercentage": observation.open_percentage,
            "doors": [
                {
                    "doorId": item.door_id,
                    "state": item.state,
                    "openPercentage": item.open_percentage,
                    "confidence": item.confidence,
                    "observedAtSeconds": item.observed_at_seconds,
                }
                for item in alert.doors
            ],
        },
    )


@dataclass(frozen=True)
class OverlaySnapshot:
    """Immutable view published by inference and drawn by the capture thread."""

    visible: dict[int, Detection]
    poses: dict[int, PersonPose]
    paid: frozenset[int]
    first_seen: dict[int, float]
    appliances: tuple = ()
    doors: dict = field(default_factory=dict)
    min_keypoint_score: float = 0.3
    low_confidence: float = 0.35


def draw_overlay(frame: np.ndarray, snapshot: OverlaySnapshot, now_seconds: float) -> None:
    if snapshot.appliances:
        draw_appliances(frame, snapshot.appliances, snapshot.doors)
    for track_id, detection in snapshot.visible.items():
        draw_person(
            frame,
            track_id,
            detection,
            snapshot.poses.get(track_id),
            track_id in snapshot.paid,
            now_seconds - snapshot.first_seen.get(track_id, now_seconds),
            min_keypoint_score=snapshot.min_keypoint_score,
            low_confidence=snapshot.low_confidence,
        )


class AnalysisSession:
    """Per-camera state shared by file analysis and the live CCTV worker."""

    def __init__(
        self,
        zones: list[VideoZone],
        detector: ObjectDetector | None = None,
        *,
        stable_frames: int = 2,
        payment_notifications: list[PaymentNotification] | None = None,
        kiosk_zone: str | None = None,
        behavior_config: BehaviorDetectionConfig | None = None,
        pose_estimator: PoseEstimator | None = None,
        appliances: ApplianceSetup | None = None,
        max_missing: int = 24,
        low_confidence: float = 0.35,
        live: bool = False,
    ) -> None:
        self.notifications = sorted(payment_notifications or [], key=lambda item: item.at_seconds)
        if self.notifications and not kiosk_zone:
            raise ValueError("결제 알림을 연결하려면 kiosk_zone이 필요합니다.")
        self.zones = zones
        self.kiosk = _find_zone(zones, kiosk_zone, "키오스크")
        self.behavior_config = behavior_config
        self.exit_zone = _find_zone(zones, behavior_config.exit_zone if behavior_config else None, "출입구")
        self.behavior_detector = BehaviorDetector(behavior_config, zones) if behavior_config else None
        self.linker = PaymentLinker(self.kiosk) if self.kiosk is not None else None
        self.min_keypoint_score = behavior_config.min_keypoint_score if behavior_config else 0.3
        self.low_confidence = low_confidence
        self.detector = detector or HogPersonDetector()
        self.pose_estimator = pose_estimator
        self.tracker = CentroidTracker(min_confirmed=2, max_missing=max_missing)
        self.transitions = RoiTransitionDetector(zones, stable_frames)
        self.monitor = ApplianceMonitor(appliances) if appliances is not None else None
        self.camera_guard = CameraMotionGuard() if appliances is not None and live else None
        self.live = live
        self.found: list[Transition] = []
        self.behavior_events: list[BehaviorEvent] = []
        self.links: list[PaymentLink] = []
        self.people: dict[int, _PersonState] = {}
        self.visible: dict[int, Detection] = {}
        self.track_poses: dict[int, PersonPose] = {}
        self.processed = 0
        self._notification_index = 0
        self._reported_exits: set[int] = set()

    def add_payment(self, notification: PaymentNotification) -> None:
        """Queue a kiosk payment that arrived while the stream is running."""
        if self.linker is None:
            raise ValueError("결제 알림을 연결하려면 kiosk_zone이 필요합니다.")
        pending = self.notifications[self._notification_index :]
        pending.append(notification)
        pending.sort(key=lambda item: item.at_seconds)
        self.notifications = self.notifications[: self._notification_index] + pending

    def summarize(self, track_id: int) -> PersonSummary:
        return _summarize_person(track_id, self.people[track_id], self.exit_zone)

    def observe(self, frame: np.ndarray, at_seconds: float) -> list[BehaviorEvent]:
        self.processed += 1
        detections = [
            detection
            for detection in self.detector.detect(frame)
            if any(zone.contains(_centroid(detection)) for zone in self.zones)
        ]
        detection_poses: list[PersonPose | None] = (
            self.pose_estimator.estimate(frame, detections)
            if self.pose_estimator and detections
            else [None] * len(detections)
        )
        self.visible = visible = self.tracker.update(detections, detection_poses, frame)
        self.track_poses = associate_poses(self.tracker, visible, detection_poses)

        # A confirmed visitor who disappears from the exit ROI ends immediately so a
        # later similar-looking entrant cannot inherit the previous payment state. A new
        # entrant briefly missed inside the exit ROI keeps the normal max_missing grace.
        if self.exit_zone is not None:
            for track_id in self.tracker.active_track_ids:
                state = self.people.get(track_id)
                if (
                    track_id not in visible
                    and state is not None
                    and state.visited_non_exit
                    and state.last_position is not None
                    and self.exit_zone.contains(state.last_position)
                ):
                    self.tracker.retire(track_id)

        removed = list(self.tracker.removed)
        for track_id in removed:
            if track_id in self.people:
                self.people[track_id].lost = True
        for track_id, detection in visible.items():
            state = self.people.setdefault(track_id, _PersonState(at_seconds, at_seconds))
            state.last_seen_seconds = at_seconds
            state.lost = False
            state.last_position = _centroid(detection)
            state.last_zone = self.transitions._zone_at(state.last_position)
            if self.exit_zone is not None and state.last_zone != self.exit_zone.name:
                state.visited_non_exit = True
            movement = self.transitions.observe(track_id, state.last_position, at_seconds, detection[4])
            if movement is not None:
                self.found.append(movement)

        newly_paid_track_ids: list[int] = []
        while (
            self._notification_index < len(self.notifications)
            and self.notifications[self._notification_index].at_seconds <= at_seconds
        ):
            if self.linker is not None:
                link = self.linker.link(
                    self.notifications[self._notification_index], visible, self.people, at_seconds
                )
                self.links.append(link)
                if link.status == "linked" and link.track_id is not None:
                    newly_paid_track_ids.append(link.track_id)
            self._notification_index += 1

        events: list[BehaviorEvent] = []
        if self.behavior_detector is not None:
            if self.live:
                self.behavior_detector.rearm()
            events.extend(
                self.behavior_detector.observe(
                    frame, visible, at_seconds, newly_paid_track_ids, self.track_poses
                )
            )
        if self.monitor is not None:
            moved = self.camera_guard.moved(frame) if self.camera_guard is not None else False
            _, door_alerts = self.monitor.observe(
                frame, visible.values(), at_seconds, camera_moved=moved
            )
            events.extend(
                door_open_event(alert, self.monitor.setup.open_alert_seconds) for alert in door_alerts
            )
        if self.live and self.behavior_config is not None:
            for track_id in removed:
                if track_id in self.people and track_id not in self._reported_exits:
                    self._reported_exits.add(track_id)
                    events.extend(
                        event
                        for event in classify_transition_events(
                            (), [self.summarize(track_id)], self.behavior_config
                        )
                        if event.kind == "entrance_exit"
                    )
        self.behavior_events.extend(events)
        return events

    def snapshot(self) -> OverlaySnapshot:
        return OverlaySnapshot(
            dict(self.visible),
            dict(self.track_poses),
            frozenset(
                track_id for track_id, state in self.people.items() if state.payment_event_id is not None
            ),
            {track_id: state.first_seen_seconds for track_id, state in self.people.items()},
            self.monitor.setup.appliances if self.monitor is not None else (),
            dict(self.monitor.latest) if self.monitor is not None else {},
            self.min_keypoint_score,
            self.low_confidence,
        )

    def draw(self, frame: np.ndarray, now_seconds: float) -> None:
        draw_overlay(frame, self.snapshot(), now_seconds)

    def finish(self) -> tuple[PersonSummary, ...]:
        """Produce the end-of-file summary used by batch analysis."""
        for track_id, state in self.people.items():
            if track_id not in self.visible and not state.lost:
                if self.exit_zone is None or (
                    state.last_position and self.exit_zone.contains(state.last_position)
                ):
                    state.lost = True
        summaries = tuple(
            _summarize_person(track_id, state, self.exit_zone)
            for track_id, state in sorted(self.people.items())
        )
        if self.behavior_config is not None:
            known = {
                (event.kind, event.track_id)
                for event in self.behavior_events
                if event.track_id is not None
            }
            for event in classify_transition_events(self.found, summaries, self.behavior_config):
                if (event.kind, event.track_id) not in known:
                    self.behavior_events.append(event)
                    known.add((event.kind, event.track_id))
        self.behavior_events.sort(key=lambda event: event.at_seconds)
        return summaries


def analyze_video(
    source: str | Path,
    zones: list[VideoZone],
    detector: ObjectDetector | None = None,
    sample_every: int = 5,
    stable_frames: int = 2,
    annotated_output: str | Path | None = None,
    payment_notifications: list[PaymentNotification] | None = None,
    kiosk_zone: str | None = None,
    behavior_config: BehaviorDetectionConfig | None = None,
    pose_estimator: PoseEstimator | None = None,
    appliances: ApplianceSetup | None = None,
    max_missing: int = 24,
    low_confidence: float = 0.35,
) -> AnalysisReport:
    if sample_every < 1:
        raise ValueError("sample_every must be positive")
    path = Path(source)
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise ValueError(f"영상을 열 수 없습니다: {path}")
    fps = capture.get(cv2.CAP_PROP_FPS)
    total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    if not math.isfinite(fps) or fps <= 0:
        capture.release()
        raise ValueError("영상 FPS 정보를 읽을 수 없습니다.")

    try:
        session = AnalysisSession(
            zones,
            detector,
            stable_frames=stable_frames,
            payment_notifications=payment_notifications,
            kiosk_zone=kiosk_zone,
            behavior_config=behavior_config,
            pose_estimator=pose_estimator,
            appliances=appliances,
            max_missing=max_missing,
            low_confidence=low_confidence,
        )
    except ValueError:
        capture.release()
        raise

    writer: cv2.VideoWriter | None = None
    if annotated_output is not None:
        target = Path(annotated_output)
        target.parent.mkdir(parents=True, exist_ok=True)
        writer = cv2.VideoWriter(
            str(target),
            cv2.VideoWriter_fourcc(*"mp4v"),
            fps,
            (int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)), int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))),
        )
        if not writer.isOpened():
            capture.release()
            raise RuntimeError(f"주석 영상을 만들 수 없습니다: {target}")
    frame_index = 0
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame_index % sample_every == 0:
                session.observe(frame, frame_index / fps)
            if writer is not None:
                session.draw(frame, frame_index / fps)
                writer.write(frame)
            frame_index += 1
    finally:
        capture.release()
        if writer is not None:
            writer.release()
    duration = (total_frames or frame_index) / fps
    summaries = session.finish()
    monitor = session.monitor
    return AnalysisReport(
        str(path),
        duration,
        session.processed,
        tuple(session.found),
        summaries,
        tuple(session.behavior_events),
        tuple(monitor.changes) if monitor is not None else (),
        tuple(session.links),
    )


def probe_video(path: str | Path) -> VideoMetadata:
    command = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height,r_frame_rate:format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True)
    except FileNotFoundError as error:
        raise RuntimeError("ffprobe가 없습니다. macOS에서는 brew install ffmpeg를 실행하세요.") from error
    except subprocess.CalledProcessError as error:
        raise ValueError(f"영상 정보를 읽지 못했습니다: {error.stderr.strip()}") from error
    payload = json.loads(result.stdout)
    if not payload.get("streams"):
        raise ValueError("재생 가능한 영상 스트림이 없습니다.")
    stream = payload["streams"][0]
    numerator, denominator = (int(part) for part in stream["r_frame_rate"].split("/"))
    return VideoMetadata(
        float(payload["format"]["duration"]),
        int(stream["width"]),
        int(stream["height"]),
        numerator / denominator,
    )


def extract_clip(
    source: str | Path,
    destination: str | Path,
    event_seconds: float,
    before_seconds: float = 5,
    after_seconds: float = 5,
) -> Path:
    metadata = probe_video(source)
    start = max(0.0, event_seconds - before_seconds)
    finish = min(metadata.duration_seconds, event_seconds + after_seconds)
    if finish <= start:
        raise ValueError("클립 구간이 영상 범위 밖입니다.")
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-i",
        str(source),
        "-t",
        f"{finish - start:.3f}",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(target),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, text=True)
    except FileNotFoundError as error:
        raise RuntimeError("ffmpeg가 없습니다. macOS에서는 brew install ffmpeg를 실행하세요.") from error
    except subprocess.CalledProcessError as error:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"감지 클립 생성에 실패했습니다: {error.stderr.strip()}") from error
    if not target.is_file() or target.stat().st_size == 0:
        raise RuntimeError("ffmpeg가 빈 클립을 만들었습니다.")
    return target


def build_movement_event(
    event_id: str,
    camera_id: str,
    from_zone: str,
    to_zone: str,
    confidence: float,
    occurred_at: str,
    person_id: int | None = None,
    dwell_seconds: float | None = None,
    payment_event_id: str | None = None,
) -> dict:
    event = {
        "eventId": event_id,
        "type": "alert.movement",
        "occurredAt": occurred_at,
        "cameraId": camera_id,
        "from": from_zone,
        "to": to_zone,
        "unpaid": False,
        "source": "analysis",
        "confidence": round(confidence, 4),
        "reason": "A tracked person moved between monitored areas. Review the video.",
    }
    if person_id is not None:
        event.update(
            {
                "personId": f"Human {person_id}",
                "dwellSeconds": round(max(0.0, dwell_seconds or 0.0), 1),
                "paymentStatus": "paid" if payment_event_id else "unknown",
                "paymentEventId": payment_event_id,
            }
        )
        if payment_event_id:
            event["reason"] = "A kiosk payment was linked to the person in front of the kiosk."
    return event


def build_behavior_alert_event(
    event_id: str,
    camera_id: str,
    behavior: BehaviorEvent,
    occurred_at: str,
) -> dict:
    event = {
        "eventId": event_id,
        "type": "alert.behavior",
        "occurredAt": occurred_at,
        "cameraId": camera_id,
        "category": behavior.kind,
        "confidence": round(behavior.confidence, 4),
        "reason": behavior.reason,
        "personId": f"Human {behavior.track_id}" if behavior.track_id is not None else None,
    }
    for key, value in (behavior.details or {}).items():
        if value is not None:
            event[key] = value
    return event


def build_product_damage_event(
    event_id: str,
    camera_id: str,
    behavior: BehaviorEvent,
    occurred_at: str,
) -> dict:
    """`기물 파손 의심` reuses the existing alert.product_damage contract."""
    return {
        "eventId": event_id,
        "type": "alert.product_damage",
        "occurredAt": occurred_at,
        "cameraId": camera_id,
        "product": None,
        "target": (behavior.details or {}).get("target", "property"),
        "source": "analysis",
        "confidence": round(behavior.confidence, 4),
        "reason": behavior.reason,
        "personId": f"Human {behavior.track_id}" if behavior.track_id is not None else None,
    }


def build_analysis_alert_event(
    event_id: str,
    camera_id: str,
    behavior: BehaviorEvent,
    occurred_at: str,
) -> dict:
    if behavior.kind == "product_damage":
        return build_product_damage_event(event_id, camera_id, behavior, occurred_at)
    return build_behavior_alert_event(event_id, camera_id, behavior, occurred_at)


class KeeperClient:
    def __init__(self, base_url: str, device_key: str, device_id: str = "video-analyzer") -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {"X-Device-Key": device_key, "X-Device-Id": device_id}

    def _request(self, path: str, body: bytes, content_type: str) -> dict:
        request = Request(
            self.base_url + path,
            data=body,
            method="POST",
            headers={**self.headers, "Content-Type": content_type},
        )
        try:
            with urlopen(request, timeout=30) as response:
                data = response.read()
        except (HTTPError, URLError) as error:
            detail = error.read().decode("utf-8", "replace") if isinstance(error, HTTPError) else str(error)
            raise RuntimeError(f"Keeper API 요청 실패: {detail}") from error
        return json.loads(data) if data else {}

    def send_event(self, event: dict) -> dict:
        return self._request(
            "/ingest/events",
            json.dumps(event, ensure_ascii=False).encode("utf-8"),
            "application/json",
        )

    def upload_clip(self, camera_id: str, path: Path) -> dict:
        query = urlencode({"cameraId": camera_id, "kind": "clip", "filename": path.name})
        return self._request(f"/ingest/media?{query}", path.read_bytes(), "video/mp4")


def load_zones(path: str | Path) -> list[VideoZone]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    zones = payload.get("zones") if isinstance(payload, dict) else payload
    if not isinstance(zones, list) or not zones:
        raise ValueError("ROI JSON에는 하나 이상의 zones 배열이 필요합니다.")
    return [
        VideoZone(
            str(item["name"]),
            tuple((int(point[0]), int(point[1])) for point in item["polygon"]),
        )
        for item in zones
    ]


def load_payment_notifications(path: str | Path) -> list[PaymentNotification]:
    """Kiosk payment events: {"eventId", "atSeconds"} or {"eventId", "occurredAt"}.

    `occurredAt` (ISO 8601 with timezone) needs a top-level `videoStartedAt` so it can be
    converted into seconds from the start of the recording.
    """
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    notifications = payload.get("notifications") if isinstance(payload, dict) else payload
    if not isinstance(notifications, list):
        raise ValueError("결제 알림 JSON에는 notifications 배열이 필요합니다.")
    started = payload.get("videoStartedAt") if isinstance(payload, dict) else None
    result: list[PaymentNotification] = []
    for item in notifications:
        if "atSeconds" in item:
            at_seconds = float(item["atSeconds"])
        elif "occurredAt" in item:
            if not started:
                raise ValueError("occurredAt을 쓰려면 videoStartedAt이 필요합니다.")
            at_seconds = (
                datetime.fromisoformat(str(item["occurredAt"])) - datetime.fromisoformat(str(started))
            ).total_seconds()
        else:
            raise ValueError("결제 알림에는 atSeconds 또는 occurredAt이 필요합니다.")
        result.append(PaymentNotification(str(item["eventId"]), at_seconds))
    if any(not item.event_id or item.at_seconds < 0 for item in result):
        raise ValueError("결제 알림의 eventId와 atSeconds를 확인하세요.")
    return result


def load_behavior_config(path: str | Path) -> BehaviorDetectionConfig:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("행동 감지 설정은 JSON 객체여야 합니다.")
    allowed = {field.name for field in fields(BehaviorDetectionConfig)}
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ValueError(f"알 수 없는 행동 감지 설정: {', '.join(unknown)}")
    try:
        return BehaviorDetectionConfig(**payload)
    except TypeError as error:
        raise ValueError(f"행동 감지 설정을 확인하세요: {error}") from error


def _send_with_clip(client, camera_id: str, source: Path, folder: Path, event: dict, at_seconds: float) -> dict:
    client.send_event(event)
    clip_path = extract_clip(source, folder / f"{event['eventId']}.mp4", at_seconds)
    media = client.upload_clip(camera_id, clip_path)
    duration = probe_video(clip_path).duration_seconds
    client.send_event(
        {
            "eventId": f"{event['eventId']}-clip",
            "type": "clip.ready",
            "occurredAt": event["occurredAt"],
            "alertEventId": event["eventId"],
            "duration": f"{int(duration) // 60:02}:{int(round(duration)) % 60:02}",
            "mediaId": media["id"],
        }
    )
    return media


def run_pipeline(
    source: Path,
    zones: list[VideoZone],
    client: KeeperClient,
    camera_id: str,
    camera_name: str,
    camera_location: str,
    sample_every: int,
    payment_notifications: list[PaymentNotification] | None = None,
    kiosk_zone: str | None = None,
    detector: ObjectDetector | None = None,
    behavior_config: BehaviorDetectionConfig | None = None,
    pose_estimator: PoseEstimator | None = None,
    appliances: ApplianceSetup | None = None,
    max_missing: int = 24,
) -> dict:
    now = datetime.now().astimezone().isoformat()
    client.send_event(
        {
            "eventId": f"analysis-{uuid4().hex}-camera-on",
            "type": "camera.status",
            "occurredAt": now,
            "cameraId": camera_id,
            "name": camera_name,
            "location": camera_location,
            "status": "connected",
        }
    )
    sent: list[dict] = []
    sent_behaviors: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="keeper-clips-") as folder:
        annotated_source = Path(folder) / "annotated.mp4"
        report = analyze_video(
            source,
            zones,
            detector=detector,
            sample_every=sample_every,
            annotated_output=annotated_source,
            payment_notifications=payment_notifications,
            kiosk_zone=kiosk_zone,
            behavior_config=behavior_config,
            pose_estimator=pose_estimator,
            appliances=appliances,
            max_missing=max_missing,
        )
        people = {person.track_id: person for person in report.people}
        for transition in report.transitions:
            alert_id = f"analysis-{uuid4().hex}"
            person = people.get(transition.track_id)
            event = build_movement_event(
                alert_id,
                camera_id,
                transition.from_zone,
                transition.to_zone,
                transition.confidence,
                datetime.now().astimezone().isoformat(),
                person_id=transition.track_id,
                dwell_seconds=person.dwell_seconds if person else 0,
                payment_event_id=person.payment_event_id if person else None,
            )
            media = _send_with_clip(client, camera_id, annotated_source, Path(folder), event, transition.at_seconds)
            sent.append({"alertId": alert_id, "mediaId": media["id"], **asdict(transition)})
        for behavior in report.behavior_events:
            alert_id = f"analysis-{uuid4().hex}"
            event = build_analysis_alert_event(
                alert_id, camera_id, behavior, datetime.now().astimezone().isoformat()
            )
            media = _send_with_clip(client, camera_id, annotated_source, Path(folder), event, behavior.at_seconds)
            sent_behaviors.append({"alertId": alert_id, "mediaId": media["id"], **asdict(behavior)})
    return {
        **asdict(report),
        "transitions": sent,
        "behavior_events": sent_behaviors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Keeper 로컬 CCTV 영상 분석")
    parser.add_argument("video", type=Path)
    parser.add_argument("--roi", type=Path, required=True)
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--device-key", required=True)
    parser.add_argument("--device-id", default="video-analyzer")
    parser.add_argument("--camera-id", default="cam-01")
    parser.add_argument("--camera-name", default="Camera 01")
    parser.add_argument("--camera-location", default="Store")
    parser.add_argument("--sample-every", type=int, default=5)
    parser.add_argument(
        "--model",
        type=Path,
        help="OpenCV Zoo YOLOX ONNX 모델 경로. 생략하면 내장 HOG를 사용합니다.",
    )
    parser.add_argument(
        "--pose-model",
        type=Path,
        help="RTMPose SimCC ONNX 모델 경로(end2end.onnx). 생략하면 관절 없이 분석합니다.",
    )
    parser.add_argument(
        "--appliances",
        type=Path,
        help="냉장고·냉동고 및 문별 ROI 보정 JSON",
    )
    parser.add_argument(
        "--payments",
        type=Path,
        help='결제 알림 JSON (예: {"notifications":[{"eventId":"pay-1","atSeconds":6.2}]})',
    )
    parser.add_argument("--kiosk-zone", help="결제 알림을 연결할 키오스크 앞 ROI 이름")
    parser.add_argument(
        "--behavior-config",
        type=Path,
        help="행동 감지 임계값과 ROI 이름을 담은 JSON",
    )
    parser.add_argument("--max-missing", type=int, default=24, help="ID를 유지할 최대 누락 샘플 수")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    behavior = load_behavior_config(args.behavior_config) if args.behavior_config else None
    result = run_pipeline(
        args.video,
        load_zones(args.roi),
        KeeperClient(args.server, args.device_key, args.device_id),
        args.camera_id,
        args.camera_name,
        args.camera_location,
        args.sample_every,
        load_payment_notifications(args.payments) if args.payments else None,
        args.kiosk_zone,
        YoloXPersonDetector(args.model) if args.model else None,
        behavior,
        RtmPoseEstimator(
            args.pose_model,
            min_keypoint_score=behavior.min_keypoint_score if behavior else 0.3,
        )
        if args.pose_model
        else None,
        load_appliance_setup(args.appliances) if args.appliances else None,
        args.max_missing,
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
