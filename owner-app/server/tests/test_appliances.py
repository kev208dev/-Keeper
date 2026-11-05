import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from keeper.appliances import (
    ApplianceMonitor,
    DoorStateEstimator,
    load_appliance_setup,
)

from .video_fixtures import textured

DOOR_1 = (30, 30, 110, 210)
DOOR_2 = (110, 30, 190, 210)
LID = (215, 125, 295, 215)
ICE_LID = (215, 25, 295, 105)


def closed_frame() -> np.ndarray:
    frame = np.full((240, 320, 3), 90, dtype=np.uint8)
    for seed, (x1, y1, x2, y2) in enumerate((DOOR_1, DOOR_2, LID, ICE_LID), start=1):
        frame[y1:y2, x1:x2] = textured(y2 - y1, x2 - x1, seed)
    return frame


def open_frame(door=DOOR_1) -> np.ndarray:
    frame = closed_frame()
    x1, y1, x2, y2 = door
    # Open door: the reflective glass is replaced by the dark, shelved interior.
    interior = textured(y2 - y1, x2 - x1, seed=99) // 3
    interior[:: 20] = 220
    frame[y1:y2, x1:x2] = interior
    return frame


def write_setup(tmp_path: Path, smoothing_window: int = 3, open_alert_seconds: float = 2) -> Path:
    closed = closed_frame()
    cv2.imwrite(str(tmp_path / "fridge-closed.png"), closed)
    x1, y1, x2, y2 = ICE_LID
    cv2.imwrite(str(tmp_path / "ice-lid-closed.png"), closed[y1:y2, x1:x2])
    door = {"openThreshold": 30, "closeThreshold": 15, "fullyOpenScore": 0.5, "smoothingWindow": smoothing_window}
    config = {
        "openAlertSeconds": open_alert_seconds,
        "appliances": [
            {
                "applianceId": "fridge-01",
                "type": "display_fridge",
                "label": "음료 냉장고",
                "box": [20, 20, 200, 220],
                "doors": [
                    {"doorId": "door-01", "box": list(DOOR_1), "closedReference": "fridge-closed.png", **door},
                    {"doorId": "door-02", "box": list(DOOR_2), "closedReference": "fridge-closed.png", **door},
                ],
            },
            {
                "applianceId": "freezer-01",
                "type": "freezer",
                "label": "냉동고",
                "box": [210, 120, 300, 220],
                "doors": [{"doorId": "lid-01", "box": list(LID), "closedReferenceAtSeconds": 0, **door}],
            },
            {
                "applianceId": "ice-01",
                "type": "ice_cream_freezer",
                "label": "아이스크림 냉동고",
                "box": [210, 20, 300, 110],
                "doors": [{"doorId": "lid-01", "box": list(ICE_LID), "closedReference": "ice-lid-closed.png", **door}],
            },
        ],
    }
    path = tmp_path / "appliances.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return path


def test_appliance_and_per_door_settings_are_loaded(tmp_path: Path):
    setup = load_appliance_setup(write_setup(tmp_path))

    assert [(item.appliance_id, item.appliance_type, item.label) for item in setup.appliances] == [
        ("fridge-01", "display_fridge", "음료 냉장고"),
        ("freezer-01", "freezer", "냉동고"),
        ("ice-01", "ice_cream_freezer", "아이스크림 냉동고"),
    ]
    fridge = setup.appliances[0]
    assert fridge.box == (20, 20, 200, 220)
    assert [door.door_id for door in fridge.doors] == ["door-01", "door-02"]
    assert fridge.doors[0].box == DOOR_1
    assert fridge.doors[0].closed_reference == tmp_path / "fridge-closed.png"
    assert (fridge.doors[0].open_threshold, fridge.doors[0].close_threshold) == (30, 15)
    assert setup.appliances[1].doors[0].closed_reference_at_seconds == 0
    assert setup.open_alert_seconds == 2


@pytest.mark.parametrize(
    "change, message",
    [
        ({"openThreshold": 10, "closeThreshold": 20}, "closeThreshold"),
        ({"box": [50, 50, 40, 60]}, "box"),
        ({"closedReference": None}, "closedReference"),
    ],
)
def test_invalid_door_settings_are_rejected(tmp_path: Path, change, message):
    path = write_setup(tmp_path)
    config = json.loads(path.read_text(encoding="utf-8"))
    config["appliances"][0]["doors"][0].update(change)
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        load_appliance_setup(path)


def _estimator(tmp_path: Path, smoothing_window: int = 3, door_index: int = 0) -> DoorStateEstimator:
    setup = load_appliance_setup(write_setup(tmp_path, smoothing_window))
    fridge = setup.appliances[0]
    return DoorStateEstimator(fridge, fridge.doors[door_index])


def test_closed_reference_reads_close_to_zero_percent(tmp_path: Path):
    estimator = _estimator(tmp_path)

    observations = [estimator.observe(closed_frame(), [], at / 2) for at in range(4)]

    last = observations[-1]
    assert (last.appliance_id, last.appliance_type, last.door_id) == ("fridge-01", "display_fridge", "door-01")
    assert last.state == "closed"
    assert last.open_percentage is not None and last.open_percentage < 5
    assert last.confidence > 0.5
    assert last.observed_at_seconds == 1.5


def test_open_door_raises_the_open_percentage(tmp_path: Path):
    estimator = _estimator(tmp_path)
    closed = [estimator.observe(closed_frame(), [], float(at)) for at in range(3)][-1]

    opened = [estimator.observe(open_frame(), [], float(at)) for at in range(3, 7)][-1]

    assert opened.state == "open"
    assert opened.open_percentage > 30
    assert opened.open_percentage > closed.open_percentage + 25


