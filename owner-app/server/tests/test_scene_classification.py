"""Regression tests for the two misclassified demo scenes.

Scene 1 used to raise `도난 의심`; it is property damage. Scene 2 was a badly filmed clip
that used to raise `CCTV 훼손·가림 의심`; it must raise nothing camera-related.
"""

from pathlib import Path

import numpy as np

from keeper import video_analysis
from keeper.video_analysis import (
    BehaviorDetectionConfig,
    PersonSummary,
    Transition,
    VideoZone,
    analyze_video,
    build_analysis_alert_event,
    classify_transition_events,
    load_behavior_config,
)

from .video_fixtures import WHITE, ColorBlobDetector, draw_box, textured, write_video

DEMO = Path(__file__).resolve().parents[3] / "demo" / "store-event-detection"
FIXTURE = (40, 20, 120, 60)  # x, y, width, height of the shelf fixture


def damage_zones() -> list[VideoZone]:
    x, y, width, height = FIXTURE
    return [
        VideoZone("진열대", ((x, y), (x + width - 1, y), (x + width - 1, y + height - 1), (x, y + height - 1))),
        VideoZone("출입구", ((240, 0), (319, 0), (319, 179), (240, 179))),
        VideoZone("매장", ((0, 0), (319, 0), (319, 179), (0, 179))),
    ]


def person_x(index: int) -> int | None:
    if index < 10:
        return 270
    if index < 25:
        return round(270 - (index - 10) * (185 / 15))
    if index < 45:
        return 85
    if index < 60:
        return round(85 + (index - 45) * (185 / 15))
    position = 270 + (index - 60) * 10
    return position if position < 320 else None


def write_damage_scene(path: Path) -> Path:
    x, y, width, height = FIXTURE
    intact = textured(height, width, seed=1)
    broken = intact.copy()
    broken[:, width // 2 :] = 0
    broken[height // 2 - 2 : height // 2 + 2, :] = 230

    def draw(frame, index):
        frame[y : y + height, x : x + width] = broken if index >= 30 else intact
        left = person_x(index)
        if left is not None:
            draw_box(frame, (left, 15, min(30, 320 - left), 70), WHITE)

    return write_video(path, 80, draw)


def test_former_theft_scene_is_classified_as_property_damage(tmp_path: Path):
    source = write_damage_scene(tmp_path / "scene-1.mp4")

    report = analyze_video(
        source,
        damage_zones(),
        detector=ColorBlobDetector([WHITE]),
        sample_every=1,
        behavior_config=BehaviorDetectionConfig(damage_zone="진열대", exit_zone="출입구"),
    )

    damage = [event for event in report.behavior_events if event.kind == "product_damage"]
    assert len(damage) == 1
    assert damage[0].track_id == 1
    assert damage[0].reason == "Possible property damage detected. Review the video."
    event = build_analysis_alert_event("analysis-1", "cam-01", damage[0], "2026-11-04T12:00:00+09:00")
    assert event["type"] == "alert.product_damage"
    assert event["target"] == "property"
    assert event["source"] == "analysis"
    assert event["personId"] == "Human 1"
    assert "confirmed" not in event["reason"].lower()


def test_former_theft_scene_creates_no_theft_alert(tmp_path: Path):
    source = write_damage_scene(tmp_path / "scene-1.mp4")

    report = analyze_video(
        source,
        damage_zones(),
        detector=ColorBlobDetector([WHITE]),
        sample_every=1,
        behavior_config=load_behavior_config(DEMO / "01-damage-behavior.json"),
    )

    kinds = [event.kind for event in report.behavior_events]
    assert "theft_suspected" not in kinds
    assert "product_damage" in kinds
    # The unpaid exit is only a payment check request, never a theft claim.
    exit_event = next(event for event in report.behavior_events if event.kind == "entrance_exit")
    assert exit_event.details["exitStatus"] == "payment_check_required"
    assert "Video alone cannot establish theft" in exit_event.reason


def test_shelf_to_exit_without_payment_is_not_theft():
    transition = Transition(1, "진열대", "출입구", 12.0, 0.82)
    person = PersonSummary(1, 0.0, 14.0, 14.0, "unknown", None, exit_status="payment_check_required", exited_at_seconds=14.0)

    events = classify_transition_events(
        [transition], [person], BehaviorDetectionConfig(shelf_zone="진열대", exit_zone="출입구")
    )

    assert [event.kind for event in events] == ["entrance_exit"]
    assert events[0].details["exitStatus"] == "payment_check_required"


def write_capture_error_video(path: Path) -> Path:
    rng = np.random.default_rng(7)

    def draw(frame, index):
        # Lens covered / camera swung around while filming: violent global changes, no person.
        level = 230 if index % 2 else 10
        frame[:] = level
        shift = int(rng.integers(0, 120))
        frame[:, shift : shift + 60] = 255 - level

    return write_video(path, 60, draw)


def test_capture_error_video_creates_no_camera_tampering(tmp_path: Path):
    source = write_capture_error_video(tmp_path / "scene-2.mp4")
    zones = [VideoZone("매장", ((0, 0), (319, 0), (319, 179), (0, 179)))]

    for config in (BehaviorDetectionConfig(), load_behavior_config(DEMO / "02-capture-error-behavior.json")):
        report = analyze_video(
            source, zones, detector=ColorBlobDetector([WHITE]), sample_every=2, behavior_config=config
        )
        assert [event.kind for event in report.behavior_events if event.kind == "camera_tampering"] == []


def test_demo_profiles_no_longer_ship_theft_or_tampering_rules():
    names = sorted(path.name for path in DEMO.glob("*.json"))
    assert not any("theft" in name or "tampering" in name for name in names)
    for path in DEMO.glob("*-behavior.json"):
        config = load_behavior_config(path)
        assert config.camera_tampering_enabled is False
        assert config.shelf_zone is None


def test_camera_tampering_heuristic_only_runs_when_explicitly_enabled():
    dark = np.zeros((120, 160, 3), dtype=np.uint8)
    light = np.full((120, 160, 3), 255, dtype=np.uint8)

    def run(config):
        detector = video_analysis.BehaviorDetector(config)
        events = []
        for at_seconds, frame in enumerate((dark, light, dark, light)):
            events.extend(detector.observe(frame, {}, float(at_seconds), []))
        return [event.kind for event in events]

    assert run(BehaviorDetectionConfig(camera_motion_threshold=20, camera_motion_seconds=2)) == []
    assert run(
        BehaviorDetectionConfig(camera_tampering_enabled=True, camera_motion_threshold=20, camera_motion_seconds=2)
    ) == ["camera_tampering"]


def test_damage_watch_ignores_changes_outside_a_non_rectangular_roi():
    triangle = VideoZone("삼각 진열대", ((20, 20), (120, 20), (20, 120)))
    detector = video_analysis.BehaviorDetector(
        BehaviorDetectionConfig(
            damage_zone="삼각 진열대",
            damage_change_threshold=0.01,
            damage_seconds=1,
            damage_person_overlap=0.01,
        ),
        [triangle],
    )
    baseline = np.zeros((140, 140, 3), dtype=np.uint8)
    changed_outside = baseline.copy()
    changed_outside[80:115, 80:115] = 255
    outside_person = {1: (80, 80, 35, 35, 0.9)}

    events = []
    events.extend(detector.observe(baseline, {}, 0.0, []))
    events.extend(detector.observe(baseline, outside_person, 1.0, []))
    events.extend(detector.observe(changed_outside, {}, 2.0, []))
    events.extend(detector.observe(changed_outside, {}, 3.0, []))

    assert [event for event in events if event.kind == "product_damage"] == []
