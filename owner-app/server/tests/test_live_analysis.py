"""Live CCTV analysis: incident detection, ring buffer clips and owner alerts.

No real model or network camera is used: a colour-blob detector stands in for YOLOX and
generated MP4 files / fake captures stand in for RTSP. The H.264 clip export runs the real
ffmpeg binary, exactly as in production.
"""

from __future__ import annotations

import json
import logging
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest

from keeper import live_analysis as live
from keeper.appliances import ApplianceMonitor, CameraMotionGuard, load_appliance_setup
from keeper.overlay import PAID_COLOR, UNPAID_COLOR
from keeper.video_analysis import (
    AnalysisSession,
    BehaviorDetectionConfig,
    BehaviorEvent,
    VideoZone,
)

from .video_fixtures import RED, BLUE, ColorBlobDetector, draw_box, write_video

SIZE = (200, 150)
FPS = 10
STORE = VideoZone("매장", ((0, 0), (199, 0), (199, 149), (0, 149)))
KIOSK = VideoZone("키오스크", ((120, 20), (199, 20), (199, 149), (120, 149)))
EXIT = VideoZone("출입구", ((170, 0), (199, 0), (199, 149), (170, 149)))
SECRET = "device-key-should-never-be-logged"


# --- helpers -----------------------------------------------------------------------------


def stamp(frame: np.ndarray, index: int) -> None:
    """Burn the frame number into 10 big black/white blocks so clips can be checked."""
    for bit in range(10):
        value = 255 if (index >> bit) & 1 else 0
        frame[0:12, bit * 14 : bit * 14 + 12] = value


def read_stamp(frame: np.ndarray) -> int:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return sum((1 << bit) for bit in range(10) if gray[2:10, bit * 14 + 2 : bit * 14 + 10].mean() > 128)


def stamped_video(path: Path, seconds: float, person) -> Path:
    def draw(frame, index):
        stamp(frame, index)
        draw_box(frame, person(index / FPS), RED)

    return write_video(path, int(seconds * FPS), draw, size=SIZE, fps=FPS)


def lying_between(*spans):
    def person(at):
        for start, end in spans:
            if start <= at < end:
                return (60, 80, 80, 30)  # wide box: lying (no pose model → box fallback)
        return (90, 50, 30, 80)  # standing

    return person


class RecordingClient:
    def __init__(self, upload_failures: int = 0, event_failures: int = 0):
        self.events: list[dict] = []
        self.uploads: list[tuple[str, bytes]] = []
        self.upload_failures = upload_failures
        self.event_failures = event_failures
        self.upload_calls = 0

    def send_event(self, event):
        if self.event_failures:
            self.event_failures -= 1
            raise RuntimeError("Keeper API 요청 실패: 503")
        self.events.append(event)
        return {"status": "accepted"}

    def upload_clip(self, camera_id, path):
        self.upload_calls += 1
        if self.upload_failures:
            self.upload_failures -= 1
            raise RuntimeError("Keeper API 요청 실패: 502")
        self.uploads.append((camera_id, Path(path).read_bytes()))
        return {"id": f"media-{len(self.uploads)}"}

    def of_type(self, kind):
        return [event for event in self.events if event["type"] == kind]


def config(**overrides) -> live.LiveConfig:
    values = dict(
        camera_id="cam-01",
        camera_name="카메라 01",
        camera_location="매장",
        inference_fps=2.0,
        pre_seconds=10.0,
        post_seconds=15.0,
        cooldown_seconds=30.0,
        upload_backoff_seconds=0.0,
    )
    values.update(overrides)
    return live.LiveConfig(**values)


def session(zones=(STORE,), detector=None, **kwargs) -> AnalysisSession:
    kwargs.setdefault("behavior_config", BehaviorDetectionConfig(lying_seconds=4))
    return AnalysisSession(list(zones), detector or ColorBlobDetector([RED]), live=True, **kwargs)


def run_file(source: Path, cfg, analysis, client, tmp_path, **kwargs) -> live.LiveCameraWorker:
    worker = live.LiveCameraWorker(
        cfg,
        live.VideoSource(str(source)),
        analysis,
        client,
        work_dir=tmp_path / "live-work",
        sleep=lambda _: None,
        **kwargs,
    )
    worker.run(threaded=False)
    return worker


def read_all_frames(path: Path) -> list[np.ndarray]:
    capture = cv2.VideoCapture(str(path))
    frames = []
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        frames.append(frame)
    capture.release()
    return frames


def clip_path_for(tmp_path: Path, client: RecordingClient, index: int = 0) -> Path:
    path = tmp_path / f"uploaded-{index}.mp4"
    path.write_bytes(client.uploads[index][1])
    return path