def test_door_hidden_by_a_person_is_unknown(tmp_path: Path):
    setup = load_appliance_setup(write_setup(tmp_path))
    monitor = ApplianceMonitor(setup)
    for at in range(3):
        monitor.observe(closed_frame(), [], float(at))

    person = (25, 20, 90, 200, 0.9)  # stands in front of door-01 only
    observations, _ = monitor.observe(open_frame(), [person], 3.0)
    by_door = {(item.appliance_id, item.door_id): item for item in observations}

    hidden = by_door[("fridge-01", "door-01")]
    assert (hidden.state, hidden.open_percentage, hidden.confidence) == ("unknown", None, 0.0)
    assert by_door[("fridge-01", "door-02")].state == "closed"


def _blend(alpha: float) -> np.ndarray:
    return cv2.addWeighted(open_frame(), alpha, closed_frame(), 1 - alpha, 0)


def test_hysteresis_prevents_state_flicker_between_thresholds(tmp_path: Path):
    probe = _estimator(tmp_path, smoothing_window=1)
    for at in range(3):
        probe.observe(closed_frame(), [], float(at))
    in_band = None
    for alpha in np.linspace(0.05, 0.95, 37):
        percentage = probe.observe(_blend(float(alpha)), [], 10.0).open_percentage
        if 18 <= percentage <= 27:
            in_band = float(alpha)
            break
    assert in_band is not None, "no blend lands between close and open thresholds"

    estimator = _estimator(tmp_path, smoothing_window=1)
    sequence = [closed_frame()] * 3 + [open_frame()] * 2 + [_blend(in_band)] * 3 + [closed_frame()] * 2 + [_blend(in_band)] * 3
    states = [estimator.observe(frame, [], float(at)).state for at, frame in enumerate(sequence)]

    # In-band frames keep whatever state was last decided: open stays open, closed stays closed.
    assert states == ["closed"] * 3 + ["open"] * 2 + ["open"] * 3 + ["closed"] * 2 + ["closed"] * 3


def test_monitor_alerts_once_when_a_door_stays_open(tmp_path: Path):
    setup = load_appliance_setup(write_setup(tmp_path, open_alert_seconds=2))
    monitor = ApplianceMonitor(setup)
    alerts = []
    for at in range(3):
        alerts += monitor.observe(closed_frame(), [], float(at))[1]
    for at in range(3, 12):
        alerts += monitor.observe(open_frame(), [], float(at))[1]

    assert len(alerts) == 1
    alert = alerts[0]
    assert (alert.observation.appliance_id, alert.observation.door_id) == ("fridge-01", "door-01")
    assert alert.observation.observed_at_seconds - alert.opened_at_seconds >= 2
    assert {item.door_id: item.state for item in alert.doors} == {"door-01": "open", "door-02": "closed"}
    # The freezer lid calibrated from the first frame stayed closed.
    assert monitor.latest[("freezer-01", "lid-01")].state == "closed"


def test_unknown_occlusion_does_not_count_toward_open_alert_duration(tmp_path: Path):
    setup = load_appliance_setup(
        write_setup(tmp_path, smoothing_window=1, open_alert_seconds=3)
    )
    monitor = ApplianceMonitor(setup)
    for at in range(3):
        monitor.observe(closed_frame(), [], float(at))
    for at in (3, 4):
        assert monitor.observe(open_frame(), [], float(at))[1] == []

    person = (25, 20, 90, 200, 0.9)
    for at in (5, 6, 7):
        observations, alerts = monitor.observe(open_frame(), [person], float(at))
        assert alerts == []
        door = next(
            item
            for item in observations
            if (item.appliance_id, item.door_id) == ("fridge-01", "door-01")
        )
        assert door.state == "unknown"

    # The first visible-open frame starts a new observable episode instead of
    # inheriting time from before the occlusion.
    assert monitor.observe(open_frame(), [], 8.0)[1] == []
    assert monitor.observe(open_frame(), [], 10.0)[1] == []
    alerts = monitor.observe(open_frame(), [], 11.0)[1]
    assert len(alerts) == 1
    assert alerts[0].opened_at_seconds == 8.0


def test_analyze_video_reports_door_states_and_open_alert(tmp_path: Path):
    from keeper.video_analysis import VideoZone, analyze_video, build_analysis_alert_event
    from keeper.schemas import BehaviorAlertEvent

    from .video_fixtures import write_video

    setup = load_appliance_setup(write_setup(tmp_path, open_alert_seconds=2))
    closed, opened = closed_frame(), open_frame()

    def draw(frame, index):
        frame[:] = opened if 10 <= index < 50 else closed

    source = write_video(tmp_path / "door.mp4", 60, draw, size=(320, 240))
    annotated = tmp_path / "annotated.mp4"
    report = analyze_video(
        source,
        [VideoZone("매장", ((0, 0), (319, 0), (319, 239), (0, 239)))],
        detector=type("NoPeople", (), {"detect": lambda self, frame: []})(),
        sample_every=2,
        annotated_output=annotated,
        appliances=setup,
    )

    alerts = [event for event in report.behavior_events if event.kind == "door_open_suspected"]
    assert len(alerts) == 1
    assert alerts[0].details["applianceId"] == "fridge-01"
    assert alerts[0].details["doorId"] == "door-01"
    assert alerts[0].details["openPercentage"] > 30
    states = [(item.door_id, item.state) for item in report.door_observations if item.appliance_id == "fridge-01"]
    assert ("door-01", "open") in states and states[-1] in {("door-01", "closed"), ("door-02", "closed")}
    payload = build_analysis_alert_event("door-1", "cam-01", alerts[0], "2026-11-04T12:00:00+09:00")
    BehaviorAlertEvent.model_validate(payload)
    assert annotated.is_file() and annotated.stat().st_size > 0
