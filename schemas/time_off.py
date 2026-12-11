import re
from datetime import date, time

from pydantic import EmailStr, field_validator
from sqlmodel import SQLModel

from models.time_off import AbsenceTypeEnum, RequestStatusEnum, TimeUnitEnum


class TimeOffRequestCreate(SQLModel):
    employee_id: int | None = None
    absence_type: AbsenceTypeEnum
    time_unit: TimeUnitEnum
    start_date: date
    end_date: date
    start_time: time | None = None
    end_time: time | None = None
    reason: str | None = None


class TimeOffRequestUpdate(SQLModel):
    absence_type: AbsenceTypeEnum | None = None
    time_unit: TimeUnitEnum | None = None
    start_date: date | None = None
    end_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    reason: str | None = None


class TimeOffRequestRead(SQLModel):
    request_id: int
    employee_id: int
    absence_type: AbsenceTypeEnum
    status: RequestStatusEnum
    time_unit: TimeUnitEnum
    start_date: str
    end_date: str
    start_time: str | None = None
    end_time: str | None = None
    total_hours: str | None = None
    total_days: str
    reason: str | None = None
    reviewed_by: int | None = None
    reviewed_at: str | None = None
    review_notes: str | None = None
    created_at: str
    updated_at: str

    @classmethod
    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def append_z_to_time(cls, v: str | None) -> str | None:
        if v and isinstance(v, str) and not v.endswith("Z"):
            return f"{v}Z"
        return v

    @classmethod
    @field_validator("reviewed_at", "created_at", "updated_at", mode="before")
    @classmethod
    def format_datetime_utc(cls, v: str | None) -> str | None:
        if v and isinstance(v, str):
            if len(v) == 19 and v[10] == " ":
                return v.replace(" ", "T") + "Z"
            if not v.endswith("Z"):
                return f"{v}Z"
        return v

    class Config:
        from_attributes = True


class TimeOffRequestListRead(TimeOffRequestRead):
    employee_name: str
    department: str | None = None


class RequestReview(SQLModel):
    review_notes: str | None = None


class TimeOffBalanceRead(SQLModel):
    balance_id: int
    employee_id: int
    absence_type: AbsenceTypeEnum
    year: int
    entitled_days: str
    used_days: str
    pending_days: str
    carryover_days: str

    class Config:
        from_attributes = True


class HolidayRead(SQLModel):
    holiday_id: int
    name: str
    date: str
    year: int
    country_id: int | None = None
    country_name: str | None = None
    icon: str | None = None
    color: str | None = None

    class Config:
        from_attributes = True


class HolidayWrite(SQLModel):
    """Create/update payload; the year is derived from the date."""

    name: str
    date: date
    country_id: int | None = None
    icon: str | None = None
    color: str | None = None

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 100:
            raise ValueError("Name is required and must be at most 100 characters")
        return value

    @field_validator("icon")
    @classmethod
    def _check_icon(cls, value: str | None) -> str | None:
        """A Material Icons ligature (lowercase, digits, underscores); blank means automatic."""
        if value is None or not value.strip():
            return None
        value = value.strip()
        if not re.fullmatch(r"[a-z0-9_]{1,50}", value):
            raise ValueError("Icon must be a Material Icons name such as 'celebration'")
        return value

    @field_validator("color")
    @classmethod
    def _check_color(cls, value: str | None) -> str | None:
        """A #rrggbb color, stored lowercase; blank means automatic."""
        if value is None or not value.strip():
            return None
        value = value.strip().lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", value):
            raise ValueError("Color must be a hex color such as '#2e9e5b'")
        return value


class DepartmentRead(SQLModel):
    department_id: int
    name: str
    code: str | None = None

    class Config:
        from_attributes = True


class CalendarEvent(SQLModel):
    id: str
    type: str
    title: str
    start_date: str
    end_date: str
    status: RequestStatusEnum | None = None
    time_unit: TimeUnitEnum | None = None
    employee_id: int | None = None
    start_time: str | None = None
    end_time: str | None = None
    country_id: int | None = None
    icon: str | None = None

    @classmethod
    @field_validator("start_time", "end_time", mode="before")
    @classmethod
    def append_z_to_time(cls, v: str | None) -> str | None:
        if v and isinstance(v, str) and not v.endswith("Z"):
            return f"{v}Z"
        return v


class StatusSummary(SQLModel):
    pending: int = 0
    approved: int = 0
    rejected: int = 0
    cancelled: int = 0


class AbsenceTotals(SQLModel):
    vacation: float = 0
    personal: float = 0
    sick: float = 0


class BalanceTotals(SQLModel):
    entitled: float = 0
    used: float = 0
    pending: float = 0
    carryover: float = 0


class ReportSummary(SQLModel):
    total_requests: int
    status: StatusSummary
    totals_by_absence: AbsenceTotals
    balances: dict[str, BalanceTotals]


class TimeOffSettingsRead(SQLModel):
    allow_weekends: bool


class TimeOffSettingsUpdate(SQLModel):
    allow_weekends: bool


class NotificationRecipientRead(SQLModel):
    recipient_id: int
    email: str
    country_id: int | None = None
    country_name: str | None = None
    on_submitted: bool
    on_approved: bool
    on_rejected: bool

    class Config:
        from_attributes = True


class NotificationRecipientWrite(SQLModel):
    """Create/update payload; country_id None means every country."""

    email: EmailStr
    country_id: int | None = None
    on_submitted: bool = True
    on_approved: bool = True
    on_rejected: bool = True