# --- clip window, H.264 and alert ordering -----------------------------------------------


def test_clip_contains_pre_and_post_event_footage_as_browser_playable_h264(tmp_path: Path):
    source = stamped_video(tmp_path / "lying.mp4", 45, lying_between((12, 22)))
    client = RecordingClient()

    worker = run_file(source, config(), session(), client, tmp_path)

    alerts = client.of_type("alert.behavior")
    assert [alert["category"] for alert in alerts] == ["person_lying"]
    detected_at = worker.incidents[0].first_at
    assert 16.0 <= detected_at <= 17.0
    [clip_event] = client.of_type("clip.ready")
    assert clip_event["alertEventId"] == alerts[0]["eventId"]
    assert client.events.index(alerts[0]) < client.events.index(clip_event)

    clip = clip_path_for(tmp_path, client)
    info = live.describe_clip(clip)
    assert (info.codec, info.pixel_format) == ("h264", "yuv420p")
    assert live.verify_clip_decodes(clip) == info.frames > 0
    frames = read_all_frames(clip)
    first, last = read_stamp(frames[0]), read_stamp(frames[-1])
    # 10 s before the first detection … 15 s after the last repeated detection.
    assert abs(first - round((detected_at - 10) * FPS)) <= 1
    assert abs(last - round((worker.incidents[0].last_at + 15) * FPS)) <= 2
    assert clip_event["duration"] == live.format_clip_duration(len(frames) / FPS)


def test_repeated_detections_within_cooldown_are_one_incident():
    tracker = live.IncidentTracker(cooldown_seconds=30)
    lying = lambda at, track=1: BehaviorEvent("person_lying", at, 0.5, track, "누움")

    first = tracker.offer(lying(16.0))
    assert first is not None
    assert [tracker.offer(lying(at)) for at in (16.5, 20.0, 45.0)] == [None, None, None]
    assert first.last_at == 45.0 and first.repeats == 3
    # Another person, or another category, is a separate incident.
    assert tracker.offer(lying(17.0, track=2)) is not None
    assert tracker.offer(BehaviorEvent("product_damage", 17.0, 0.6, 1, "파손")) is not None


def test_new_incident_after_cooldown_gets_its_own_alert(tmp_path: Path):
    tracker = live.IncidentTracker(cooldown_seconds=10)
    first = tracker.offer(BehaviorEvent("person_lying", 5.0, 0.5, 1, "누움"))
    assert tracker.offer(BehaviorEvent("person_lying", 15.1, 0.5, 1, "누움")) is not None
    assert first is not None

    source = stamped_video(tmp_path / "twice.mp4", 70, lying_between((5, 12), (40, 48)))
    client = RecordingClient()
    worker = run_file(source, config(cooldown_seconds=10), session(), client, tmp_path)

    alerts = client.of_type("alert.behavior")
    assert [alert["category"] for alert in alerts] == ["person_lying", "person_lying"]
    assert len({alert["eventId"] for alert in alerts}) == 2
    assert [event["alertEventId"] for event in client.of_type("clip.ready")] == [a["eventId"] for a in alerts]
    assert worker.incidents[1].first_at - worker.incidents[0].last_at > 10


def test_overlapping_incident_windows_share_one_clip():
    planner = live.ClipPlanner(pre_seconds=10, post_seconds=15, max_clip_seconds=60)
    a = live.Incident("a", ("person_lying", 1), BehaviorEvent("person_lying", 20, 0.5, 1, ""), 20, 20)
    b = live.Incident("b", ("product_damage", 2), BehaviorEvent("product_damage", 25, 0.5, 2, ""), 25, 25)
    c = live.Incident("c", ("person_lying", 3), BehaviorEvent("person_lying", 80, 0.5, 3, ""), 80, 80)
    for incident in (a, b, c):
        planner.add(incident)

    assert planner.ready(39.9) == []
    [job] = planner.ready(40.0)
    assert (job.start, job.end, [item.incident_id for item in job.incidents]) == (10, 40, ["a", "b"])
    assert planner.ready(94.9) == []  # c waits for its own post window (70 … 95)
    [last] = planner.flush(90.0)  # stream stopped at 90 s: export what exists
    assert (last.start, last.end) == (70, 90)


# --- connection handling -------------------------------------------------------------------


