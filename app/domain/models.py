"""Request and design models: the shapes in openapi.yaml, plus the validation rules that give 422.

These are plain Pydantic models with no database access, so they can be unit tested on their own.
"""
from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.casting import DATE_FORMATS


class Meaning(str, Enum):
    student_id = "student_id"
    student_name = "student_name"
    class_ = "class"
    section = "section"
    date_of_birth = "date_of_birth"
    admission_date = "admission_date"
    house = "house"
    class_teacher = "class_teacher"
    room = "room"
    class_strength = "class_strength"
    date = "date"
    attendance_status = "attendance_status"
    subject = "subject"
    exam = "exam"
    exam_date = "exam_date"
    marks = "marks"
    max_marks = "max_marks"
    remarks = "remarks"
    other = "other"


class ColumnType(str, Enum):
    text = "text"
    integer = "integer"
    decimal = "decimal"
    date = "date"
    boolean = "boolean"


class Column(BaseModel):
    """One column of a table design. `source_name` is the key in the raw row's JSON."""

    model_config = ConfigDict(extra="ignore", use_enum_values=True)

    source_name: str = Field(min_length=1, max_length=200)
    meaning: Meaning
    type: ColumnType
    format: str | None = None
    can_be_empty: bool
    part_of_id: bool
    empty_values: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _date_needs_format(self) -> "Column":
        if self.type == ColumnType.date.value:
            if not self.format:
                raise ValueError(f"column '{self.source_name}' is a date but has no format")
            if self.format not in DATE_FORMATS:
                raise ValueError(
                    f"column '{self.source_name}' has unknown date format '{self.format}'; "
                    f"use one of {', '.join(DATE_FORMATS)}"
                )
        return self


def check_unique_columns(columns: list[Column]) -> None:
    """Two columns may not share a source_name or a meaning."""
    seen_names: set[str] = set()
    seen_meanings: set[str] = set()
    for c in columns:
        if c.source_name in seen_names:
            raise ValueError(f"two columns share the source_name '{c.source_name}'")
        if c.meaning in seen_meanings:
            raise ValueError(f"two columns share the meaning '{c.meaning}'")
        seen_names.add(c.source_name)
        seen_meanings.add(c.meaning)


class Suggestion(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tenant_id: str | None = None
    dataset: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    columns: list[Column] = Field(min_length=1)

    @field_validator("columns")
    @classmethod
    def _unique(cls, columns: list[Column]) -> list[Column]:
        check_unique_columns(columns)
        return columns


class ColumnOverride(BaseModel):
    """Fields a person may change when approving. Only the fields given are changed."""

    model_config = ConfigDict(extra="ignore", use_enum_values=True)

    source_name: str
    meaning: Meaning | None = None
    type: ColumnType | None = None
    format: str | None = None
    can_be_empty: bool | None = None
    part_of_id: bool | None = None
    empty_values: list[str] | None = None


class Approval(BaseModel):
    model_config = ConfigDict(extra="ignore")

    approved_by: str | None = None
    columns: list[ColumnOverride] = Field(default_factory=list)


class JoinSide(BaseModel):
    model_config = ConfigDict(extra="ignore", use_enum_values=True)

    dataset: str
    column: Meaning
    version: int | None = None


class JoinRequest(BaseModel):
    left: JoinSide
    right: JoinSide


class BuildRequest(BaseModel):
    version: int


def merge_overrides(columns: list[Column], overrides: list[ColumnOverride]) -> list[Column]:
    """Apply a person's overrides by source_name. Raises ValueError for an unknown column."""
    by_name: dict[str, dict[str, Any]] = {c.source_name: c.model_dump() for c in columns}
    for o in overrides:
        if o.source_name not in by_name:
            raise ValueError(f"approval changes column '{o.source_name}', which is not in the suggestion")
        changes = o.model_dump(exclude_unset=True, exclude={"source_name"})
        by_name[o.source_name].update(changes)
    merged = [Column.model_validate(by_name[c.source_name]) for c in columns]
    check_unique_columns(merged)
    return merged


def column_to_dict(c: Column) -> dict[str, Any]:
    """The JSON form of a column, as stored in a version and returned by the API."""
    d: dict[str, Any] = {
        "source_name": c.source_name,
        "meaning": c.meaning,
        "type": c.type,
        "can_be_empty": c.can_be_empty,
        "part_of_id": c.part_of_id,
        "empty_values": list(c.empty_values),
    }
    if c.format is not None:
        d["format"] = c.format
    if c.confidence is not None:
        d["confidence"] = c.confidence
    return d
