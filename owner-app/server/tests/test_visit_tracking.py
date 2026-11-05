"""Entry → shopping → kiosk → payment → exit with one Human ID per visitor."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from keeper import video_analysis
from keeper.overlay import PAID_COLOR, UNPAID_COLOR
from keeper.video_analysis import (
    BehaviorDetectionConfig,
    CentroidTracker,
    PaymentLinker,
    PaymentNotification,
    VideoZone,
    analyze_video,
    load_payment_notifications,
)

from .video_fixtures import BLUE, RED, ColorBlobDetector, draw_box, write_video

KIOSK = VideoZone("키오스크", ((140, 0), (200, 0), (200, 179), (140, 179)))
EXIT = VideoZone("출입구", ((260, 0), (319, 0), (319, 179), (260, 179)))
STORE = VideoZone("매장", ((0, 0), (319, 0), (319, 179), (0, 179)))


def zones() -> list[VideoZone]:
    return [KIOSK, EXIT, STORE]


def state(at: float = 0.0):
    return video_analysis._PersonState(at, at)


def test_payment_links_only_when_exactly_one_person_is_at_the_kiosk():
    linker = PaymentLinker(KIOSK)
    people = {1: state(), 2: state()}
    visible = {1: (150, 40, 30, 80, 0.9), 2: (20, 40, 30, 80, 0.9)}

    link = linker.link(PaymentNotification("pay-1", 5.0), visible, people, 5.2)

    assert (link.status, link.track_id, link.candidates) == ("linked", 1, (1,))
    assert people[1].payment_event_id == "pay-1"
    assert people[1].payment_linked_at_seconds == 5.2
    assert people[2].payment_event_id is None


def test_payment_is_not_linked_without_a_candidate():
    linker = PaymentLinker(KIOSK)
    people = {1: state()}

    link = linker.link(PaymentNotification("pay-1", 5.0), {1: (20, 40, 30, 80, 0.9)}, people, 5.0)

    assert (link.status, link.track_id) == ("no_candidate", None)
    assert people[1].payment_event_id is None


def test_payment_is_not_linked_with_several_candidates():
    linker = PaymentLinker(KIOSK)
    people = {1: state(), 2: state()}
    visible = {1: (145, 40, 30, 80, 0.9), 2: (160, 40, 30, 80, 0.9)}

    link = linker.link(PaymentNotification("pay-1", 5.0), visible, people, 5.0)

    assert (link.status, link.track_id, link.candidates) == ("multiple_candidates", None, (1, 2))
    assert all(person.payment_event_id is None for person in people.values())


def red_path(index: int) -> tuple[int, int, int, int] | None:
    """Walk to the kiosk, pay at t=3s, vanish behind a shelf for 0.5 s, then leave."""
    if index < 20:
        x = 10 + index * 7
    elif index < 35:
        x = 150
    elif index < 40:
        return None  # occluded / detector dropout right after paying
    elif index < 70:
        x = 156 + (index - 40) * 5
    else:
        return None  # left the camera view through the exit
    return (x, 50, 30, 80)


def test_paid_state_survives_dropout_and_lasts_until_exit(tmp_path: Path):
    source = write_video(tmp_path / "visit.mp4", 90, lambda frame, i: draw_box(frame, red_path(i), RED))
    annotated = tmp_path / "annotated.mp4"

    report = analyze_video(
        source,
        zones(),
        detector=ColorBlobDetector([RED]),
        sample_every=1,
        annotated_output=annotated,
        payment_notifications=[PaymentNotification("kiosk-pay-1", 3.0)],
        kiosk_zone="키오스크",
        behavior_config=BehaviorDetectionConfig(exit_zone="출입구"),
    )

    assert [person.track_id for person in report.people] == [1]
    person = report.people[0]
    assert person.payment_status == "paid"
    assert person.payment_event_id == "kiosk-pay-1"
    assert person.payment_linked_at_seconds == pytest.approx(3.0)
    assert person.exit_status == "paid_exit"
    assert person.exited_at_seconds == pytest.approx(6.9, abs=0.15)
    assert person.dwell_seconds == pytest.approx(6.8, abs=0.2)
    assert person.last_zone == "출입구"

    exit_event = next(event for event in report.behavior_events if event.kind == "entrance_exit")
    assert exit_event.track_id == 1
    assert exit_event.details["paymentStatus"] == "paid"
    assert exit_event.details["paymentEventId"] == "kiosk-pay-1"
    assert exit_event.details["exitStatus"] == "paid_exit"
    assert exit_event.details["enteredAtSeconds"] == pytest.approx(0.1, abs=0.15)

    # Before payment the box is orange, after the dropout it is still green.
    capture = cv2.VideoCapture(str(annotated))
    frames = []
    for index in (25, 45):
        capture.set(cv2.CAP_PROP_POS_FRAMES, index)
        ok, frame = capture.read()
        assert ok
        frames.append(frame)
    capture.release()

    def border_color(frame, index):
        x, y, _, height = red_path(index)
        return frame[y + height // 2, x].astype(int)

    assert np.abs(border_color(frames[0], 25) - UNPAID_COLOR).max() < 40
    assert np.abs(border_color(frames[1], 45) - PAID_COLOR).max() < 40


def test_payment_never_moves_to_another_human(tmp_path: Path):
    def blue_path(index):
        if index < 40:
            return (20, 58, 25, 80)
        return (min(170, 20 + (index - 40) * 10), 58, 25, 80)  # walks to the kiosk next to red

    def draw(frame, index):
        red = (150, 50, 30, 80) if index >= 10 else (60 + index * 9, 50, 30, 80)
        draw_box(frame, red, RED)
        draw_box(frame, blue_path(index), BLUE)

    source = write_video(tmp_path / "two.mp4", 70, draw)
    report = analyze_video(
        source,
        zones(),
        detector=ColorBlobDetector([RED, BLUE]),
        sample_every=1,
        payment_notifications=[PaymentNotification("pay-red", 3.0), PaymentNotification("pay-late", 6.0)],
        kiosk_zone="키오스크",
    )

    by_status = {person.payment_event_id: person for person in report.people}
    assert len(report.people) == 2
    assert set(by_status) == {"pay-red", None}
    assert [link.status for link in report.payment_links] == ["linked", "multiple_candidates"]
    assert report.payment_links[0].track_id == by_status["pay-red"].track_id
    assert by_status[None].payment_status == "unknown"


def test_ids_survive_two_people_crossing():
    tracker = CentroidTracker(min_confirmed=1)
    detector = ColorBlobDetector([RED, BLUE])
    seen: dict[int, set[str]] = {}
    for index in range(30):
        frame = np.zeros((180, 320, 3), dtype=np.uint8)
        draw_box(frame, (20 + index * 9, 50, 30, 80), RED)
        draw_box(frame, (280 - index * 9, 60, 30, 80), BLUE)
        visible = tracker.update(detector.detect(frame), None, frame)
        for track_id, (x, y, width, height, _) in visible.items():
            pixel = frame[y + 2, x + width // 2]  # top rows are never covered by the other person
            seen.setdefault(track_id, set()).add("red" if pixel[2] > pixel[0] else "blue")

    assert seen == {1: {"red"}, 2: {"blue"}}


def test_id_survives_approaching_the_camera():
    tracker = CentroidTracker()
    ids = set()
    for step in range(10):
        scale = 1 + step * 0.2
        width, height = int(40 * scale), int(100 * scale)
        ids |= set(tracker.update([(200 - width // 2, 50, width, height, 0.9)]))
    assert ids == {1}


def test_payment_notifications_accept_wall_clock_times(tmp_path: Path):
    path = tmp_path / "payments.json"
    path.write_text(
        '{"videoStartedAt":"2026-11-04T12:00:00+09:00","notifications":['
        '{"eventId":"pay-1","occurredAt":"2026-11-04T12:00:31.5+09:00"},'
        '{"eventId":"pay-2","atSeconds":40}]}',
        encoding="utf-8",
    )

    assert load_payment_notifications(path) == [
        PaymentNotification("pay-1", 31.5),
        PaymentNotification("pay-2", 40.0),
    ]


def test_detector_loss_without_an_exit_roi_is_not_reported_as_an_exit(tmp_path: Path):
    def path(index: int):
        return (40, 50, 30, 80) if index < 10 else None

    source = write_video(
        tmp_path / "occlusion-without-exit.mp4",
        30,
        lambda frame, index: draw_box(frame, path(index), RED),
    )

    report = analyze_video(
        source,
        [STORE],
        detector=ColorBlobDetector([RED]),
        sample_every=1,
        max_missing=2,
        behavior_config=BehaviorDetectionConfig(),
    )

    assert len(report.people) == 1
    assert report.people[0].exit_status == "tracking_lost"
    assert report.people[0].exited_at_seconds is None
    assert [event for event in report.behavior_events if event.kind == "entrance_exit"] == []


def test_paid_visit_ends_at_exit_before_same_looking_next_visitor_enters(tmp_path: Path):
    def visitor_path(index: int):
        if index < 8:
            return (20 + index * 16, 50, 30, 80)
        if index < 15:
            return (150, 50, 30, 80)
        if index < 20:
            return (min(260, 170 + (index - 15) * 25), 50, 30, 80)
        if index < 26:
            return None
        if index < 32:
            return (260 - (index - 26) * 20, 50, 30, 80)
        if index < 41:
            return (150, 50, 30, 80)
        if index < 51:
            return (150 + (index - 41) * 12, 50, 30, 80)
        return None

    source = write_video(
        tmp_path / "two-consecutive-visits.mp4",
        60,
        lambda frame, index: draw_box(frame, visitor_path(index), RED),
    )

    report = analyze_video(
        source,
        zones(),
        detector=ColorBlobDetector([RED]),
        sample_every=1,
        max_missing=24,
        payment_notifications=[PaymentNotification("first-visit-payment", 1.0)],
        kiosk_zone="키오스크",
        behavior_config=BehaviorDetectionConfig(exit_zone="출입구"),
    )

    assert len(report.people) == 2
    first, second = report.people
    assert first.track_id != second.track_id
    assert (first.payment_status, first.exit_status) == ("paid", "paid_exit")
    assert first.payment_event_id == "first-visit-payment"
    assert (second.payment_status, second.exit_status) == ("unknown", "payment_check_required")
    assert second.payment_event_id is None


def test_brief_dropout_while_entering_through_exit_roi_keeps_one_visit(tmp_path: Path):
    def path(index: int):
        if index < 3:
            return (270, 50, 30, 80)
        if index == 3:
            return None
        if index < 12:
            return (240 - (index - 4) * 18, 50, 30, 80)
        return (100, 50, 30, 80)

    source = write_video(
        tmp_path / "entry-dropout.mp4",
        20,
        lambda frame, index: draw_box(frame, path(index), RED),
    )

    report = analyze_video(
        source,
        zones(),
        detector=ColorBlobDetector([RED]),
        sample_every=1,
        max_missing=24,
        behavior_config=BehaviorDetectionConfig(exit_zone="출입구"),
    )

    assert len(report.people) == 1
    assert report.people[0].first_seen_seconds == pytest.approx(0.1)
    assert report.people[0].last_seen_seconds == pytest.approx(1.9)
    assert report.people[0].exit_status == "present_at_end"
