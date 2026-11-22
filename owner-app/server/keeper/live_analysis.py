"""Live CCTV analysis: detect incidents, keep a short ring buffer, send alerts with clips.

    python -m keeper.live_analysis --source rtsp://... --camera-id cam-01 --roi roi.json

Pipeline per camera (one process per camera keeps cameras isolated):

    capture thread ──► ring buffer (2 s mp4v segments on disk, ~pre-roll only)
         │  (every 1/inference_fps s, bounded queue, oldest frame dropped)
         ▼
    inference thread ──► AnalysisSession (YOLOX → RTMPose → tracker → rules)
         │  incidents (cooldown-deduplicated)
         ▼
    uploader thread ──► alert event now ─► H.264 clip after the post window ─► clip.ready

Only the event windows (default 10 s before + 15 s after) leave the machine. Payment state
comes exclusively from kiosk payment events (PaymentInbox); the video never decides it.
"""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

import cv2
import numpy as np

from .appliances import load_appliance_setup
from .pose import RtmPoseEstimator
from .live_overlay import MotionOverlay
from .video_analysis import (
    AnalysisSession,
    BehaviorDetectionConfig,
    BehaviorEvent,
    KeeperClient,
    OverlaySnapshot,
    PaymentNotification,
    VideoZone,
    YoloXPersonDetector,
    build_analysis_alert_event,
    draw_overlay,
    load_behavior_config,
    load_zones,
)

logger = logging.getLogger("keeper.live")

_SENTINEL = object()


# --- configuration ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LiveConfig:
    camera_id: str
    camera_name: str = "Camera"
    camera_location: str = "Store"
    inference_fps: float = 3.0
    pre_seconds: float = 10.0
    post_seconds: float = 15.0
    segment_seconds: float = 2.0
    cooldown_seconds: float = 30.0
    max_clip_seconds: float = 60.0
    queue_size: int = 2
    reconnect_initial_seconds: float = 1.0
    reconnect_max_seconds: float = 30.0
    max_reconnect_attempts: int | None = None
    upload_attempts: int = 3
    upload_backoff_seconds: float = 2.0

    def __post_init__(self) -> None:
        if self.inference_fps <= 0:
            raise ValueError("inference_fps는 0보다 커야 합니다.")
        if self.pre_seconds < 0 or self.post_seconds < 0 or self.segment_seconds <= 0:
            raise ValueError("pre/post 구간은 0 이상, segment_seconds는 0보다 커야 합니다.")
        if self.queue_size < 1 or self.upload_attempts < 1:
            raise ValueError("queue_size와 upload_attempts는 1 이상이어야 합니다.")
        if self.max_clip_seconds < self.pre_seconds + self.post_seconds:
            raise ValueError("max_clip_seconds는 pre_seconds + post_seconds 이상이어야 합니다.")


# --- source handling ---------------------------------------------------------------------------


def redact_source(spec: str) -> str:
    """Hide RTSP passwords and query tokens before anything is logged."""
    if "://" not in spec:
        return spec
    parts = urlsplit(spec)
    netloc = parts.netloc
    if "@" in netloc:
        userinfo, host = netloc.rsplit("@", 1)
        user = userinfo.split(":", 1)[0]
        netloc = f"{user}:***@{host}" if ":" in userinfo else f"{user}@{host}"
    query = "&".join(f"{key}=***" for key, _ in parse_qsl(parts.query, keep_blank_values=True))
    return f"{parts.scheme}://{netloc}{parts.path}" + (f"?{query}" if query else "")


def _default_capture(spec: str):
    if spec.isdigit():
        return cv2.VideoCapture(int(spec))
    if "://" in spec:
        return cv2.VideoCapture(spec, cv2.CAP_FFMPEG)
    return cv2.VideoCapture(spec)


