"""contract/keeper.schema.json의 이벤트 형식을 코드로 옮긴 모델. 형식을 바꿀 때는 두 곳을 함께 고친다."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Id = Annotated[str, StringConstraints(min_length=1, max_length=100)]
NonEmpty = Annotated[str, StringConstraints(min_length=1)]
Duration = Annotated[str, StringConstraints(pattern=r"^\d{2}:\d{2}$")]
CameraStatus = Literal["connected", "disconnected"]
InquiryStatus = Literal["forwarded", "ai_resolved"]
KioskVoice = Literal["F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    eventId: Id
    occurredAt: AwareDatetime


class MovementEvent(Event):
    type: Literal["alert.movement"]
    cameraId: Id
    from_: NonEmpty = Field(alias="from")
    to: NonEmpty
    unpaid: bool
    source: Literal["manual", "analysis"] = "manual"
    confidence: float | None = Field(default=None, ge=0, le=1)
    reason: Annotated[str, StringConstraints(max_length=500)] | None = None
    personId: Annotated[str, StringConstraints(max_length=100)] | None = None
    dwellSeconds: float | None = Field(default=None, ge=0)
    paymentStatus: Literal["paid", "unknown"] | None = None
    paymentEventId: Id | None = None


class DoorOpenEvent(Event):
    type: Literal["alert.door_open"]
    cameraId: Id
    openedAt: AwareDatetime
    limitMinutes: int = Field(ge=1, le=1440)


class DoorClosedEvent(Event):
    type: Literal["door.closed"]
    alertEventId: Id


class ProductDamageEvent(Event):
    type: Literal["alert.product_damage"]
    cameraId: Id
    product: str | None


class ClipReadyEvent(Event):
    type: Literal["clip.ready"]
    alertEventId: Id
    duration: Duration
    mediaId: Id | None = None


class InquiryCreatedEvent(Event):
    type: Literal["inquiry.created"]
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    note: Annotated[str, StringConstraints(max_length=1000)]
    transcript: list[Annotated[str, StringConstraints(max_length=2000)]] = Field(max_length=100)
    status: InquiryStatus
    deviceId: Id | None = None


class CameraStatusEvent(Event):
    type: Literal["camera.status"]
    cameraId: Id
    name: NonEmpty
    location: NonEmpty
    status: CameraStatus


IngestEvent = Annotated[
    MovementEvent
    | DoorOpenEvent
    | DoorClosedEvent
    | ProductDamageEvent
    | ClipReadyEvent
    | InquiryCreatedEvent
    | CameraStatusEvent,
    Field(discriminator="type"),
]


StoreName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class LoginRequest(BaseModel):
    email: Annotated[str, StringConstraints(max_length=200)]
    password: Annotated[str, StringConstraints(max_length=200)]


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"),
    ]
    password: Annotated[str, StringConstraints(min_length=8, max_length=200)]
    storeName: StoreName


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: Literal["confirmed", "normal"] = "confirmed"


class ReplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class StoreUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: StoreName


class KioskVoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    voice: KioskVoice


AssistantText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class StoreFaq(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class StoreAssistantConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intro: AssistantText
    hours: AssistantText
    location: AssistantText
    paymentGuide: AssistantText
    refundPolicy: AssistantText
    accessGuide: AssistantText
    contact: AssistantText
    faqs: list[StoreFaq] = Field(max_length=20)


class AssistantQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class NotificationSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    push: bool
    alert: bool
    door: bool
    inquiry: bool
    camera: bool
    sound: bool
