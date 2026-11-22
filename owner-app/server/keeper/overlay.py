"""OpenCV drawing for analysis videos: person boxes, joints, skeletons, doors.

English demo labels are produced while the detector renders the original footage.
Pillow uses a TrueType font if available; OpenCV supplies an ASCII fallback.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np

from .appliances import ApplianceConfig, DoorObservation
from .pose import SKELETON, PersonPose


Detection = tuple[int, int, int, int, float]
Color = tuple[int, int, int]  # BGR

PAID_COLOR: Color = (60, 200, 60)
UNPAID_COLOR: Color = (0, 165, 255)
UNCERTAIN_COLOR: Color = (150, 150, 150)
APPLIANCE_COLOR: Color = (235, 235, 235)
DOOR_COLORS: dict[str, Color] = {
    "open": (40, 40, 230),
    "closed": (230, 170, 40),
    "unknown": UNCERTAIN_COLOR,
}
DOOR_STATE_LABELS = {"open": "Open", "closed": "Closed", "unknown": "Unknown"}
DOOR_STATE_ASCII = {"open": "OPEN", "closed": "CLOSED", "unknown": "UNKNOWN"}

FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
    "C:/Windows/Fonts/malgun.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
)


def format_duration(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60:02}:{whole % 60:02}"


def person_color(paid: bool, confidence: float, low_confidence: float) -> Color:
    if paid:
        return PAID_COLOR
    if confidence < low_confidence:
        return UNCERTAIN_COLOR
    return UNPAID_COLOR


def person_label(track_id: int, paid: bool, dwell_seconds: float, ascii_only: bool = False) -> str:
    if ascii_only:
        status = "PAID" if paid else "PAYMENT PENDING"
        return f"Human {track_id} | {status} | Dwell {format_duration(dwell_seconds)}"
    status = "Paid" if paid else "Payment unverified"
    return f"Human {track_id} | {status} | Dwell {format_duration(dwell_seconds)}"


@lru_cache(maxsize=1)
def _font():
    try:
        from PIL import ImageFont  # type: ignore[import-not-found]
    except ImportError:
        return None
    configured = os.environ.get("KEEPER_OVERLAY_FONT")
    for candidate in ((configured,) if configured else ()) + FONT_CANDIDATES:
        if candidate and Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, 18)
            except OSError:
                continue
    return None


def korean_text_available() -> bool:
    return _font() is not None


@lru_cache(maxsize=512)
def _render_label(text: str, background: Color) -> np.ndarray | None:
    font = _font()
    if font is None:
        return None
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    left, top, right, bottom = font.getbbox(text)
    image = Image.new("RGB", (right - left + 10, bottom - top + 8), background[::-1])
    ImageDraw.Draw(image).text((5 - left, 4 - top), text, font=font, fill=(20, 20, 20))
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


def draw_label(frame: np.ndarray, text: str, ascii_text: str, anchor: tuple[int, int], color: Color) -> None:
    """Draw a filled label whose bottom-left corner sits at `anchor`."""
    x, y = anchor
    label = _render_label(text, color)
    if label is None:
        (width, height), baseline = cv2.getTextSize(ascii_text, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 1)
        label = np.full((height + baseline + 8, width + 8, 3), color, dtype=np.uint8)
        cv2.putText(
            label, ascii_text, (4, height + 3), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (20, 20, 20), 1, cv2.LINE_AA
        )
    height, width = label.shape[:2]
    top = max(0, y - height)
    left = max(0, min(x, frame.shape[1] - width))
    right = min(frame.shape[1], left + width)
    bottom = min(frame.shape[0], top + height)
    if right > left and bottom > top:
        frame[top:bottom, left:right] = label[: bottom - top, : right - left]


def draw_person(
    frame: np.ndarray,
    track_id: int,
    detection: Detection,
    pose: PersonPose | None,
    paid: bool,
    dwell_seconds: float,
    *,
    min_keypoint_score: float = 0.3,
    low_confidence: float = 0.35,
) -> Color:
    """Box, joints and skeleton all share one color so payment state is visible at a glance."""
    x, y, width, height, confidence = detection
    color = person_color(paid, confidence, low_confidence)
    cv2.rectangle(frame, (x, y), (x + width, y + height), color, 3)
    if pose is not None:
        points = {point.name: point for point in pose.visible(min_keypoint_score)}
        for start, end in SKELETON:
            if start in points and end in points:
                cv2.line(
                    frame,
                    (int(points[start].x), int(points[start].y)),
                    (int(points[end].x), int(points[end].y)),
                    color,
                    2,
                    cv2.LINE_AA,
                )
        head = pose.head(min_keypoint_score)
        shoulders = [points[name] for name in ("left_shoulder", "right_shoulder") if name in points]
        if head is not None and shoulders:
            neck = (
                int(sum(p.x for p in shoulders) / len(shoulders)),
                int(sum(p.y for p in shoulders) / len(shoulders)),
            )
            cv2.line(frame, (int(head[0]), int(head[1])), neck, color, 2, cv2.LINE_AA)
        if head is not None:
            cv2.circle(frame, (int(head[0]), int(head[1])), 7, color, -1, cv2.LINE_AA)
        for point in points.values():
            if point.name in ("nose", "left_eye", "right_eye", "left_ear", "right_ear"):
                continue
            cv2.circle(frame, (int(point.x), int(point.y)), 4, color, -1, cv2.LINE_AA)
    draw_label(
        frame,
        person_label(track_id, paid, dwell_seconds),
        person_label(track_id, paid, dwell_seconds, ascii_only=True),
        (x, y),
        color,
    )
    return color


def door_label(observation: DoorObservation, ascii_only: bool = False) -> str:
    percentage = "--" if observation.open_percentage is None else f"{observation.open_percentage:.0f}%"
    states = DOOR_STATE_ASCII if ascii_only else DOOR_STATE_LABELS
    conf = "conf" if ascii_only else "Conf."
    return f"{observation.door_id} {states[observation.state]} {percentage} ({conf} {observation.confidence:.2f})"


def english_appliance_name(label: str) -> str:
    return {
        "음료 냉장고": "Beverage Fridge",
        "아이스크림 냉동고": "Ice Cream Freezer",
        "냉동고": "Freezer",
    }.get(label, label)


def draw_appliances(
    frame: np.ndarray,
    appliances: Iterable[ApplianceConfig],
    observations: dict[tuple[str, str], DoorObservation],
) -> None:
    for appliance in appliances:
        x1, y1, x2, y2 = appliance.box
        cv2.rectangle(frame, (x1, y1), (x2, y2), APPLIANCE_COLOR, 2)
        draw_label(
            frame,
            f"{english_appliance_name(appliance.label)} ({appliance.appliance_id})",
            appliance.appliance_id,
            (x1, y1),
            APPLIANCE_COLOR,
        )
        for door in appliance.doors:
            observation = observations.get((appliance.appliance_id, door.door_id))
            state = observation.state if observation else "unknown"
            color = DOOR_COLORS[state]
            dx1, dy1, dx2, dy2 = door.box
            cv2.rectangle(frame, (dx1, dy1), (dx2, dy2), color, 2)
            if observation is not None:
                draw_label(
                    frame,
                    door_label(observation),
                    door_label(observation, ascii_only=True),
                    (dx1 + 2, dy2),
                    color,
                )
