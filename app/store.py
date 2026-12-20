import os
from datetime import datetime
from pathlib import Path
from threading import RLock
from typing import TypeVar
from zoneinfo import ZoneInfo

from pydantic import BaseModel, TypeAdapter

from app.config import ROOT
from app.errors import ToolError
from app.models import (
    FAQ,
    Action,
    Coach,
    Meta,
    Parent,
    Progress,
    Roadmap,
    Session,
    Student,
)

M = TypeVar("M", bound=BaseModel)


def read_rows(name: str, model: type[M]) -> list[M]:
    return TypeAdapter(list[model]).validate_json(
        (ROOT / "data" / f"{name}.json").read_bytes()
    )


def unique_index(rows: list[M], key: str) -> dict[str, M]:
    result: dict[str, M] = {}
    for row in rows:
        identifier = getattr(row, key)
        if identifier in result:
            raise ValueError(f"Duplicate identity in {key}.")
        result[identifier] = row
    return result


class Store:
    def __init__(self, log_path: Path) -> None:
        self.lock = RLock()
        self.log_path = log_path
        self.students = unique_index(read_rows("students", Student), "student_id")
        self.parents = unique_index(read_rows("parents", Parent), "parent_id")
        self.coaches = unique_index(read_rows("coaches", Coach), "coach_id")
        self.roadmaps = read_rows("roadmaps", Roadmap)
        self.progress = read_rows("progress_logs", Progress)
        self.faqs = read_rows("faqs", FAQ)
        meta = Meta.model_validate_json((ROOT / "data/meta.json").read_bytes())
        self.zone = ZoneInfo(meta.timezone)
        self.now = self.instant(meta.now)
        self.original_sessions = read_rows("sessions", Session)
        self.sessions = [s.model_copy(deep=True) for s in self.original_sessions]
        self.actions: list[Action] = []
        if log_path.exists():
            for line in log_path.read_text(encoding="utf-8").splitlines():
                self.apply(Action.model_validate_json(line))

    def instant(self, value: str) -> datetime:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError("Timezone required.")
        return parsed.astimezone(self.zone)

    def apply(self, action: Action) -> None:
        if action.tool == "reschedule_session":
            for session in self.sessions:
                if session.session_id == action.session_id:
                    session.start = str(action.new_datetime)
        self.actions.append(action)

    def commit(self, action: Action) -> None:
        # Replace the complete journal atomically so a failed write cannot leave a partial line.
        payload = "".join(
            a.model_dump_json(exclude_none=True) + "\n" for a in [*self.actions, action]
        )
        self.write_journal(payload)
        self.apply(action)

    def write_journal(self, payload: str) -> None:
        temporary = self.log_path.with_suffix(".jsonl.tmp")
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.log_path)
        except OSError as exc:
            raise ToolError(
                "invalid_request", "Action could not be recorded. Retry later."
            ) from exc

    def reset(self) -> None:
        with self.lock:
            restored = [s.model_copy(deep=True) for s in self.original_sessions]
            self.write_journal("")
            self.sessions = restored
            self.actions = []