class FakeCapture:
    def __init__(self, frames: int, opened: bool = True):
        self.remaining = frames
        self.opened = opened

    def isOpened(self):
        return self.opened

    def read(self):
        if self.remaining <= 0:
            return False, None
        self.remaining -= 1
        frame = np.zeros((150, 200, 3), dtype=np.uint8)
        return True, frame

    def get(self, prop):
        return {cv2.CAP_PROP_FPS: 10.0, cv2.CAP_PROP_FRAME_WIDTH: 200, cv2.CAP_PROP_FRAME_HEIGHT: 150}.get(prop, 0)

    def set(self, prop, value):
        return True

    def release(self):
        self.opened = False


def test_disconnect_reconnect_with_backoff_and_camera_status(tmp_path: Path, caplog):
    captures = iter([FakeCapture(20), FakeCapture(0, opened=False), FakeCapture(0, opened=False), FakeCapture(20)])
    sleeps: list[float] = []
    ticks = iter(np.arange(0, 1000, 0.1))
    source = live.VideoSource(
        f"rtsp://admin:{SECRET}@10.0.0.5/stream1",
        capture_factory=lambda spec: next(captures, FakeCapture(0, opened=False)),
        clock=lambda: float(next(ticks)),
    )
    client = RecordingClient()
    worker = live.LiveCameraWorker(
        config(max_reconnect_attempts=3),
        source,
        session(),
        client,
        work_dir=tmp_path / "w",
        sleep=sleeps.append,
    )

    with caplog.at_level(logging.INFO, logger="keeper.live"):
        worker.run(threaded=False)

    statuses = [event["status"] for event in client.of_type("camera.status")]
    assert statuses == ["connected", "disconnected", "connected", "disconnected"]
    # Exponential back-off between failed reconnects, reset after a successful one.
    assert sleeps == [1.0, 2.0, 1.0, 2.0, 4.0]
    assert worker.stats.frames_captured == 40
    assert SECRET not in caplog.text
    assert "rtsp://admin:***@10.0.0.5/stream1" in caplog.text


def test_redact_source_hides_credentials():
    assert live.redact_source("rtsp://user:pa:ss@cam:554/s?token=abc") == "rtsp://user:***@cam:554/s?token=***"
    assert live.redact_source("0") == "0"
    assert live.redact_source("C:/videos/store.mp4") == "C:/videos/store.mp4"


# --- payments ------------------------------------------------------------------------------


def kiosk_person(at):
    return (140, 50, 30, 80) if at < 30 else None


def test_payment_links_single_kiosk_candidate_and_turns_them_green(tmp_path: Path):
    source = stamped_video(tmp_path / "pay.mp4", 40, kiosk_person)
    client = RecordingClient()
    analysis = session(zones=(KIOSK, STORE), kiosk_zone="키오스크")
    worker = live.LiveCameraWorker(
        config(), live.VideoSource(str(source)), analysis, client, work_dir=tmp_path / "w", sleep=lambda _: None
    )
    worker.submit_payment("kiosk-pay-1", at_seconds=8.0)

    worker.run(threaded=False)

    [link] = analysis.links
    assert (link.status, link.track_id) == ("linked", 1)
    [paid] = [a for a in client.of_type("alert.behavior") if a["category"] == "payment_confirmed"]
    assert paid["personId"] == "Human 1"
    assert paid["paymentStatus"] == "paid" and paid["paymentEventId"] == "kiosk-pay-1"
    frames = read_all_frames(clip_path_for(tmp_path, client))
    by_index = {read_stamp(frame): frame for frame in frames}
    before, after = by_index[75], by_index[95]  # 7.5 s (before payment) and 9.5 s (after)
    assert np.abs(before[90, 140].astype(int) - UNPAID_COLOR).max() < 60
    assert np.abs(after[90, 140].astype(int) - PAID_COLOR).max() < 60


def test_payment_with_several_kiosk_candidates_is_not_linked(tmp_path: Path):
    def draw(frame, index):
        draw_box(frame, (130, 40, 25, 80), RED)
        draw_box(frame, (165, 45, 25, 80), BLUE)

    source = write_video(tmp_path / "two.mp4", 150, draw, size=SIZE, fps=FPS)
    client = RecordingClient()
    analysis = session(zones=(KIOSK, STORE), detector=ColorBlobDetector([RED, BLUE]), kiosk_zone="키오스크")
    worker = live.LiveCameraWorker(
        config(), live.VideoSource(str(source)), analysis, client, work_dir=tmp_path / "w", sleep=lambda _: None
    )
    worker.submit_payment("kiosk-pay-2", at_seconds=5.0)

    worker.run(threaded=False)

    assert [(link.status, link.candidates) for link in analysis.links] == [("multiple_candidates", (1, 2))]
    assert all(alert["category"] != "payment_confirmed" for alert in client.of_type("alert.behavior"))
    assert all(state.payment_event_id is None for state in analysis.people.values())


