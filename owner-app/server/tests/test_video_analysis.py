from pathlib import Path

import cv2
import numpy as np
import pytest
import keeper.video_analysis as video_analysis

from keeper.video_analysis import (
    CentroidTracker,
    PaymentNotification,
    RoiTransitionDetector,
    VideoZone,
    YoloXPersonDetector,
    analyze_video,
    build_movement_event,
    extract_clip,
    probe_video,
)


def zones() -> list[VideoZone]:
    return [
        VideoZone("진열대", ((0, 0), (79, 0), (79, 119), (0, 119))),
        VideoZone("출입구", ((80, 0), (159, 0), (159, 119), (80, 119))),
    ]


def write_moving_video(path: Path, seconds: int = 4, fps: int = 10) -> None:
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (160, 120)
    )
    assert writer.isOpened()
    for frame_index in range(seconds * fps):
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        x = min(130, 10 + frame_index * 4)
        cv2.rectangle(frame, (x, 35), (x + 20, 95), (255, 255, 255), -1)
        writer.write(frame)
    writer.release()


def write_lying_video(path: Path, seconds: int = 5, fps: int = 10) -> None:
    writer = cv2.VideoWriter(
        str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (160, 120)
    )
    assert writer.isOpened()
    for _ in range(seconds * fps):
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        cv2.rectangle(frame, (30, 50), (130, 80), (255, 255, 255), -1)
        writer.write(frame)
    writer.release()


