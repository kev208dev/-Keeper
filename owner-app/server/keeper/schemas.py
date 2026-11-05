"""contract/keeper.schema.json의 이벤트 형식을 코드로 옮긴 모델. 형식을 바꿀 때는 두 곳을 함께 고친다."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Id = Annotated[str, StringConstraints(min_length=1, max_length=100)]
NonEmpty = Annotated[str, StringConstraints(min_length=1)]
Duration = Annotated[str, StringConstraints(pattern=r"^\d{2}:\d{2}$")]
CameraStatus = Literal["connected", "disconnected"]
InquiryStatus = Literal["forwarded", "ai_resolved"]
KioskVoice = Literal["F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"]
BehaviorCategory = Literal[
    "theft_suspected",
    "camera_tampering",
    "person_lying",
    "door_open_suspected",
    "entrance_exit",
    "payment_confirmed",
]
ApplianceType = Literal["display_fridge", "freezer", "ice_cream_freezer"]
DoorState = Literal["open", "closed", "unknown"]
Seconds = Annotated[float, Field(ge=0)]
Percentage = Annotated[float, Field(ge=0, le=100)]
ShortText = Annotated[str, StringConstraints(max_length=100)]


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
    # property는 매장 기물 파손 의심. 영상 분석은 파손을 확정하지 않고 확인을 요청한다.
    target: Literal["product", "property"] | None = None
    source: Literal["manual", "analysis"] | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    reason: Annotated[str, StringConstraints(max_length=500)] | None = None
    personId: ShortText | None = None


class DoorStateSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doorId: Id
    state: DoorState
    openPercentage: Percentage | None
    confidence: float = Field(ge=0, le=1)
    observedAtSeconds: Seconds


class BehaviorAlertEvent(Event):
    type: Literal["alert.behavior"]
    cameraId: Id
    category: BehaviorCategory
    confidence: float = Field(ge=0, le=1)
    reason: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    personId: Annotated[str, StringConstraints(max_length=100)] | None = None
    detectionBasis: Literal["pose", "box_fallback"] | None = None
    enteredAtSeconds: Seconds | None = None
    exitedAtSeconds: Seconds | None = None
    dwellSeconds: Seconds | None = None
    lastPosition: Annotated[list[float], Field(min_length=2, max_length=2)] | None = None
    lastZone: ShortText | None = None
    paymentStatus: Literal["paid", "unknown"] | None = None
    paymentEventId: Id | None = None
    paymentLinkedAtSeconds: Seconds | None = None
    exitStatus: Literal["paid_exit", "payment_check_required"] | None = None
    applianceId: Id | None = None
    applianceLabel: ShortText | None = None
    applianceType: ApplianceType | None = None
    doorId: Id | None = None
    openPercentage: Percentage | None = None
    doors: list[DoorStateSnapshot] | None = Field(default=None, max_length=20)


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
    | BehaviorAlertEvent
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
