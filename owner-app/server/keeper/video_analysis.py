"""Local CCTV file analysis for the Keeper demo.

The built-in detector identifies people and ROI transitions. A person is marked paid only
when an explicit kiosk payment notification arrives while exactly one tracked person is in
the configured kiosk ROI; the analyzer never infers payment from the image. OpenCV is
Apache-2.0 licensed; ffmpeg remains a separately installed system dependency whose codec
licensing depends on the local build.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

import cv2
import numpy as np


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
class PersonSummary:
    track_id: int
    first_seen_seconds: float
    last_seen_seconds: float
    dwell_seconds: float
    payment_status: str
    payment_event_id: str | None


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


class ObjectDetector(Protocol):
    def detect(self, frame: np.ndarray) -> list[Detection]: ...


@dataclass
class _Track:
    detection: Detection
    missing: int = 0
    velocity: tuple[float, float] = (0.0, 0.0)
    hits: int = 1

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


class CentroidTracker:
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

    def update(self, detections: list[Detection]) -> dict[int, Detection]:
        unmatched_tracks = set(self._tracks)
        unmatched_detections = set(range(len(detections)))
        visible: dict[int, Detection] = {}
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
                if distance <= allowed_distance or iou >= 0.05:
                    # Global candidate ordering avoids the track-iteration bias of a
                    # per-track greedy match. IoU breaks close spatial ties.
                    candidates.append((distance / allowed_distance - iou * 0.35, track_id, index))

        for _, track_id, index in sorted(candidates):
            if track_id not in unmatched_tracks or index not in unmatched_detections:
                continue
            track = self._tracks[track_id]
            old_x, old_y = track.centroid
            x, y, width, height, _ = detections[index]
            new_centroid = (x + width // 2, y + height // 2)
            observed_velocity = (new_centroid[0] - old_x, new_centroid[1] - old_y)
            track.velocity = (
                track.velocity[0] * 0.35 + observed_velocity[0] * 0.65,
                track.velocity[1] * 0.35 + observed_velocity[1] * 0.65,
            )
            track.detection = detections[index]
            track.missing = 0
            track.hits += 1
            unmatched_tracks.remove(track_id)
            unmatched_detections.remove(index)
            if track.hits >= self.min_confirmed:
                visible[track_id] = track.detection

        for track_id in list(unmatched_tracks):
            track = self._tracks[track_id]
            track.missing += 1
            if track.missing > self.max_missing:
                del self._tracks[track_id]

        for index in sorted(unmatched_detections):
            track_id = self._next_id
            self._next_id += 1
            track = _Track(detections[index])
            self._tracks[track_id] = track
            if track.hits >= self.min_confirmed:
                visible[track_id] = track.detection
        return visible


@dataclass
class _PersonState:
    first_seen_seconds: float
    last_seen_seconds: float
    payment_event_id: str | None = None


def _format_duration(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60:02}:{whole % 60:02}"


def _draw_person_overlays(
    frame: np.ndarray,
    visible: dict[int, Detection],
    people: dict[int, _PersonState],
    at_seconds: float,
) -> None:
    for track_id, detection in visible.items():
        x, y, width, height, _ = detection
        state = people[track_id]
        paid = state.payment_event_id is not None
        color = (64, 196, 64) if paid else (0, 190, 255)
        label = (
            f"Human {track_id} | Payment {'O' if paid else '?'} | "
            f"Dwell {_format_duration(at_seconds - state.first_seen_seconds)}"
        )
        cv2.rectangle(frame, (x, y), (x + width, y + height), color, 3)
        (text_width, text_height), baseline = cv2.getTextSize(
            label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 1
        )
        label_top = max(0, y - text_height - baseline - 8)
        cv2.rectangle(
            frame,
            (x, label_top),
            (min(frame.shape[1] - 1, x + text_width + 8), y),
            color,
            -1,
        )
        cv2.putText(
            frame,
            label,
            (x + 4, max(text_height + 2, y - baseline - 4)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (20, 20, 20),
            1,
            cv2.LINE_AA,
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


def analyze_video(
    source: str | Path,
    zones: list[VideoZone],
    detector: ObjectDetector | None = None,
    sample_every: int = 5,
    stable_frames: int = 2,
    annotated_output: str | Path | None = None,
    payment_notifications: list[PaymentNotification] | None = None,
    kiosk_zone: str | None = None,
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

    object_detector = detector or HogPersonDetector()
    tracker = CentroidTracker(min_confirmed=2)
    transitions = RoiTransitionDetector(zones, stable_frames)
    found: list[Transition] = []
    people: dict[int, _PersonState] = {}
    notifications = sorted(payment_notifications or [], key=lambda item: item.at_seconds)
    notification_index = 0
    if notifications and not kiosk_zone:
        capture.release()
        raise ValueError("결제 알림을 연결하려면 kiosk_zone이 필요합니다.")
    kiosk = next((zone for zone in zones if zone.name == kiosk_zone), None)
    if kiosk_zone and kiosk is None:
        capture.release()
        raise ValueError(f"키오스크 ROI를 찾을 수 없습니다: {kiosk_zone}")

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
    processed = 0
    frame_index = 0
    visible: dict[int, Detection] = {}
    try:
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame_index % sample_every == 0:
                processed += 1
                at_seconds = frame_index / fps
                detections = [
                    detection
                    for detection in object_detector.detect(frame)
                    if any(
                        zone.contains(
                            (
                                detection[0] + detection[2] // 2,
                                detection[1] + detection[3] // 2,
                            )
                        )
                        for zone in zones
                    )
                ]
                visible = tracker.update(detections)
                for track_id, detection in visible.items():
                    state = people.setdefault(track_id, _PersonState(at_seconds, at_seconds))
                    state.last_seen_seconds = at_seconds
                    x, y, width, height, confidence = detection
                    movement = transitions.observe(
                        track_id,
                        (x + width // 2, y + height // 2),
                        at_seconds,
                        confidence,
                    )
                    if movement is not None:
                        found.append(movement)
                while notification_index < len(notifications) and notifications[notification_index].at_seconds <= at_seconds:
                    notification = notifications[notification_index]
                    eligible = [
                        track_id
                        for track_id, detection in visible.items()
                        if kiosk is not None
                        and kiosk.contains(
                            (detection[0] + detection[2] // 2, detection[1] + detection[3] // 2)
                        )
                    ]
                    if len(eligible) == 1:
                        people[eligible[0]].payment_event_id = notification.event_id
                    notification_index += 1
            if writer is not None:
                _draw_person_overlays(frame, visible, people, frame_index / fps)
                writer.write(frame)
            frame_index += 1
    finally:
        capture.release()
        if writer is not None:
            writer.release()
    duration = (total_frames or frame_index) / fps
    summaries = tuple(
        PersonSummary(
            track_id,
            state.first_seen_seconds,
            state.last_seen_seconds,
            max(0.0, state.last_seen_seconds - state.first_seen_seconds),
            "paid" if state.payment_event_id else "unknown",
            state.payment_event_id,
        )
        for track_id, state in sorted(people.items())
    )
    return AnalysisReport(str(path), duration, processed, tuple(found), summaries)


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
        "reason": "사람 추적 대상이 관심 구역 사이를 이동해 영상 확인이 필요합니다.",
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
            event["reason"] = "키오스크 앞의 단일 추적 대상과 결제 알림이 연결됐습니다."
    return event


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
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    notifications = payload.get("notifications") if isinstance(payload, dict) else payload
    if not isinstance(notifications, list):
        raise ValueError("결제 알림 JSON에는 notifications 배열이 필요합니다.")
    result = [
        PaymentNotification(str(item["eventId"]), float(item["atSeconds"]))
        for item in notifications
    ]
    if any(not item.event_id or item.at_seconds < 0 for item in result):
        raise ValueError("결제 알림의 eventId와 atSeconds를 확인하세요.")
    return result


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
        )
        people = {person.track_id: person for person in report.people}
        for transition in report.transitions:
            alert_id = f"analysis-{uuid4().hex}"
            occurred_at = datetime.now().astimezone().isoformat()
            person = people.get(transition.track_id)
            event = build_movement_event(
                alert_id,
                camera_id,
                transition.from_zone,
                transition.to_zone,
                transition.confidence,
                occurred_at,
                person_id=transition.track_id,
                dwell_seconds=person.dwell_seconds if person else 0,
                payment_event_id=person.payment_event_id if person else None,
            )
            client.send_event(event)
            clip_path = extract_clip(
                annotated_source, Path(folder) / f"{alert_id}.mp4", transition.at_seconds
            )
            media = client.upload_clip(camera_id, clip_path)
            duration = probe_video(clip_path).duration_seconds
            client.send_event(
                {
                    "eventId": f"{alert_id}-clip",
                    "type": "clip.ready",
                    "occurredAt": occurred_at,
                    "alertEventId": alert_id,
                    "duration": f"{int(duration) // 60:02}:{int(round(duration)) % 60:02}",
                    "mediaId": media["id"],
                }
            )
            sent.append({"alertId": alert_id, "mediaId": media["id"], **asdict(transition)})
    return {**asdict(report), "transitions": sent}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Keeper 로컬 CCTV 영상 분석")
    parser.add_argument("video", type=Path)
    parser.add_argument("--roi", type=Path, required=True)
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--device-key", required=True)
    parser.add_argument("--device-id", default="video-analyzer")
    parser.add_argument("--camera-id", default="cam-01")
    parser.add_argument("--camera-name", default="카메라 01")
    parser.add_argument("--camera-location", default="매장")
    parser.add_argument("--sample-every", type=int, default=5)
    parser.add_argument(
        "--model",
        type=Path,
        help="OpenCV Zoo YOLOX ONNX 모델 경로. 생략하면 내장 HOG를 사용합니다.",
    )
    parser.add_argument(
        "--payments",
        type=Path,
        help='결제 알림 JSON (예: {"notifications":[{"eventId":"pay-1","atSeconds":6.2}]})',
    )
    parser.add_argument("--kiosk-zone", help="결제 알림을 연결할 키오스크 앞 ROI 이름")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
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
    )
    rendered = json.dumps(result, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
