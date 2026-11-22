import numpy as np

from keeper.appliances import ApplianceConfig, DoorConfig, DoorObservation
from keeper.overlay import (
    DOOR_COLORS,
    PAID_COLOR,
    UNCERTAIN_COLOR,
    UNPAID_COLOR,
    door_label,
    draw_appliances,
    draw_person,
    person_label,
)

from .video_fixtures import pose_in_box

BOX = (50, 60, 60, 120, 0.9)


def pose():
    return pose_in_box(BOX, scores={"left_wrist": 0.1})


def pixel(frame, x, y):
    return tuple(int(value) for value in frame[int(round(y)), int(round(x))])


def count_color(frame, color):
    return int(np.count_nonzero(np.all(frame == np.array(color, dtype=np.uint8), axis=2)))


def test_unpaid_person_is_never_drawn_green():
    frame = np.zeros((240, 240, 3), dtype=np.uint8)

    color = draw_person(frame, 1, BOX, pose(), paid=False, dwell_seconds=18)

    assert color == UNPAID_COLOR
    assert pixel(frame, 50, 120) == UNPAID_COLOR  # box edge
    shoulder = pose().get("left_shoulder", 0.3)
    assert pixel(frame, shoulder.x, shoulder.y) == UNPAID_COLOR
    assert count_color(frame, PAID_COLOR) == 0


def test_paid_person_box_joints_and_skeleton_all_turn_green():
    frame = np.zeros((240, 240, 3), dtype=np.uint8)

    draw_person(frame, 1, BOX, pose(), paid=True, dwell_seconds=31)

    hip, knee = pose().get("left_hip", 0.3), pose().get("left_knee", 0.3)
    head = pose().head(0.3)
    assert pixel(frame, 50, 120) == PAID_COLOR
    assert pixel(frame, hip.x, hip.y) == PAID_COLOR
    assert pixel(frame, (hip.x + knee.x) / 2, (hip.y + knee.y) / 2) == PAID_COLOR
    assert pixel(frame, head[0], head[1]) == PAID_COLOR
    assert count_color(frame, UNPAID_COLOR) == 0


def test_low_confidence_joint_is_not_drawn():
    frame = np.zeros((240, 240, 3), dtype=np.uint8)

    draw_person(frame, 1, BOX, pose(), paid=False, dwell_seconds=0)

    wrist = next(point for point in pose().keypoints if point.name == "left_wrist")
    elbow = pose().get("left_elbow", 0.3)
    between = ((wrist.x + elbow.x) / 2, (wrist.y + elbow.y) / 2)
    assert pixel(frame, wrist.x, wrist.y) == (0, 0, 0)
    assert pixel(frame, *between) == (0, 0, 0)


def test_low_confidence_person_is_grey_unless_paid():
    frame = np.zeros((240, 240, 3), dtype=np.uint8)
    weak = (*BOX[:4], 0.2)

    assert draw_person(frame, 2, weak, None, paid=False, dwell_seconds=0) == UNCERTAIN_COLOR
    assert draw_person(frame, 2, weak, None, paid=True, dwell_seconds=0) == PAID_COLOR


def test_labels_use_stable_human_ids_and_payment_text():
    assert person_label(1, False, 18) == "Human 1 | Payment unverified | Dwell 00:18"
    assert person_label(1, True, 31) == "Human 1 | Paid | Dwell 00:31"
    assert person_label(1, True, 31, ascii_only=True) == "Human 1 | PAID | Dwell 00:31"


def test_appliance_and_door_boxes_are_drawn_with_state():
    door = DoorConfig("door-01", (20, 20, 60, 100))
    appliance = ApplianceConfig("fridge-01", "display_fridge", "음료 냉장고", (10, 10, 120, 110), (door,))
    observation = DoorObservation("fridge-01", "display_fridge", "음료 냉장고", "door-01", "open", 62.0, 0.71, 3.0)
    frame = np.zeros((160, 160, 3), dtype=np.uint8)

    draw_appliances(frame, [appliance], {("fridge-01", "door-01"): observation})

    assert pixel(frame, 20, 60) == DOOR_COLORS["open"]
    assert pixel(frame, 120, 60) == (235, 235, 235)
    assert door_label(observation) == "door-01 Open 62% (Conf. 0.71)"