def test_payment_inbox_accepts_authenticated_kiosk_events_only():
    received = []
    inbox = live.PaymentInbox("127.0.0.1", 0, SECRET, received.append)
    inbox.start()
    try:
        url = f"http://127.0.0.1:{inbox.port}/payments"

        def post(body, key):
            request = urllib.request.Request(
                url, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Device-Key": key}, method="POST"
            )
            try:
                with urllib.request.urlopen(request, timeout=5) as response:
                    return response.status
            except urllib.error.HTTPError as error:
                return error.code

        occurred = "2026-11-05T12:00:03+09:00"
        assert post({"eventId": "pay-1", "occurredAt": occurred}, "wrong") == 401
        assert post({"eventId": "pay-1"}, SECRET) == 400
        assert post({"eventId": "pay-1", "occurredAt": "2026-11-05T12:00:03"}, SECRET) == 400
        assert post({"eventId": "pay-1", "occurredAt": occurred}, SECRET) == 202
        assert post({"eventId": "pay-1", "occurredAt": occurred}, SECRET) == 202  # retried by kiosk
    finally:
        inbox.stop()
    assert [(item.event_id, item.occurred_at.isoformat()) for item in received] == [("pay-1", occurred)]


# --- exits ---------------------------------------------------------------------------------


def test_detector_loss_inside_store_is_not_an_exit(tmp_path: Path):
    source = stamped_video(tmp_path / "lost.mp4", 30, lambda at: (60, 50, 30, 80) if at < 8 else None)
    client = RecordingClient()
    analysis = session(zones=(EXIT, STORE), max_missing=4, behavior_config=BehaviorDetectionConfig(exit_zone="출입구"))

    run_file(source, config(), analysis, client, tmp_path)

    assert all(alert["category"] != "entrance_exit" for alert in client.of_type("alert.behavior"))


def test_exit_through_exit_roi_is_reported_while_the_stream_runs(tmp_path: Path):
    walk = lambda at: (40 + int(at * 15), 50, 25, 80) if at < 9 else None  # reaches the exit ROI, then leaves
    source = stamped_video(tmp_path / "exit.mp4", 30, walk)
    client = RecordingClient()
    analysis = session(zones=(EXIT, STORE), max_missing=4, behavior_config=BehaviorDetectionConfig(exit_zone="출입구"))

    worker = run_file(source, config(), analysis, client, tmp_path)

    [exit_alert] = [a for a in client.of_type("alert.behavior") if a["category"] == "entrance_exit"]
    assert exit_alert["exitStatus"] == "payment_check_required"
    assert exit_alert["personId"] == "Human 1"
    assert worker.incidents[0].first_at < 12  # reported soon after leaving, not at end of stream


# --- shutdown, retries, isolation -----------------------------------------------------------


def test_graceful_stop_flushes_pending_clip_and_removes_temporary_files(tmp_path: Path):
    source = stamped_video(tmp_path / "stop.mp4", 60, lying_between((5, 30)))
    client = RecordingClient()
    work_dir = tmp_path / "live-work"
    stop = threading.Event()
    worker = live.LiveCameraWorker(
        config(), live.VideoSource(str(source)), session(), client, work_dir=work_dir, sleep=lambda _: None
    )
    worker.on_frame = lambda ts: stop.set() if ts >= 14.0 else None  # SIGTERM arrives at 14 s

    worker.run(stop_event=stop, threaded=False)

    assert [a["category"] for a in client.of_type("alert.behavior")] == ["person_lying"]
    [clip] = client.of_type("clip.ready")  # flushed even though the post window was cut short
    assert client.uploads and live.verify_clip_decodes(clip_path_for(tmp_path, client)) > 0
    assert client.of_type("camera.status")[-1]["status"] == "disconnected"
    assert not work_dir.exists()


def test_signal_handler_requests_stop():
    stop = threading.Event()
    handler = live.make_signal_handler(stop)
    handler(2, None)
    assert stop.is_set()


def test_upload_is_retried_then_given_up_without_crashing(tmp_path: Path, caplog):
    sleeps = []
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("502")
        return "ok"

    assert live.with_retries(flaky, attempts=3, backoff_seconds=0.5, sleep=sleeps.append, what="클립 업로드") == "ok"
    assert sleeps == [0.5, 1.0]

    source = stamped_video(tmp_path / "lying.mp4", 30, lying_between((3, 12)))
    retried = RecordingClient(upload_failures=2)
    run_file(source, config(upload_attempts=3), session(), retried, tmp_path)
    assert retried.upload_calls == 3 and len(retried.of_type("clip.ready")) == 1

    failing = RecordingClient(upload_failures=99)
    with caplog.at_level(logging.WARNING, logger="keeper.live"):
        run_file(source, config(upload_attempts=3), session(), failing, tmp_path / "second")
    assert failing.upload_calls == 3
    assert failing.of_type("clip.ready") == []
    assert len(failing.of_type("alert.behavior")) == 1  # the alert itself was still delivered
    assert "클립 업로드" in caplog.text and SECRET not in caplog.text


