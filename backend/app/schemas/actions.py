"""Actions (design §4 'Action anatomy', §9 composite config)."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORM

NAME = r"^[a-z][a-z0-9_]{1,40}$"
ActionType = Literal["composite", "create_record", "lookup_record", "update_record_status", "check_availability", "external_query"]
# handoff is not an action row: config.handoff.enabled adds the handoff_to_human tool (DECISIONS 53).
PARAM = r"^[a-z][a-z0-9_]{0,40}$"


class _Step(BaseModel):
    model_config = {"extra": "forbid"}


class ValidateStep(_Step):
    type: Literal["validate"]


class ResolveReferenceStep(_Step):
    type: Literal["resolve_reference"]
    field: str
    entity: str
    match_on: str | None = None
    optional: bool = False


class CheckRuleStep(_Step):
    type: Literal["check_rule"]
    rule: Literal["weekday_allowed", "date_range", "time_window"]
    field: str
    source: str | None = None  # weekday_allowed: path to a list of weekdays, e.g. department.working_days
    days: list[Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]] | None = None  # weekday_allowed: fixed open days
    min: str | None = None  # date_range: today, today+N or ISO
    max: str | None = None
    start: str | None = None  # time_window: "09:00" or a path like department.opd_start
    end: str | None = None
    message: str | None = None


class CheckCapacityStep(_Step):
    type: Literal["check_capacity"]
    count_where: dict
    max_from: str | None = None
    max: int | None = Field(None, ge=0)
    message: str | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.max_from is None) == (self.max is None):
            raise ValueError("check_capacity needs exactly one of max_from or max")
        return self


class CheckDuplicateStep(_Step):
    type: Literal["check_duplicate"]
    where: dict
    message: str | None = None


class GenerateTokenStep(_Step):
    type: Literal["generate_token"]
    format: str = Field(min_length=1, max_length=120)
    scope: str | None = Field(None, max_length=200)
    target_field: str
    reset: Literal["never", "daily", "monthly"] = "never"


class InsertRecordStep(_Step):
    type: Literal["insert_record"]
    set: dict = Field(default_factory=dict)


class UpdateRecordStep(_Step):
    type: Literal["update_record"]
    set: dict


class NotifyStep(_Step):
    type: Literal["notify"]
    channel: Literal["webhook", "sms"] = "webhook"
    url: str | None = None
    secret: str | None = Field(None, description="Name of a webhook_secret used to sign the body")
    to_field: str | None = Field(None, description="sms: phone field of the record")
    template: dict[str, str] | None = Field(None, description="sms: text per language, with {{placeholders}}")
    optional: bool = True

    @model_validator(mode="after")
    def _channel(self):
        if self.channel == "sms" and not (self.to_field and self.template):
            raise ValueError("sms notify needs to_field and template")
        return self


Step = Annotated[
    ValidateStep | ResolveReferenceStep | CheckRuleStep | CheckCapacityStep | CheckDuplicateStep
    | GenerateTokenStep | InsertRecordStep | UpdateRecordStep | NotifyStep,
    Field(discriminator="type"),
]


class RateLimit(BaseModel):
    per: str  # field key, e.g. phone
    max: int = Field(ge=1, le=1000)
    window: Literal["1h", "1d", "7d", "30d"] = "1d"


class VerifyOtp(BaseModel):
    model_config = {"extra": "forbid"}
    field: str = Field(description="Phone field the one-time code is sent to")


class QueryParam(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = Field(pattern=PARAM)
    type: Literal["string", "integer", "number", "boolean", "date"] = "string"
    description: str = Field("", max_length=300)
    required: bool = True


class ActionConfig(BaseModel):
    model_config = {"extra": "forbid"}
    input_fields: list[str] | None = None
    steps: list[Step] = Field(default_factory=list, max_length=30)
    success_template: dict[str, str] = Field(default_factory=dict)
    failure_template: dict[str, str] = Field(default_factory=dict)
    rate_limit: RateLimit | None = None
    # lookup_record / update_record_status
    verify_field: str | None = None
    set_status: str | None = None
    allowed_from: list[str] | None = None
    # high-risk writes: one-time SMS code before executing (needs requires_confirmation)
    verify_otp: VerifyOtp | None = None
    # external_query: parameterised read-only query on a data source
    params: list[QueryParam] | None = Field(None, max_length=10)
    query: str | None = Field(None, max_length=4000, description="postgres: SELECT with :param placeholders")
    path: str | None = Field(None, max_length=500, description="rest: path with {param} placeholders, appended to the base URL")
    result_path: str | None = Field(None, max_length=200, description="rest: dotted path to the list/object to return")
    max_rows: int = Field(20, ge=1, le=50)


class ActionCreate(BaseModel):
    name: str = Field(pattern=NAME)
    type: ActionType
    description: str = Field(min_length=10, max_length=1000, description="Written for the LLM: when to use it")
    entity_id: UUID | None = None
    data_source_id: UUID | None = None
    config: ActionConfig = Field(default_factory=ActionConfig)
    requires_confirmation: bool | None = None  # default: true for writes
    enabled: bool = True

    @model_validator(mode="after")
    def _target(self):
        if self.type == "external_query":
            if self.data_source_id is None or self.entity_id is not None:
                raise ValueError("external_query needs data_source_id and no entity_id")
        elif self.entity_id is None:
            raise ValueError("entity_id is required")
        return self


class ActionUpdate(BaseModel):
    description: str | None = Field(None, min_length=10, max_length=1000)
    config: ActionConfig | None = None
    requires_confirmation: bool | None = None
    enabled: bool | None = None


class ActionOut(ORM):
    id: UUID
    bot_id: UUID
    name: str
    type: str
    description: str
    entity_id: UUID | None
    data_source_id: UUID | None = None
    config: dict
    requires_confirmation: bool
    enabled: bool


class ActionTestIn(BaseModel):
    args: dict = Field(default_factory=dict)
    dry_run: bool = True  # true: run checks and roll back; false: really write
