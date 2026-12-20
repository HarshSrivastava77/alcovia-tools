import re
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Text = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)
]
Role = Literal["teen", "parent", "coach"]
Code = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Envelope(StrictModel):
    caller_id: Text
    role: Role
    args: dict[str, Any]


class StudentArgs(StrictModel):
    student_id: Text = Field(
        description="Exact student ID obtained from list_students."
    )


class ListArgs(StrictModel):
    name: Text | None = Field(
        default=None,
        description="Optional partial name; case and whitespace are normalized.",
    )


class SessionArgs(StudentArgs):
    status: Literal["upcoming", "past"] | None = Field(
        default=None, description="Omit for all sessions, including cancelled ones."
    )


class ProgressArgs(StudentArgs):
    from_date: str | None = Field(
        default=None,
        alias="from",
        description="Inclusive lower date, YYYY-MM-DD.",
        json_schema_extra={"format": "date"},
    )
    to: str | None = Field(
        default=None,
        description="Inclusive upper date, YYYY-MM-DD.",
        json_schema_extra={"format": "date"},
    )

    @field_validator("from_date", "to")
    @classmethod
    def valid_date(cls, value: str | None) -> str | None:
        if value is not None:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ValueError("Use YYYY-MM-DD.")
            date.fromisoformat(value)
        return value


class FAQArgs(StrictModel):
    query: Text = Field(
        description="A meaningful question or keywords about the programme."
    )


class MoveArgs(StrictModel):
    session_id: Text = Field(description="Exact session ID from list_sessions.")
    new_datetime: Text = Field(
        description="Future ISO 8601 datetime with explicit timezone offset or Z.",
        json_schema_extra={"format": "date-time"},
    )

    @field_validator("new_datetime")
    @classmethod
    def valid_datetime(cls, value: str) -> str:
        if "T" not in value or datetime.fromisoformat(value).tzinfo is None:
            raise ValueError("Include a timezone.")
        return value


class EscalateArgs(StudentArgs):
    reason: Text = Field(
        description="Short reason for involving the assigned coach, such as mentor_change."
    )
    summary: Text = Field(
        description="Factual summary to retain in the local coach task."
    )


class FeedbackArgs(StudentArgs):
    text: Text = Field(
        description="Feedback or complaint, including multiline text; retained locally."
    )


class Student(BaseModel):
    student_id: str
    name: str
    grade: int
    coach_id: str
    parent_ids: list[str]
    status: str


class Parent(BaseModel):
    parent_id: str
    student_ids: list[str]


class Coach(BaseModel):
    coach_id: str
    student_ids: list[str]


class Milestone(BaseModel):
    milestone_id: str
    title: str
    status: str
    due_date: str


class Goal(BaseModel):
    goal_id: str
    title: str
    milestones: list[Milestone]


class Roadmap(BaseModel):
    student_id: str
    updated_at: str
    goals: list[Goal]


class Session(BaseModel):
    session_id: str
    student_id: str
    mentor_id: str
    mentor_name: str
    type: str
    start: str
    duration_min: int
    status: str
    internal_note: str | None = Field(default=None, exclude=True, repr=False)
    summary_for_family: str | None = None


class Progress(BaseModel):
    log_id: str
    student_id: str
    date: str
    text: str


class FAQ(BaseModel):
    faq_id: str
    question: str
    answer: str
    updated_at: str
    audience: str


class Meta(BaseModel):
    now: str
    timezone: str


class StudentView(BaseModel):
    student_id: str
    name: str
    grade: int
    coach_id: str
    status: str


class SessionView(BaseModel):
    session_id: str
    student_id: str
    type: str
    mentor_name: str
    start: str
    duration_min: int
    status: str
    summary: str | None


class FAQView(BaseModel):
    faq_id: str
    question: str
    answer: str
    updated_at: str


class Task(BaseModel):
    task_id: str
    student_id: str
    coach_id: str
    reason: str


class Feedback(BaseModel):
    feedback_id: str
    student_id: str


class Action(BaseModel):
    action_id: str
    tool: Literal["reschedule_session", "escalate_to_coach", "log_feedback"]
    caller_id: str
    role: Role
    timestamp: str
    student_id: str
    session_id: str | None = None
    old_datetime: str | None = None
    new_datetime: str | None = None
    task: Task | None = None
    summary: str | None = None
    feedback: Feedback | None = None
    text: str | None = None


class ErrorDetail(BaseModel):
    code: Code
    message: str


class Failure(BaseModel):
    ok: Literal[False] = False
    error: ErrorDetail


class Success(BaseModel):
    ok: Literal[True] = True
    data: dict[str, Any]