class VideoSource:
    """RTSP URL, USB camera number or local file, with stream timestamps in seconds.

    Live sources use a monotonic clock that keeps running across reconnects, so clip windows
    stay consistent. Files use frame_index / fps and can be paced at real time.
    """

    def __init__(
        self,
        spec: str,
        realtime: bool = False,
        capture_factory: Callable[[str], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.spec = spec
        self.redacted = redact_source(spec)
        self.is_file = not spec.isdigit() and "://" not in spec
        self.realtime = realtime
        self._factory = capture_factory or _default_capture
        self._clock = clock
        self._sleep = sleep
        self.capture = None
        self.fps = 0.0
        self.size = (0, 0)
        self._frames_read = 0
        self._epoch: float | None = None
        self._play_started: float | None = None

    def open(self) -> bool:
        capture = self._factory(self.spec)
        if capture is None or not capture.isOpened():
            if capture is not None:
                capture.release()
            return False
        self.capture = capture
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0)
        # Keep the source FPS; some RTSP cameras report 0 or nonsense, fall back to 15.
        self.fps = fps if math.isfinite(fps) and 1 <= fps <= 120 else 15.0
        self.size = (int(capture.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0))
        now = self._clock()
        if self._epoch is None:
            self._epoch = now
        self._play_started = now - self._frames_read / self.fps
        return True

    def read(self) -> tuple[np.ndarray, float] | None:
        if self.capture is None:
            return None
        ok, frame = self.capture.read()
        if not ok or frame is None:
            return None
        if self.is_file:
            at = self._frames_read / self.fps
            self._frames_read += 1
            if self.realtime and self._play_started is not None:
                delay = self._play_started + at - self._clock()
                if delay > 0:
                    self._sleep(delay)
        else:
            at = self._clock() - (self._epoch or 0.0)
        if self.size == (0, 0):
            self.size = (frame.shape[1], frame.shape[0])
        return frame, at

    def release(self) -> None:
        if self.capture is not None:
            self.capture.release()
            self.capture = None


# --- ring buffer and clip export ---------------------------------------------------------------


def ffmpeg_executable() -> str:
    found = os.environ.get("KEEPER_FFMPEG") or shutil.which("ffmpeg")
    if not found:
        raise RuntimeError("ffmpeg가 없습니다. macOS에서는 brew install ffmpeg를 실행하거나 KEEPER_FFMPEG를 지정하세요.")
    return found


def format_clip_duration(seconds: float) -> str:
    whole = max(0, int(round(seconds)))
    return f"{whole // 60:02}:{whole % 60:02}"


@dataclass
class _Segment:
    path: Path
    timestamps: list[float] = field(default_factory=list)

    @property
    def start(self) -> float:
        return self.timestamps[0]

    @property
    def end(self) -> float:
        return self.timestamps[-1]


@dataclass(frozen=True)
class ClipFile:
    path: Path
    start_seconds: float
    end_seconds: float
    frames: int
    duration_seconds: float


class SegmentRecorder:
    """Short compressed segments on disk instead of raw frames in memory.

    Each segment remembers the stream timestamp of every frame so clips can be cut exactly
    by time, even across reconnect gaps.
    """

    def __init__(self, folder: Path, segment_seconds: float = 2.0) -> None:
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.segment_seconds = segment_seconds
        self.lock = threading.Lock()
        self.completed: list[_Segment] = []
        self.current: _Segment | None = None
        self._writer: cv2.VideoWriter | None = None
        self._size: tuple[int, int] | None = None
        self._counter = 0
        self._pinned: dict[Path, int] = {}
        self.latest_ts = -math.inf
        self.fps = 15.0

    def _roll_locked(self) -> None:
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        if self.current is not None:
            if self.current.timestamps:
                self.completed.append(self.current)
            else:
                self.current.path.unlink(missing_ok=True)
        self.current = None

    def write(self, frame: np.ndarray, at_seconds: float, fps: float) -> None:
        size = (frame.shape[1], frame.shape[0])
        with self.lock:
            if (
                self.current is None
                or size != self._size
                or at_seconds - self.current.start >= self.segment_seconds
            ):
                self._roll_locked()
                self._counter += 1
                path = self.folder / f"segment-{self._counter:06d}.mp4"
                writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
                if not writer.isOpened():
                    raise RuntimeError(f"버퍼 세그먼트를 만들 수 없습니다: {path}")
                self._writer, self._size, self.fps = writer, size, fps
                self.current = _Segment(path)
            self._writer.write(frame)
            self.current.timestamps.append(at_seconds)
            self.latest_ts = at_seconds

    def mark_gap(self) -> None:
        with self.lock:
            self._roll_locked()

    def cleanup(self, keep_from: float) -> int:
        """Delete segments that ended before `keep_from` and are not being exported."""
        removed = 0
        with self.lock:
            kept = []
            for segment in self.completed:
                if segment.end < keep_from and not self._pinned.get(segment.path):
                    segment.path.unlink(missing_ok=True)
                    removed += 1
                else:
                    kept.append(segment)
            self.completed = kept
        return removed

    def export(self, start: float, end: float, destination: Path) -> ClipFile | None:
        with self.lock:
            if self.current is not None and self.current.timestamps and self.current.start <= end:
                self._roll_locked()
            segments = [segment for segment in self.completed if segment.end >= start and segment.start <= end]
            for segment in segments:
                self._pinned[segment.path] = self._pinned.get(segment.path, 0) + 1
            fps = self.fps
        try:
            return self._encode(segments, start, end, destination, fps)
        finally:
            with self.lock:
                for segment in segments:
                    self._pinned[segment.path] -= 1

    @staticmethod
    def _encode(segments: list[_Segment], start: float, end: float, destination: Path, fps: float) -> ClipFile | None:
        process = None
        size: tuple[int, int] | None = None
        frames = 0
        first = last = None
        try:
            for segment in segments:
                capture = cv2.VideoCapture(str(segment.path))
                try:
                    for at in segment.timestamps:
                        ok, frame = capture.read()
                        if not ok:
                            break
                        if at < start or at > end:
                            continue
                        if process is None:
                            size = (frame.shape[1], frame.shape[0])
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            process = subprocess.Popen(
                                [
                                    ffmpeg_executable(), "-v", "error", "-y",
                                    "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}",
                                    "-r", f"{fps:.3f}", "-i", "-", "-an",
                                    "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(destination),
                                ],
                                stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE,
                            )
                        if (frame.shape[1], frame.shape[0]) != size:
                            frame = cv2.resize(frame, size)
                        process.stdin.write(np.ascontiguousarray(frame).tobytes())
                        frames += 1
                        first = at if first is None else first
                        last = at
                finally:
                    capture.release()
        except BaseException:
            if process is not None:
                process.kill()
                process.wait()
            destination.unlink(missing_ok=True)
            raise
        if process is None:
            return None
        _, stderr = process.communicate()
        if process.returncode != 0 or not destination.is_file() or destination.stat().st_size == 0:
            destination.unlink(missing_ok=True)
            raise RuntimeError(f"H.264 클립 인코딩 실패: {stderr.decode('utf-8', 'replace').strip()}")
        return ClipFile(destination, first, last, frames, frames / fps)

    def close(self) -> None:
        with self.lock:
            self._roll_locked()
            self.completed = []
        shutil.rmtree(self.folder, ignore_errors=True)


@dataclass(frozen=True)
class ClipInfo:
    codec: str
    pixel_format: str
    width: int
    height: int
    frames: int


def verify_clip_decodes(path: str | Path) -> int:
    """Decode every frame with ffmpeg; raise on any decode error. Returns the frame count."""
    result = subprocess.run(
        [ffmpeg_executable(), "-v", "error", "-xerror", "-nostats", "-i", str(path),
         "-map", "0:v:0", "-f", "null", "-progress", "pipe:1", "-"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0 or result.stderr.strip():
        raise RuntimeError(f"클립 디코딩 오류: {result.stderr.strip()}")
    counts = re.findall(r"^frame=(\d+)$", result.stdout, re.MULTILINE)
    return int(counts[-1]) if counts else 0


def describe_clip(path: str | Path) -> ClipInfo:
    result = subprocess.run([ffmpeg_executable(), "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    match = re.search(r"Video: (\w+)[^,]*, (\w+)[^,]*,(?:[^,]*,)*? (\d+)x(\d+)", result.stderr)
    if match is None:
        raise RuntimeError(f"영상 스트림 정보를 읽지 못했습니다: {path}")
    codec, pixel_format, width, height = match.groups()
    return ClipInfo(codec, pixel_format, int(width), int(height), verify_clip_decodes(path))


# --- incidents ------------------------------------------------------------------------------------


@dataclass
class Incident:
    incident_id: str
    key: tuple
    event: BehaviorEvent
    first_at: float
    last_at: float
    repeats: int = 0
    alert_sent: bool = False


class IncidentTracker:
    """Groups repeated detections of the same category and Human into one incident."""

    def __init__(self, cooldown_seconds: float) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._latest: dict[tuple, Incident] = {}

    @staticmethod
    def key_for(event: BehaviorEvent) -> tuple:
        details = event.details or {}
        if event.kind == "door_open_suspected" and details.get("applianceId"):
            return (event.kind, details.get("applianceId"), details.get("doorId"))
        return (event.kind, event.track_id)

    def latest_for(self, event: BehaviorEvent) -> Incident | None:
        return self._latest.get(self.key_for(event))

    def offer(self, event: BehaviorEvent) -> Incident | None:
        """Return a new incident, or None when the detection continues an existing one."""
        key = self.key_for(event)
        current = self._latest.get(key)
        if current is not None and event.at_seconds - current.last_at <= self.cooldown_seconds:
            current.last_at = max(current.last_at, event.at_seconds)
            current.repeats += 1
            return None
        incident = Incident(f"live-{uuid4().hex}", key, event, event.at_seconds, event.at_seconds)
        self._latest[key] = incident
        return incident


@dataclass
class ClipJob:
    start: float
    end: float
    incidents: list[Incident]


class ClipPlanner:
    """Turns incidents into clip windows; overlapping windows share one clip."""

    def __init__(self, pre_seconds: float, post_seconds: float, max_clip_seconds: float) -> None:
        self.pre_seconds = pre_seconds
        self.post_seconds = post_seconds
        self.max_clip_seconds = max_clip_seconds
        self.pending: list[ClipJob] = []

    def add(self, incident: Incident) -> ClipJob:
        start = max(0.0, incident.first_at - self.pre_seconds)
        end = incident.last_at + self.post_seconds
        for job in self.pending:
            if start <= job.end and end >= job.start and max(end, job.end) - min(start, job.start) <= self.max_clip_seconds:
                job.start, job.end = min(start, job.start), max(end, job.end)
                job.incidents.append(incident)
                return job
        job = ClipJob(start, end, [incident])
        self.pending.append(job)
        return job

    def extend(self, incident: Incident) -> None:
        for job in self.pending:
            if incident in job.incidents:
                job.end = min(max(job.end, incident.last_at + self.post_seconds), job.start + self.max_clip_seconds)

    def ready(self, latest_ts: float) -> list[ClipJob]:
        done = [job for job in self.pending if job.end <= latest_ts]
        self.pending = [job for job in self.pending if job not in done]
        return done

    def flush(self, latest_ts: float) -> list[ClipJob]:
        jobs, self.pending = self.pending, []
        for job in jobs:
            job.end = max(job.start, min(job.end, latest_ts))
        return jobs

    def oldest_start(self) -> float | None:
        return min((job.start for job in self.pending), default=None)


# --- delivery ------------------------------------------------------------------------------------


def with_retries(
    action: Callable[[], object],
    attempts: int,
    backoff_seconds: float,
    sleep: Callable[[float], None],
    what: str,
):
    """Bounded retries with exponential back-off; the last error is re-raised."""
    for attempt in range(1, attempts + 1):
        try:
            return action()
        except Exception as error:  # network, HTTP 5xx, ffmpeg …
            logger.warning("%s 실패 (%d/%d): %s", what, attempt, attempts, error)
            if attempt == attempts:
                raise
            sleep(backoff_seconds * 2 ** (attempt - 1))
    return None


@dataclass
class LiveStats:
    frames_captured: int = 0
    frames_inferred: int = 0
    frames_dropped: int = 0
    reconnects: int = 0
    alerts_sent: int = 0
    clips_uploaded: int = 0
    delivery_failures: int = 0
    inference_seconds: list[float] = field(default_factory=list)
    started_at: float = field(default_factory=time.monotonic)

    def summary(self) -> dict:
        elapsed = max(1e-6, time.monotonic() - self.started_at)
        latencies = sorted(self.inference_seconds)
        result = {
            "framesCaptured": self.frames_captured,
            "framesInferred": self.frames_inferred,
            "framesDropped": self.frames_dropped,
            "captureFps": round(self.frames_captured / elapsed, 2),
            "inferenceFps": round(self.frames_inferred / elapsed, 2),
            "avgInferenceMs": round(1000 * sum(latencies) / len(latencies), 1) if latencies else None,
            "p95InferenceMs": round(1000 * latencies[int(0.95 * (len(latencies) - 1))], 1) if latencies else None,
            "reconnects": self.reconnects,
            "alertsSent": self.alerts_sent,
            "clipsUploaded": self.clips_uploaded,
            "deliveryFailures": self.delivery_failures,
        }
        try:
            import psutil  # optional, only for reporting

            result["rssMb"] = round(psutil.Process().memory_info().rss / 1024 / 1024, 1)
        except ImportError:
            pass
        return result


# --- payment inbox -----------------------------------------------------------------------------


@dataclass(frozen=True)
class KioskPayment:
    event_id: str
    occurred_at: datetime | None = None
    at_seconds: float | None = None


class PaymentInbox:
    """Receives kiosk payment events on a local HTTP port.

    Same shape and authentication as the server's ingest API: POST /payments with
    `X-Device-Key` and {"eventId": "...", "occurredAt": "<ISO 8601 with timezone>"}.
    Bind to 127.0.0.1 or the store LAN only. Duplicated eventIds (kiosk retries) are ignored.
    """

    def __init__(self, host: str, port: int, device_key: str, on_payment: Callable[[KioskPayment], None]) -> None:
        if not device_key:
            raise ValueError("결제 수신에는 기기 키가 필요합니다.")
        self.host, self.requested_port = host, port
        self._key = device_key.encode()
        self._on_payment = on_payment
        self._seen: set[str] = set()
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return self._server.server_address[1] if self._server else self.requested_port

    def _accept(self, body: dict) -> KioskPayment:
        event_id = body.get("eventId")
        if not isinstance(event_id, str) or not 1 <= len(event_id) <= 100:
            raise ValueError("eventId")
        if "occurredAt" in body:
            occurred = datetime.fromisoformat(str(body["occurredAt"]))
            if occurred.tzinfo is None:
                raise ValueError("occurredAt")
            return KioskPayment(event_id, occurred_at=occurred)
        if isinstance(body.get("atSeconds"), (int, float)) and body["atSeconds"] >= 0:
            return KioskPayment(event_id, at_seconds=float(body["atSeconds"]))
        raise ValueError("occurredAt")

    def start(self) -> None:
        inbox = self

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, code: int, payload: dict) -> None:
                data = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):  # noqa: N802
                if self.path != "/payments":
                    return self._reply(404, {"error": "not found"})
                key = (self.headers.get("X-Device-Key") or "").encode()
                if not hmac.compare_digest(key, inbox._key):
                    return self._reply(401, {"error": "unauthorized"})
                length = int(self.headers.get("Content-Length") or 0)
                if not 0 < length <= 4096:
                    return self._reply(400, {"error": "body"})
                try:
                    payment = inbox._accept(json.loads(self.rfile.read(length)))
                except (ValueError, TypeError, json.JSONDecodeError) as error:
                    return self._reply(400, {"error": f"invalid {error}"})
                with inbox._lock:
                    duplicate = payment.event_id in inbox._seen
                    inbox._seen.add(payment.event_id)
                if not duplicate:
                    inbox._on_payment(payment)
                logger.info("키오스크 결제 수신: %s%s", payment.event_id, " (중복)" if duplicate else "")
                return self._reply(202, {"status": "duplicate" if duplicate else "accepted"})

            def log_message(self, format, *args):  # noqa: A002 - never log headers (device key)
                return

        self._server = ThreadingHTTPServer((self.host, self.requested_port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, name="payment-inbox", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


# --- worker --------------------------------------------------------------------------------------


class LiveCameraWorker:
    def __init__(
        self,
        config: LiveConfig,
        source: VideoSource,
        session: AnalysisSession,
        client,
        work_dir: str | Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.source = source
        self.session = session
        self.client = client
        self.sleep = sleep
        self.wall_clock = wall_clock
        base = Path(work_dir) if work_dir else None
        if base is None:
            self.work_dir = Path(tempfile.mkdtemp(prefix="keeper-live-"))
        elif base.exists():
            # Never delete a directory the operator owns; work in a private subfolder.
            self.work_dir = Path(tempfile.mkdtemp(prefix=f"{config.camera_id}-", dir=base))
        else:
            base.mkdir(parents=True)
            self.work_dir = base
        self.recorder = SegmentRecorder(self.work_dir / "segments", config.segment_seconds)
        self.tracker = IncidentTracker(config.cooldown_seconds)
        self.planner = ClipPlanner(config.pre_seconds, config.post_seconds, config.max_clip_seconds)
        self.incidents: list[Incident] = []
        self.stats = LiveStats()
        self.on_frame: Callable[[float], None] | None = None
        self._snapshot: OverlaySnapshot | None = None
        self._plan_lock = threading.Lock()
        self._payments: queue.SimpleQueue = queue.SimpleQueue()
        self._infer_queue: queue.Queue = queue.Queue(maxsize=config.queue_size)
        self._outbox: queue.Queue = queue.Queue()
        self._connected = False
        self._epoch_wall: float | None = None
        self._last_sampled: float | None = None
        self._threaded = False
        self._logged_links = 0
        self._motion_overlay = MotionOverlay()
        self._overlay_packet = None
        self._preview = queue.Queue(maxsize=1)

    # payments -------------------------------------------------------------------------------
    def submit_payment(self, event_id: str, occurred_at: datetime | None = None, at_seconds: float | None = None) -> None:
        if at_seconds is None:
            if occurred_at is None:
                raise ValueError("occurredAt 또는 atSeconds가 필요합니다.")
            epoch = self._epoch_wall if self._epoch_wall is not None else occurred_at.timestamp()
            at_seconds = max(0.0, occurred_at.timestamp() - epoch)
        self._payments.put(PaymentNotification(event_id, at_seconds))

    def accept_kiosk_payment(self, payment: KioskPayment) -> None:
        self.submit_payment(payment.event_id, payment.occurred_at, payment.at_seconds)

    # helpers ----------------------------------------------------------------------------------
    def _iso(self, at_seconds: float) -> str:
        epoch = self._epoch_wall if self._epoch_wall is not None else self.wall_clock()
        return datetime.fromtimestamp(epoch + at_seconds).astimezone().isoformat()

    def _camera_status(self, connected: bool) -> None:
        if connected == self._connected:
            return
        self._connected = connected
        self._dispatch(
            (
                "event",
                {
                    "eventId": f"live-{uuid4().hex}-camera",
                    "type": "camera.status",
                    "occurredAt": datetime.now().astimezone().isoformat(),
                    "cameraId": self.config.camera_id,
                    "name": self.config.camera_name,
                    "location": self.config.camera_location,
                    "status": "connected" if connected else "disconnected",
                },
                None,
                "카메라 상태 전송",
            )
        )

    def _dispatch(self, task) -> None:
        if self._threaded:
            self._outbox.put(task)
        else:
            self._process(task)

    # capture ----------------------------------------------------------------------------------
    def run(self, stop_event: threading.Event | None = None, threaded: bool = True) -> LiveStats:
        stop = stop_event or threading.Event()
        self._threaded = threaded
        capture_done = threading.Event()
        workers: list[threading.Thread] = []
        if threaded:
            workers = [
                threading.Thread(target=self._inference_loop, args=(capture_done,), name=f"infer-{self.config.camera_id}", daemon=True),
                threading.Thread(target=self._upload_loop, name=f"upload-{self.config.camera_id}", daemon=True),
            ]
            for worker in workers:
                worker.start()
            threading.Thread(target=self._preview_loop, daemon=True).start()
        try:
            self._capture_loop(stop)
        finally:
            capture_done.set()
            self._shutdown(workers)
        return self.stats

    def _capture_loop(self, stop: threading.Event) -> None:
        attempts = 0
        delay = self.config.reconnect_initial_seconds
        logger.info("[%s] 입력 연결 시도: %s", self.config.camera_id, self.source.redacted)
        while not stop.is_set():
            if not self.source.open():
                attempts += 1
                if self.config.max_reconnect_attempts is not None and attempts > self.config.max_reconnect_attempts:
                    logger.error("[%s] 재연결 포기: %s", self.config.camera_id, self.source.redacted)
                    break
                logger.warning("[%s] 연결 실패, %.1f초 후 재시도: %s", self.config.camera_id, delay, self.source.redacted)
                self.sleep(delay)
                delay = min(delay * 2, self.config.reconnect_max_seconds)
                continue
            if attempts or self.stats.frames_captured:
                self.stats.reconnects += 1
            attempts, delay = 0, self.config.reconnect_initial_seconds
            logger.info("[%s] 연결됨 %.1f fps %sx%s: %s", self.config.camera_id, self.source.fps, *self.source.size, self.source.redacted)
            self._camera_status(True)
            while not stop.is_set():
                item = self.source.read()
                if item is None:
                    break
                self._on_capture(*item)
            self.source.release()
            self.recorder.mark_gap()
            if stop.is_set():
                break
            if self.source.is_file:
                logger.info("[%s] 영상 파일 끝", self.config.camera_id)
                break
            logger.warning("[%s] 입력 끊김: %s", self.config.camera_id, self.source.redacted)
            self._camera_status(False)

    def _on_capture(self, frame: np.ndarray, at_seconds: float) -> None:
        self.stats.frames_captured += 1
        if self._epoch_wall is None:
            self._epoch_wall = self.wall_clock() - at_seconds
        interval = 1.0 / self.config.inference_fps
        if self._last_sampled is None or at_seconds - self._last_sampled >= interval - 1e-6:
            self._last_sampled = at_seconds
            raw = frame.copy()
            if self._threaded:
                self._enqueue_latest(raw, at_seconds)
            else:
                self._infer(raw, at_seconds)
        packet = self._overlay_packet
        snapshot = self._motion_overlay.update(frame, packet, at_seconds) if packet is not None else None
        if snapshot is not None:
            draw_overlay(frame, snapshot, at_seconds)
        if self._threaded and self.stats.frames_captured % 2 == 0:
            small = cv2.resize(frame, (960, 540))
            ok, jpeg = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, 75])
            if ok:
                try:
                    self._preview.get_nowait()
                except queue.Empty:
                    pass
                self._preview.put_nowait(jpeg.tobytes())
        self.recorder.write(frame, at_seconds, self.source.fps or 15.0)
        with self._plan_lock:
            ready = self.planner.ready(at_seconds)
            oldest = self.planner.oldest_start()
        for job in ready:
            self._dispatch(("clip", job, None, "클립"))
        keep_from = at_seconds - self.config.pre_seconds - self.config.segment_seconds
        if oldest is not None:
            keep_from = min(keep_from, oldest)
        if self.stats.frames_captured % 30 == 0:
            self.recorder.cleanup(keep_from)
        if self.on_frame is not None:
            self.on_frame(at_seconds)

    def _enqueue_latest(self, frame: np.ndarray, at_seconds: float) -> None:
        """Bounded queue; when inference falls behind the oldest waiting frame is dropped."""
        while True:
            try:
                self._infer_queue.put_nowait((frame, at_seconds))
                return
            except queue.Full:
                try:
                    self._infer_queue.get_nowait()
                    self.stats.frames_dropped += 1
                except queue.Empty:
                    pass

    # inference --------------------------------------------------------------------------------
    def _inference_loop(self, capture_done: threading.Event) -> None:
        while True:
            try:
                item = self._infer_queue.get(timeout=0.2)
            except queue.Empty:
                if capture_done.is_set():
                    return
                continue
            if item is _SENTINEL:
                return
            try:
                self._infer(*item)
            except Exception:  # keep the camera running; log and continue
                logger.exception("[%s] 추론 오류", self.config.camera_id)

    def _infer(self, frame: np.ndarray, at_seconds: float) -> None:
        while True:
            try:
                self.session.add_payment(self._payments.get_nowait())
            except queue.Empty:
                break
            except ValueError as error:
                logger.warning("[%s] 결제 이벤트를 연결할 수 없습니다: %s", self.config.camera_id, error)
        started = time.perf_counter()
        events = self.session.observe(frame, at_seconds)
        self.stats.inference_seconds.append(time.perf_counter() - started)
        self.stats.frames_inferred += 1
        self._snapshot = self.session.snapshot()
        self._overlay_packet = (self._snapshot, cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (640,360)), at_seconds)
        for link in self.session.links[self._logged_links :]:
            logger.info("[%s] 결제 %s → %s (후보 %s)", self.config.camera_id, link.event_id, link.status, list(link.candidates))
        self._logged_links = len(self.session.links)
        for event in events:
            self._handle_event(event)

    def _with_person_details(self, event: BehaviorEvent) -> BehaviorEvent:
        state = self.session.people.get(event.track_id) if event.track_id is not None else None
        if state is None or event.kind == "product_damage":
            return event
        person = {
            "dwellSeconds": round(max(0.0, state.last_seen_seconds - state.first_seen_seconds), 1),
            "paymentStatus": "paid" if state.payment_event_id else "unknown",
            "paymentEventId": state.payment_event_id,
            "paymentLinkedAtSeconds": (
                round(state.payment_linked_at_seconds, 2) if state.payment_linked_at_seconds is not None else None
            ),
        }
        return replace(event, details={**person, **(event.details or {})})

    def _handle_event(self, event: BehaviorEvent) -> None:
        if event.kind == "camera_tampering" or event.kind == "theft_suspected":
            return  # never auto-reported from live video (see BehaviorDetectionConfig)
        event = self._with_person_details(event)
        with self._plan_lock:
            incident = self.tracker.offer(event)
            if incident is None:
                existing = self.tracker.latest_for(event)
                if existing is not None:
                    self.planner.extend(existing)
                return
            self.incidents.append(incident)
            self.planner.add(incident)
        logger.info("[%s] 사건 %s %s Human %s @ %.1fs", self.config.camera_id, incident.incident_id, event.kind, event.track_id, event.at_seconds)
        alert = build_analysis_alert_event(incident.incident_id, self.config.camera_id, event, self._iso(event.at_seconds))
        self._dispatch(("event", alert, incident, f"{event.kind} 알림 전송"))

    # delivery ---------------------------------------------------------------------------------
    def _preview_loop(self):
        while True:
            jpeg = self._preview.get()
            if jpeg is None:
                return
            try:
                self.client._request(f'/ingest/cameras/{self.config.camera_id}/live-frame', jpeg, 'image/jpeg')
            except Exception:
                pass

    def _upload_loop(self) -> None:
        while True:
            task = self._outbox.get()
            if task is _SENTINEL:
                return
            self._process(task)

    def _retry(self, action, what: str):
        return with_retries(action, self.config.upload_attempts, self.config.upload_backoff_seconds, self.sleep, what)

    def _process(self, task) -> None:
        kind, payload, incident, what = task
        try:
            if kind == "event":
                self._retry(lambda: self.client.send_event(payload), what)
                if incident is not None:
                    incident.alert_sent = True
                    self.stats.alerts_sent += 1
            else:
                self._deliver_clip(payload)
        except Exception as error:
            self.stats.delivery_failures += 1
            logger.error("[%s] %s 최종 실패: %s", self.config.camera_id, what, error)

    def _deliver_clip(self, job: ClipJob) -> None:
        destination = self.work_dir / "clips" / f"{job.incidents[0].incident_id}.mp4"
        try:
            clip = self.recorder.export(job.start, job.end, destination)
            if clip is None:
                logger.warning("[%s] 클립 구간에 녹화된 프레임이 없습니다 (%.1f~%.1fs)", self.config.camera_id, job.start, job.end)
                return
            media = self._retry(lambda: self.client.upload_clip(self.config.camera_id, clip.path), "클립 업로드")
            self.stats.clips_uploaded += 1
            for incident in job.incidents:
                if not incident.alert_sent:
                    logger.warning("[%s] 알림이 전달되지 않아 클립을 연결하지 않습니다: %s", self.config.camera_id, incident.incident_id)
                    continue
                ready = {
                    "eventId": f"{incident.incident_id}-clip",
                    "type": "clip.ready",
                    "occurredAt": datetime.now().astimezone().isoformat(),
                    "alertEventId": incident.incident_id,
                    "duration": format_clip_duration(clip.duration_seconds),
                    "mediaId": media["id"],
                }
                self._retry(lambda: self.client.send_event(ready), "clip.ready 전송")
        finally:
            destination.unlink(missing_ok=True)

    # shutdown ---------------------------------------------------------------------------------
    def _shutdown(self, workers: list[threading.Thread]) -> None:
        if self._threaded:
            try:
                self._preview.get_nowait()
            except queue.Empty:
                pass
            self._preview.put_nowait(None)
        if workers:
            self._infer_queue_put_sentinel()
            workers[0].join(timeout=30)
        with self._plan_lock:
            remaining = self.planner.flush(self.recorder.latest_ts)
        for job in remaining:
            self._dispatch(("clip", job, None, "클립(종료 시 정리)"))
        self._camera_status(False)
        if workers:
            self._outbox.put(_SENTINEL)
            workers[1].join(timeout=120)
        self.recorder.close()
        shutil.rmtree(self.work_dir, ignore_errors=True)
        logger.info("[%s] 종료: %s", self.config.camera_id, json.dumps(self.stats.summary(), ensure_ascii=False))

    def _infer_queue_put_sentinel(self) -> None:
        while True:
            try:
                self._infer_queue.put_nowait(_SENTINEL)
                return
            except queue.Full:
                try:
                    self._infer_queue.get_nowait()
                except queue.Empty:
                    pass


# --- CLI --------------------------------------------------------------------------------------------


def make_signal_handler(stop: threading.Event):
    def handle(signum, _frame) -> None:
        logger.info("종료 신호 %s 수신, 남은 클립을 정리합니다.", signum)
        stop.set()

    return handle


def _positive(value: str) -> float:
    number = float(value)
    if not number > 0:
        raise argparse.ArgumentTypeError("0보다 커야 합니다.")
    return number


def _non_negative(value: str) -> float:
    number = float(value)
    if number < 0:
        raise argparse.ArgumentTypeError("0 이상이어야 합니다.")
    return number


def _listen_address(value: str) -> tuple[str, int]:
    host, _, port = value.rpartition(":")
    if not host or not port.isdigit():
        raise argparse.ArgumentTypeError("HOST:PORT 형식이어야 합니다.")
    return host, int(port)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Keeper 실시간 CCTV 감지 → 사건 클립 → 점주 알림")
    parser.add_argument("--source", required=True, help="rtsp://… URL, USB 카메라 번호(0) 또는 영상 파일 경로")
    parser.add_argument("--camera-id", required=True)
    parser.add_argument("--camera-name", default="Camera")
    parser.add_argument("--camera-location", default="Store")
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--device-key", default=None, help="생략 시 KEEPER_DEVICE_KEY 환경 변수 사용(권장)")
    parser.add_argument("--device-id", default=None)
    parser.add_argument("--roi", type=Path, help="ROI JSON. 생략하면 화면 전체")
    parser.add_argument("--behavior-config", type=Path)
    parser.add_argument("--appliances", type=Path, help="냉장고 문 보정 JSON. 고정 CCTV에서만 사용")
    parser.add_argument("--model", type=Path, help="YOLOX ONNX. 생략하면 HOG")
    parser.add_argument("--pose-model", type=Path, help="RTMPose ONNX")
    parser.add_argument("--kiosk-zone")
    parser.add_argument("--payment-listen", type=_listen_address, help="키오스크 결제 수신 주소 (예: 127.0.0.1:8765)")
    parser.add_argument("--inference-fps", type=_positive, default=3.0)
    parser.add_argument("--pre-seconds", type=_non_negative, default=10.0)
    parser.add_argument("--post-seconds", type=_non_negative, default=15.0)
    parser.add_argument("--cooldown-seconds", type=_non_negative, default=30.0)
    parser.add_argument("--segment-seconds", type=_positive, default=2.0)
    parser.add_argument("--queue-size", type=int, default=2)
    parser.add_argument("--max-missing", type=int, default=24)
    parser.add_argument("--realtime", action="store_true", help="영상 파일을 원본 속도로 재생하며 분석")
    parser.add_argument("--work-dir", type=Path, help="임시 세그먼트 위치(기본: 시스템 임시 폴더)")
    parser.add_argument("--log-level", default="INFO")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    device_key = args.device_key or os.environ.get("KEEPER_DEVICE_KEY")
    if not device_key:
        parser.error("--device-key 또는 KEEPER_DEVICE_KEY가 필요합니다.")
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    ffmpeg_executable()  # fail fast: clips cannot be produced without it

    config = LiveConfig(
        camera_id=args.camera_id,
        camera_name=args.camera_name,
        camera_location=args.camera_location,
        inference_fps=args.inference_fps,
        pre_seconds=args.pre_seconds,
        post_seconds=args.post_seconds,
        segment_seconds=args.segment_seconds,
        cooldown_seconds=args.cooldown_seconds,
        max_clip_seconds=max(60.0, args.pre_seconds + args.post_seconds),
        queue_size=args.queue_size,
    )
    zones = load_zones(args.roi) if args.roi else [VideoZone("Store", ((0, 0), (99999, 0), (99999, 99999), (0, 99999)))]
    behavior = load_behavior_config(args.behavior_config) if args.behavior_config else BehaviorDetectionConfig()
    session = AnalysisSession(
        zones,
        YoloXPersonDetector(args.model) if args.model else None,
        kiosk_zone=args.kiosk_zone,
        behavior_config=behavior,
        pose_estimator=RtmPoseEstimator(args.pose_model, min_keypoint_score=behavior.min_keypoint_score)
        if args.pose_model
        else None,
        appliances=load_appliance_setup(args.appliances) if args.appliances else None,
        max_missing=args.max_missing,
        live=True,
    )
    client = KeeperClient(args.server, device_key, args.device_id or f"live-{args.camera_id}")
    worker = LiveCameraWorker(config, VideoSource(args.source, realtime=args.realtime), session, client, args.work_dir)

    stop = threading.Event()
    handler = make_signal_handler(stop)
    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)
    inbox = None
    if args.payment_listen:
        if not args.kiosk_zone:
            parser.error("--payment-listen에는 --kiosk-zone이 필요합니다.")
        host, port = args.payment_listen
        if host not in ("127.0.0.1", "localhost", "::1"):
            logger.warning("결제 수신이 %s에 열립니다. 매장 내부망에서만 접근 가능하게 하세요.", host)
        inbox = PaymentInbox(host, port, os.environ.get("KEEPER_PAYMENT_KEY") or device_key, worker.accept_kiosk_payment)
        inbox.start()
        logger.info("키오스크 결제 수신 대기: http://%s:%d/payments", host, inbox.port)
    try:
        stats = worker.run(stop, threaded=True)
    finally:
        if inbox is not None:
            inbox.stop()
    print(json.dumps(stats.summary(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
