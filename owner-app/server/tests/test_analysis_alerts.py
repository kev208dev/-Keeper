"""How analysis events reach the owner app."""

from keeper.video_analysis import BehaviorEvent, build_analysis_alert_event

AT = "2026-10-23T14:08:00+09:00"


def test_property_damage_reaches_owner_as_damage_review(store):
    behavior = BehaviorEvent(
        "product_damage", 9.0, 0.62, 1, "기물 파손 가능성이 감지되어 영상 확인이 필요합니다.", {"target": "property"}
    )
    store.send_ok(build_analysis_alert_event("damage-1", "cam-01", behavior, AT))

    [alert] = store.dashboard(store.login())["alerts"]
    assert alert["kind"] == "product"
    assert alert["title"] == "Possible Property Damage"
    assert alert["target"] == "property"
    assert alert["reason"] == "기물 파손 가능성이 감지되어 영상 확인이 필요합니다."
    assert alert["personId"] == "Human 1"
    assert "theft" not in alert["title"].lower()


def test_manual_product_damage_keeps_its_original_shape(store):
    store.send_ok(
        {"eventId": "damage-2", "type": "alert.product_damage", "occurredAt": AT, "cameraId": "cam-01", "product": None}
    )

    [alert] = store.dashboard(store.login())["alerts"]
    assert alert["title"] == "Possible Product Damage"
    assert "target" not in alert and "source" not in alert


def _exit(status: str, payment: str | None) -> BehaviorEvent:
    return BehaviorEvent(
        "entrance_exit",
        40.0,
        0.7,
        3,
        "퇴장",
        {
            "personId": "Human 3",
            "enteredAtSeconds": 2.0,
            "exitedAtSeconds": 40.0,
            "dwellSeconds": 38.0,
            "lastPosition": [300, 90],
            "lastZone": "출입구",
            "paymentStatus": "paid" if payment else "unknown",
            "paymentEventId": payment,
            "paymentLinkedAtSeconds": 30.0 if payment else None,
            "exitStatus": status,
        },
    )


def test_exit_titles_follow_the_linked_payment(store):
    store.send_ok(build_analysis_alert_event("exit-paid", "cam-01", _exit("paid_exit", "pay-1"), AT))
    store.send_ok(
        build_analysis_alert_event(
            "exit-unpaid", "cam-01", _exit("payment_check_required", None), "2026-10-23T14:09:00+09:00"
        )
    )

    alerts = {alert["id"]: alert for alert in store.dashboard(store.login())["alerts"]}
    assert (alerts["exit-paid"]["title"], alerts["exit-paid"]["tone"]) == ("Exited After Payment", "green")
    assert alerts["exit-paid"]["paymentEventId"] == "pay-1"
    assert alerts["exit-paid"]["paymentLinkedAtSeconds"] == 30.0
    unpaid = alerts["exit-unpaid"]
    assert (unpaid["title"], unpaid["tone"]) == ("Verify Payment", "orange")
    assert unpaid["paymentStatus"] == "unknown"
    assert "paymentEventId" not in unpaid
    assert unpaid["enteredAtSeconds"] == 2.0 and unpaid["exitedAtSeconds"] == 40.0


def test_door_state_alert_carries_every_door_of_the_appliance(store):
    behavior = BehaviorEvent(
        "door_open_suspected",
        24.0,
        0.81,
        None,
        "문 상태 확인이 필요합니다.",
        {
            "applianceId": "fridge-01",
            "applianceLabel": "음료 냉장고",
            "applianceType": "display_fridge",
            "doorId": "door-01",
            "openPercentage": 68.0,
            "doors": [
                {"doorId": "door-01", "state": "open", "openPercentage": 68.0, "confidence": 0.81, "observedAtSeconds": 24.0},
                {"doorId": "door-02", "state": "unknown", "openPercentage": None, "confidence": 0.0, "observedAtSeconds": 24.0},
            ],
        },
    )
    store.send_ok(build_analysis_alert_event("door-1", "cam-01", behavior, AT))

    [alert] = store.dashboard(store.login())["alerts"]
    assert alert["title"] == "Possible Fridge or Freezer Door Left Open"
    assert alert["applianceLabel"] == "음료 냉장고"
    assert [door["state"] for door in alert["doors"]] == ["open", "unknown"]
    assert alert["doors"][1]["openPercentage"] is None


def test_alert_for_unknown_appliance_type_is_rejected(store):
    event = build_analysis_alert_event(
        "door-2",
        "cam-01",
        BehaviorEvent("door_open_suspected", 1.0, 0.5, None, "확인", {"applianceType": "oven"}),
        AT,
    )
    assert store.send(event).status_code == 422
