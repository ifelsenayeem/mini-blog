"""What a sender may post, and the rules a record must pass to be stored."""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

IST = timezone(timedelta(hours=5, minutes=30))
MAX_TONNES = 150   # no truck weighs this much, so a larger "t" value is really kg (and the reverse)

Weight = Annotated[Decimal, Field(ge=0)] | None
Text = Annotated[str, Field(max_length=200)] | None


class Weighment(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)

    sr_no: int = Field(ge=1, le=999_999_999)
    record_type: Literal["PENDING", "REGULAR", "MISC", "CANCELED"]
    vehicle_no: str = Field(min_length=1, max_length=20)
    weight_unit: Literal["t", "kg"]
    gross_weight: Weight = None
    tare_weight: Weight = None
    net_weight: Weight = None
    in_time: datetime
    out_time: datetime | None = None
    product: Text = None
    customer: Text = None
    payment: Literal["CASH", "CREDIT"] | None = None
    amount: Decimal | None = Field(None, ge=0, lt=10**10 - 1)
    transporter: Text = None
    destination: Text = None
    dc_no: Text = None
    permit_no: Text = None
    extra: dict[str, Any] = {}

    # ---- tidy the input
    @model_validator(mode="before")
    @classmethod
    def blanks_are_null(cls, data):
        if isinstance(data, dict):
            return {k: None if isinstance(v, str) and not v.strip() else v for k, v in data.items()}
        return data

    @field_validator("record_type", "payment", mode="before")
    @classmethod
    def upper_case(cls, v):
        v = v.strip().upper() if isinstance(v, str) else v
        return "CANCELED" if v == "CANCELLED" else v

    @field_validator("dc_no", "permit_no", mode="before")
    @classmethod
    def number_to_text(cls, v):
        return str(v) if type(v) is int else v

    @field_validator("vehicle_no")
    @classmethod
    def letters_and_digits(cls, v):
        v = re.sub(r"[^A-Z0-9]", "", v.upper())
        if not v:
            raise ValueError("has no letters or digits")
        return v

    @field_validator("in_time", "out_time", mode="before")
    @classmethod
    def indian_time(cls, v):
        if v is None:
            return v
        if not isinstance(v, str) or not re.match(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d", v):
            raise ValueError("must look like 2026-11-30T23:21:39")
        t = datetime.fromisoformat(v)
        if t.tzinfo:
            t = t.astimezone(IST)
        return t.replace(tzinfo=None, microsecond=0)

    # ---- check it makes sense
    @model_validator(mode="after")
    def check_weights(self):
        for name in ("gross_weight", "tare_weight", "net_weight"):
            w = getattr(self, name)
            if not w:
                continue
            if self.weight_unit == "t" and w > MAX_TONNES:
                raise ValueError(f"{name} {w} is too large for tonnes; is weight_unit really kg?")
            if self.weight_unit == "kg" and w <= MAX_TONNES and name != "net_weight":
                raise ValueError(f"{name} {w} is too small for kg; is weight_unit really t?")
            if self.weight_unit == "kg" and w > MAX_TONNES * 1000:
                raise ValueError(f"{name} {w} kg is more than any truck weighs")
        return self

    @model_validator(mode="after")
    def check_complete(self):
        if self.record_type in ("REGULAR", "MISC"):
            missing = [f for f in ("gross_weight", "tare_weight", "net_weight", "out_time") if getattr(self, f) is None]
            if missing:
                raise ValueError(f"{self.record_type} needs {', '.join(missing)}")
        if self.record_type == "PENDING" and self.gross_weight is None and self.tare_weight is None:
            raise ValueError("PENDING needs gross_weight or tare_weight")
        if self.out_time and self.out_time < self.in_time:
            raise ValueError("out_time is before in_time")
        return self

    @property
    def id(self) -> str:
        """SR NO + date, because the SR NO counter may restart."""
        return f"{self.sr_no}-{self.in_time:%Y%m%d}"

    def columns(self) -> dict:
        """Database columns for the fields that were sent."""
        row = self.model_dump(exclude_unset=True, exclude={"weight_unit", "extra", *(self.model_extra or {})})
        for name in ("gross", "tare", "net"):
            if f"{name}_weight" in row:
                w = row.pop(f"{name}_weight")
                row[f"{name}_kg"] = None if w is None else round(w * 1000 if self.weight_unit == "t" else w)
        if row.get("amount") is not None:
            row["amount"] = round(row["amount"], 2)
        return row