class BrightRectangleDetector:
    def detect(self, frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        points = cv2.findNonZero((gray > 200).astype(np.uint8))
        if points is None:
            return []
        x, y, width, height = cv2.boundingRect(points)
        return [(x, y, width, height, 0.91)]


class FixedDetector:
    def detect(self, frame):
        return [
            (20, 30, 20, 50, 0.9),
            (120, 30, 20, 50, 0.9),
        ]


def test_centroid_tracker_keeps_identity_for_nearby_detection():
    tracker = CentroidTracker(max_distance=40, max_missing=2)

    first = tracker.update([(10, 10, 20, 40, 0.8)])
    second = tracker.update([(18, 12, 20, 40, 0.9)])
    far = tracker.update([(130, 10, 20, 40, 0.7)])

    assert list(first) == [1]
    assert list(second) == [1]
    assert list(far) == [2]


def test_hog_candidates_for_same_person_are_suppressed_before_tracking():
    detections = [
        (797, 117, 139, 278, 0.56),
        (679, 107, 144, 286, 0.21),
        (1200, 100, 100, 200, 0.7),
    ]

    kept = video_analysis.coalesce_person_detections(detections, overlap_threshold=0.15)

    assert kept == [detections[2], (679, 107, 257, 288, 0.56)]


def test_centroid_tracker_keeps_identity_through_brief_detector_dropout():
    tracker = CentroidTracker()

    assert list(tracker.update([(10, 10, 20, 40, 0.8)])) == [1]
    for _ in range(6):
        assert tracker.update([]) == {}

    assert list(tracker.update([(18, 12, 20, 40, 0.9)])) == [1]


def test_centroid_tracker_scales_match_distance_for_large_person_boxes():
    tracker = CentroidTracker(max_distance=90, max_missing=2)

    first = tracker.update([(500, 100, 300, 700, 0.8)])
    moved = tracker.update([(900, 150, 500, 750, 0.9)])

    assert list(first) == [1]
    assert list(moved) == [1]


def test_centroid_tracker_requires_confirmation_when_configured():
    tracker = CentroidTracker(min_confirmed=2)

    assert tracker.update([(10, 10, 20, 40, 0.8)]) == {}
    assert list(tracker.update([(12, 11, 20, 40, 0.9)])) == [1]
    assert tracker.update([(130, 10, 20, 40, 0.7)]) == {}


def test_centroid_tracker_does_not_over_extrapolate_after_dropout():
    tracker = CentroidTracker(max_distance=90, max_missing=12)

    assert list(tracker.update([(500, 100, 300, 700, 0.8)])) == [1]
    assert list(tracker.update([(800, 100, 300, 700, 0.8)])) == [1]
    for _ in range(6):
        assert tracker.update([]) == {}

    assert list(tracker.update([(100, 100, 500, 750, 0.8)])) == [1]


def test_yolox_detector_returns_only_confident_person_boxes(monkeypatch, tmp_path: Path):
    model = tmp_path / "yolox.onnx"
    model.write_bytes(b"test model")
    output = np.zeros((1, 8400, 85), dtype=np.float32)
    # Grid cell (15, 16), stride 8 -> x=100, y=80, width=50, height=100.
    person_index = 16 * 80 + 15
    output[0, person_index, :4] = [0.625, 0.25, np.log(6.25), np.log(12.5)]
    output[0, person_index, 4] = 0.9
    output[0, person_index, 5] = 0.9
    # A confident non-person must not leak into person tracking.
    output[0, person_index + 1, :4] = [0.0, 0.0, np.log(6.25), np.log(12.5)]
    output[0, person_index + 1, 4] = 0.95
    output[0, person_index + 1, 6] = 0.95

    class FakeNetwork:
        def setPreferableBackend(self, backend):
            pass

        def setPreferableTarget(self, target):
            pass

        def setInput(self, blob):
            assert blob.shape == (1, 3, 640, 640)

        def getUnconnectedOutLayersNames(self):
            return ["output"]

        def forward(self, names):
            return [output.copy()]

    monkeypatch.setattr(cv2.dnn, "readNet", lambda path: FakeNetwork())
    detector = YoloXPersonDetector(model, confidence_threshold=0.5)

    assert detector.detect(np.zeros((640, 640, 3), dtype=np.uint8)) == [
        (100, 80, 50, 100, pytest.approx(0.81))
    ]


def test_roi_transition_requires_stable_observations_in_each_zone():
    detector = RoiTransitionDetector(zones(), stable_frames=2)

    assert detector.observe(1, (30, 60), 0.0, 0.8) is None
    assert detector.observe(1, (32, 60), 0.1, 0.9) is None
    assert detector.observe(1, (100, 60), 1.0, 0.7) is None
    transition = detector.observe(1, (105, 60), 1.1, 0.8)

    assert transition is not None
    assert transition.track_id == 1
    assert transition.from_zone == "진열대"
    assert transition.to_zone == "출입구"
    assert transition.at_seconds == pytest.approx(1.1)
    assert transition.confidence == pytest.approx(0.8)


def test_analyze_generated_video_finds_roi_movement(tmp_path: Path):
    source = tmp_path / "moving.mp4"
    write_moving_video(source)

    report = analyze_video(
        source,
        zones(),
        detector=BrightRectangleDetector(),
        sample_every=2,
        stable_frames=2,
    )

    assert report.frames_processed == 20
    assert report.duration_seconds == pytest.approx(4.0, abs=0.2)
    assert len(report.transitions) == 1
    assert report.transitions[0].from_zone == "진열대"
    assert report.transitions[0].to_zone == "출입구"


def test_analysis_renders_stable_person_label_and_matches_kiosk_payment(tmp_path: Path):
    source = tmp_path / "moving.mp4"
    annotated = tmp_path / "annotated.mp4"
    write_moving_video(source)

    report = analyze_video(
        source,
        zones(),
        detector=BrightRectangleDetector(),
        sample_every=2,
        stable_frames=2,
        annotated_output=annotated,
        payment_notifications=[PaymentNotification("pay-1", 2.5)],
        kiosk_zone="출입구",
    )

    assert annotated.is_file()
    assert annotated.stat().st_size > 0
    assert len(report.people) == 1
    person = report.people[0]
    assert person.track_id == 1
    assert person.payment_status == "paid"
    assert person.payment_event_id == "pay-1"
    assert person.dwell_seconds == pytest.approx(3.8, abs=0.25)

    capture = cv2.VideoCapture(str(annotated))
    assert capture.isOpened()
    assert int(capture.get(cv2.CAP_PROP_FRAME_COUNT)) == 40
    capture.set(cv2.CAP_PROP_POS_FRAMES, 30)
    ok, frame = capture.read()
    capture.release()
    assert ok
    # The overlay adds colored pixels above the otherwise white rectangle.
    assert np.count_nonzero(frame[15:35]) > 0


def test_analysis_ignores_person_candidates_outside_configured_rois(tmp_path: Path):
    source = tmp_path / "moving.mp4"
    write_moving_video(source, seconds=1)
    roi = [VideoZone("키오스크 앞", ((0, 0), (79, 0), (79, 119), (0, 119)))]

    report = analyze_video(source, roi, detector=FixedDetector(), sample_every=2)

    assert [person.track_id for person in report.people] == [1]


def test_analysis_event_is_evidence_not_unpaid_claim():
    event = build_movement_event(
        event_id="analysis-1",
        camera_id="cam-01",
        from_zone="진열대",
        to_zone="출입구",
        confidence=0.73,
        occurred_at="2026-11-04T12:00:00+09:00",
    )

    assert event["type"] == "alert.movement"
    assert event["unpaid"] is False
    assert event["source"] == "analysis"
    assert event["confidence"] == 0.73
    assert "payment" not in event["reason"].lower()
    assert "Review the video" in event["reason"]


def test_analysis_event_reports_confirmed_payment_for_tracked_person():
    event = build_movement_event(
        event_id="analysis-paid",
        camera_id="cam-01",
        from_zone="진열대",
        to_zone="출입구",
        confidence=0.73,
        occurred_at="2026-11-04T12:00:00+09:00",
        person_id=1,
        dwell_seconds=13.6,
        payment_event_id="pay-1",
    )

    assert event["paymentStatus"] == "paid"
    assert event["personId"] == "Human 1"
    assert event["dwellSeconds"] == pytest.approx(13.6)
    assert event["paymentEventId"] == "pay-1"
    assert event["unpaid"] is False


def test_behavior_event_builds_review_required_server_payload():
    behavior = video_analysis.BehaviorEvent(
        "person_lying",
        12.0,
        0.86,
        2,
        "가로형 사람 박스가 지속됐습니다.",
    )

    event = video_analysis.build_behavior_alert_event(
        "behavior-1",
        "cam-01",
        behavior,
        "2026-11-04T12:00:00+09:00",
    )

    assert event == {
        "eventId": "behavior-1",
        "type": "alert.behavior",
        "occurredAt": "2026-11-04T12:00:00+09:00",
        "cameraId": "cam-01",
        "category": "person_lying",
        "confidence": 0.86,
        "reason": "가로형 사람 박스가 지속됐습니다.",
        "personId": "Human 2",
    }


def test_behavior_detector_does_not_flag_camera_tampering_by_default():
    detector = video_analysis.BehaviorDetector(
        video_analysis.BehaviorDetectionConfig(
            camera_motion_threshold=20,
            camera_motion_seconds=2,
        )
    )
    dark = np.zeros((120, 160, 3), dtype=np.uint8)
    light = np.full((120, 160, 3), 255, dtype=np.uint8)

    events = []
    for at_seconds, frame in enumerate((dark, light, dark, light)):
        events.extend(detector.observe(frame, {}, float(at_seconds), []))

    assert events == []


def test_behavior_detector_flags_only_sustained_lying_posture():
    detector = video_analysis.BehaviorDetector(
        video_analysis.BehaviorDetectionConfig(
            lying_aspect_ratio=1.2,
            lying_seconds=3,
        )
    )
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    horizontal = {1: (20, 40, 80, 30, 0.9)}

    events = []
    for at_seconds in range(5):
        events.extend(detector.observe(frame, horizontal, float(at_seconds), []))

    assert [event.kind for event in events] == ["person_lying"]
    assert events[0].track_id == 1
    assert events[0].at_seconds == pytest.approx(3.0)


def test_behavior_detector_flags_sustained_door_zone_interaction():
    door_zone = VideoZone("냉동고", ((80, 0), (159, 0), (159, 119), (80, 119)))
    detector = video_analysis.BehaviorDetector(
        video_analysis.BehaviorDetectionConfig(
            door_zone="냉동고",
            door_interaction_seconds=3,
        ),
        [door_zone],
    )
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    at_door = {1: (100, 20, 30, 70, 0.85)}

    events = []
    for at_seconds in range(5):
        events.extend(detector.observe(frame, at_door, float(at_seconds), []))

    assert [event.kind for event in events] == ["door_open_suspected"]
    assert events[0].track_id == 1
    assert events[0].at_seconds == pytest.approx(3.0)


def test_behavior_detector_emits_one_lying_alert_for_one_scene():
    detector = video_analysis.BehaviorDetector(
        video_analysis.BehaviorDetectionConfig(
            lying_aspect_ratio=1.2,
            lying_seconds=2,
        )
    )
    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    two_horizontal_people = {
        1: (5, 20, 60, 25, 0.9),
        2: (85, 60, 60, 25, 0.88),
    }

    events = []
    for at_seconds in range(4):
        events.extend(detector.observe(frame, two_horizontal_people, float(at_seconds), []))

    assert [event.kind for event in events] == ["person_lying"]


def test_shelf_exit_without_payment_is_a_payment_check_not_theft():
    config = video_analysis.BehaviorDetectionConfig(
        shelf_zone="진열대",
        exit_zone="출입구",
    )
    transition = video_analysis.Transition(1, "진열대", "출입구", 12.0, 0.82)
    person = video_analysis.PersonSummary(
        1, 0.0, 14.0, 14.0, "unknown", None, exited_at_seconds=14.0, exit_status="payment_check_required"
    )

    events = video_analysis.classify_transition_events([transition], [person], config)

    assert [event.kind for event in events] == ["entrance_exit"]
    assert events[0].details["paymentStatus"] == "unknown"
    assert all(event.track_id == 1 for event in events)


def test_paid_exit_reports_payment_and_exit():
    config = video_analysis.BehaviorDetectionConfig(
        shelf_zone="진열대",
        exit_zone="출입구",
    )
    transition = video_analysis.Transition(1, "진열대", "출입구", 12.0, 0.82)
    person = video_analysis.PersonSummary(
        1, 0.0, 14.0, 14.0, "paid", "pay-1", 6.0, 14.0, "paid_exit", (300, 90), "출입구"
    )

    events = video_analysis.classify_transition_events([transition], [person], config)

    assert [event.kind for event in events] == ["payment_confirmed", "entrance_exit"]
    assert events[0].at_seconds == 6.0
    assert events[1].details == {
        "personId": "Human 1",
        "enteredAtSeconds": 0.0,
        "exitedAtSeconds": 14.0,
        "dwellSeconds": 14.0,
        "lastPosition": [300, 90],
        "lastZone": "출입구",
        "paymentStatus": "paid",
        "paymentEventId": "pay-1",
        "paymentLinkedAtSeconds": 6.0,
        "exitStatus": "paid_exit",
    }


def test_analyze_video_includes_behavior_events_in_report(tmp_path: Path):
    source = tmp_path / "lying.mp4"
    write_lying_video(source)

    report = analyze_video(
        source,
        [VideoZone("매장", ((0, 0), (159, 0), (159, 119), (0, 119)))],
        detector=BrightRectangleDetector(),
        sample_every=10,
        behavior_config=video_analysis.BehaviorDetectionConfig(
            lying_aspect_ratio=1.2,
            lying_seconds=3,
        ),
    )

    assert [event.kind for event in report.behavior_events] == ["person_lying"]


def test_analyze_video_classifies_transition_and_payment_events(tmp_path: Path):
    source = tmp_path / "moving.mp4"
    write_moving_video(source)

    report = analyze_video(
        source,
        zones(),
        detector=BrightRectangleDetector(),
        sample_every=2,
        stable_frames=2,
        payment_notifications=[PaymentNotification("pay-1", 2.5)],
        kiosk_zone="출입구",
        behavior_config=video_analysis.BehaviorDetectionConfig(
            shelf_zone="진열대",
            exit_zone="출입구",
        ),
    )

    # The rectangle stays in the exit ROI until the video ends, so no exit is reported yet.
    assert {event.kind for event in report.behavior_events} == {"payment_confirmed"}
    assert report.people[0].exit_status == "present_at_end"
    payment = next(event for event in report.behavior_events if event.kind == "payment_confirmed")
    assert payment.at_seconds == pytest.approx(2.6, abs=0.25)


def test_run_pipeline_sends_behavior_alert_with_video_clip(tmp_path: Path):
    source = tmp_path / "lying.mp4"
    write_lying_video(source)

    class RecordingClient:
        def __init__(self):
            self.events = []
            self.uploads = []

        def send_event(self, event):
            self.events.append(event)
            return {"status": "accepted"}

        def upload_clip(self, camera_id, path):
            self.uploads.append((camera_id, path.read_bytes()))
            return {"id": "media-1"}

    client = RecordingClient()

    result = video_analysis.run_pipeline(
        source,
        [VideoZone("매장", ((0, 0), (159, 0), (159, 119), (0, 119)))],
        client,
        "cam-01",
        "카메라 01",
        "매장",
        10,
        detector=BrightRectangleDetector(),
        behavior_config=video_analysis.BehaviorDetectionConfig(
            lying_aspect_ratio=1.2,
            lying_seconds=3,
        ),
    )

    assert [event["type"] for event in client.events] == [
        "camera.status",
        "alert.behavior",
        "clip.ready",
    ]
    assert client.events[1]["category"] == "person_lying"
    assert client.events[2]["mediaId"] == "media-1"
    assert client.uploads[0][1]
    assert result["behavior_events"][0]["kind"] == "person_lying"


def test_load_behavior_config_rejects_unknown_options(tmp_path: Path):
    config = tmp_path / "behavior.json"
    config.write_text('{"lying_seconds": 3, "unknown": true}', encoding="utf-8")

    with pytest.raises(ValueError, match="unknown"):
        video_analysis.load_behavior_config(config)


def test_load_behavior_config_reads_demo_thresholds(tmp_path: Path):
    config = tmp_path / "behavior.json"
    config.write_text(
        '{"door_zone":"냉동고","door_interaction_seconds":8,"exit_zone":"출입구"}',
        encoding="utf-8",
    )

    loaded = video_analysis.load_behavior_config(config)

    assert loaded.door_zone == "냉동고"
    assert loaded.door_interaction_seconds == 8
    assert loaded.exit_zone == "출입구"


def test_ffmpeg_extracts_bounded_real_clip(tmp_path: Path):
    source = tmp_path / "source.mp4"
    clip = tmp_path / "clip.mp4"
    write_moving_video(source, seconds=4)

    extract_clip(source, clip, event_seconds=2.0, before_seconds=1.0, after_seconds=1.0)
    metadata = probe_video(clip)

    assert clip.is_file()
    assert clip.stat().st_size > 0
    assert metadata.duration_seconds == pytest.approx(2.0, abs=0.25)
    assert metadata.width == 160
    assert metadata.height == 120