class SlowDetector(ColorBlobDetector):
    def detect(self, frame):
        time.sleep(0.25)
        return super().detect(frame)


def test_slow_inference_never_blocks_capture(tmp_path: Path):
    source = stamped_video(tmp_path / "rt.mp4", 3, lambda at: (60, 50, 30, 80))
    client = RecordingClient()
    worker = live.LiveCameraWorker(
        config(inference_fps=10.0, queue_size=1),
        live.VideoSource(str(source), realtime=True),
        session(detector=SlowDetector([RED])),
        client,
        work_dir=tmp_path / "w",
    )
    started = time.monotonic()

    worker.run(threaded=True)

    elapsed = time.monotonic() - started
    assert worker.stats.frames_captured == 30  # every frame reached the ring buffer
    assert worker.stats.frames_dropped > 0  # stale inference frames were dropped by policy
    assert worker.stats.frames_inferred < 30
    assert elapsed < 6  # capture kept real time instead of waiting 30 × 0.25 s


# --- fixed-camera guard for fridge doors ----------------------------------------------------


def test_camera_movement_makes_door_states_unknown(tmp_path: Path):
    from .test_appliances import closed_frame, write_setup

    monitor = ApplianceMonitor(load_appliance_setup(write_setup(tmp_path, smoothing_window=1)))
    guard = CameraMotionGuard()
    frame = closed_frame()
    for at in range(3):
        assert not guard.moved(frame)
        monitor.observe(frame, [], float(at))
    shifted = np.roll(frame, (25, 30), axis=(0, 1))

    assert guard.moved(shifted)
    observations, alerts = monitor.observe(shifted, [], 3.0, camera_moved=True)
    assert {item.state for item in observations} == {"unknown"} and alerts == []
    assert not guard.moved(frame)


# --- end to end through the real HTTP API ---------------------------------------------------


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_live_alert_and_clip_reach_owner_dashboard_over_http(tmp_path: Path):
    import uvicorn

    from keeper import repository
    from keeper.db import connect
    from keeper.main import create_app
    from keeper.video_analysis import KeeperClient

    db_path = tmp_path / "keeper.db"
    app = create_app(db_path, media_root=tmp_path / "media")
    conn = connect(db_path)
    try:
        _, device_key = repository.create_store(conn, "live", "live@keeper.test", "live-password-1")
    finally:
        conn.close()
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        base = f"http://127.0.0.1:{port}"
        source = stamped_video(tmp_path / "lying.mp4", 30, lying_between((3, 12)))
        run_file(source, config(), session(), KeeperClient(base, device_key, "live-cam-01"), tmp_path)

        def call(path, body=None, token=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            data = json.dumps(body).encode() if body is not None else None
            request = urllib.request.Request(base + path, data, headers, method="POST" if body is not None else "GET")
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.read()

        token = json.loads(call("/api/auth/login", {"email": "live@keeper.test", "password": "live-password-1"}))["token"]
        since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        dashboard = json.loads(call(f"/api/dashboard?since={urllib.parse.quote(since)}", token=token))
        [alert] = [item for item in dashboard["alerts"] if item["kind"] == "behavior"]
        assert (alert["title"], alert["personId"], alert["category"]) == ("Possible Fall or Lying Down", "Human 1", "person_lying")
        assert alert["detectionBasis"] == "box_fallback" and 0 < alert["confidence"] <= 0.5
        [clip] = [item for item in dashboard["clips"] if item["alertId"] == alert["id"]]
        media = call(f"/api/media/{clip['mediaId']}", token=token)
        downloaded = tmp_path / "downloaded.mp4"
        downloaded.write_bytes(media)
        assert live.describe_clip(downloaded).codec == "h264"
        assert live.verify_clip_decodes(downloaded) > 0
        assert [camera["status"] for camera in dashboard["cameras"] if camera["id"] == "cam-01"] == ["disconnected"]
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_cli_redacts_and_validates_arguments(capsys):
    with pytest.raises(SystemExit):
        live.main(["--source", "rtsp://u:p@cam/s", "--camera-id", "cam-01", "--inference-fps", "0"])
    assert "p@cam" not in capsys.readouterr().err
