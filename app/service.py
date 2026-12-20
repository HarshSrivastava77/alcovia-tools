import re
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import uuid4

from app.errors import ToolError
from app.models import (
    FAQ,
    Action,
    Envelope,
    EscalateArgs,
    FAQArgs,
    FAQView,
    Feedback,
    FeedbackArgs,
    ListArgs,
    MoveArgs,
    Progress,
    ProgressArgs,
    Session,
    SessionArgs,
    SessionView,
    StudentArgs,
    StudentView,
    Task,
)
from app.permissions import authorize, scope
from app.registry import TOOLS
from app.store import Store


def normalize(value: str) -> str:
    return " ".join(value.casefold().split())


def source_date(value: str) -> date:
    return (
        datetime.strptime(value, "%d/%m/%Y").date()
        if "/" in value
        else date.fromisoformat(value)
    )


STOP = set(
    "a an the is are do does how can i my me what when where there it to of for in on be get with and programme".split()
)
SYNONYMS = {
    "rescheduling": "reschedule",
    "move": "reschedule",
    "moving": "reschedule",
    "sessions": "session",
    "workshops": "workshop",
    "happen": "held",
    "happens": "held",
    "happening": "held",
    "paused": "pause",
    "pausing": "pause",
    "long": "duration",
    "length": "duration",
    "contacting": "contact",
    "mentors": "mentor",
}


def tokens(value: str) -> set[str]:
    return {
        SYNONYMS.get(word, word)
        for word in re.findall(r"[a-z0-9]+", normalize(value))
        if word not in STOP
    }


class Service:
    def __init__(self, store: Store) -> None:
        self.store = store

    def execute(self, tool: str, caller: Envelope) -> dict[str, Any]:
        if tool not in TOOLS:
            raise ToolError(
                "not_found", "Unknown tool. Use GET /tools to discover available tools."
            )
        model, _ = TOOLS[tool]
        args = model.model_validate(caller.args)
        with self.store.lock:
            allowed = scope(self.store, caller)
            if isinstance(args, StudentArgs):
                authorize(self.store, allowed, args.student_id)
            return getattr(self, tool)(args, caller, allowed)

    def list_students(
        self, args: ListArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        students = [
            s
            for key, s in sorted(self.store.students.items())
            if key in allowed
            and (args.name is None or normalize(args.name) in normalize(s.name))
        ]
        return {
            "students": [
                StudentView.model_validate(s.model_dump()).model_dump()
                for s in students
            ]
        }

    def progress_rows(self, student_id: str) -> list[Progress]:
        result = []
        for row in self.store.progress:
            matches = [
                key
                for key in self.store.students
                if key.casefold() == row.student_id.casefold()
            ]
            if matches == [student_id]:
                result.append(
                    row.model_copy(
                        update={
                            "student_id": student_id,
                            "date": source_date(row.date).isoformat(),
                        }
                    )
                )
        return sorted(result, key=lambda r: (r.date, r.log_id))

    def get_roadmap(
        self, args: StudentArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        rows = [r for r in self.store.roadmaps if r.student_id == args.student_id]
        if not rows:
            raise ToolError(
                "not_found", "No roadmap is available. Ask the assigned coach."
            )
        if len(rows) != 1:
            raise ToolError(
                "needs_clarification",
                "Roadmap records conflict. Ask the assigned coach.",
            )
        roadmap = rows[0]
        for goal in roadmap.goals:
            for milestone in goal.milestones:
                for log in self.progress_rows(args.student_id):
                    if (
                        milestone.status == "done"
                        and log.date > roadmap.updated_at
                        and normalize(milestone.title) in normalize(log.text)
                        and re.search(
                            r"\b(still pending|not submitted|not completed|not done)\b",
                            normalize(log.text),
                        )
                    ):
                        raise ToolError(
                            "needs_clarification",
                            "Roadmap and newer progress evidence conflict. Ask the assigned coach.",
                        )
        return roadmap.model_dump()

    def safe_session(self, row: Session) -> dict[str, Any]:
        return SessionView(
            session_id=row.session_id,
            student_id=row.student_id,
            type=row.type,
            mentor_name=row.mentor_name,
            start=self.store.instant(row.start).isoformat(),
            duration_min=row.duration_min,
            status=row.status,
            summary=row.summary_for_family
            if row.summary_for_family and row.summary_for_family.strip()
            else None,
        ).model_dump()

    def unique_sessions(self, allowed: set[str]) -> list[Session]:
        groups: dict[str, list[Session]] = {}
        for row in self.store.sessions:
            groups.setdefault(row.session_id, [])
            if row not in groups[row.session_id]:
                groups[row.session_id].append(row)
        result = []
        for rows in groups.values():
            if any(r.student_id in allowed for r in rows):
                if not all(r.student_id in allowed for r in rows):
                    raise ToolError("forbidden", "You cannot access this session.")
                if len(rows) != 1:
                    raise ToolError(
                        "needs_clarification",
                        "Session records conflict. Ask the assigned coach.",
                    )
                result.append(rows[0])
        return result

    def list_sessions(
        self, args: SessionArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        rows = self.unique_sessions({args.student_id})
        if args.status == "upcoming":
            rows = [
                r
                for r in rows
                if r.status == "scheduled"
                and self.store.instant(r.start) > self.store.now
            ]
        elif args.status == "past":
            rows = [
                r
                for r in rows
                if r.status != "cancelled"
                and self.store.instant(r.start) <= self.store.now
            ]
        return {
            "sessions": [
                self.safe_session(r)
                for r in sorted(
                    rows, key=lambda r: (self.store.instant(r.start), r.session_id)
                )
            ]
        }

    def get_progress(
        self, args: ProgressArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        if args.from_date and args.to and args.from_date > args.to:
            raise ToolError("invalid_request", "The from date must be on or before to.")
        return {
            "entries": [
                r.model_dump()
                for r in self.progress_rows(args.student_id)
                if (not args.from_date or r.date >= args.from_date)
                and (not args.to or r.date <= args.to)
            ]
        }

    def current_faqs(self, role: str) -> list[FAQ]:
        groups: dict[str, list[FAQ]] = {}
        for row in self.store.faqs:
            if row.audience not in ("all", role) and not (
                row.audience == "internal" and role == "coach"
            ):
                continue
            if source_date(row.updated_at) <= self.store.now.date():
                key = " ".join(re.findall(r"\w+", normalize(row.question)))
                groups.setdefault(key, []).append(row)
        result = []
        for rows in groups.values():
            latest = max(r.updated_at for r in rows)
            winners = [r for r in rows if r.updated_at == latest]
            if len({r.answer for r in winners}) == 1:
                result.append(sorted(winners, key=lambda r: r.faq_id)[0])
        return result

    def search_faqs(
        self, args: FAQArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        query = tokens(args.query)
        if not query:
            raise ToolError("invalid_request", "Provide meaningful FAQ keywords.")
        ranked = []
        for row in self.current_faqs(caller.role):
            words = tokens(row.question)
            overlap = len(query & words)
            if overlap:
                score = overlap / len(query) + overlap / len(words)
                if tokens(args.query) == words:
                    score += 10
                if overlap / len(query) >= 0.5:
                    ranked.append((score, row))
        ranked.sort(key=lambda item: (-item[0], item[1].faq_id))
        return {
            "results": [
                FAQView.model_validate(r.model_dump()).model_dump() for _, r in ranked
            ]
        }

    def record(
        self, tool: str, caller: Envelope, student_id: str, **values: Any
    ) -> None:
        action = Action(
            action_id=uuid4().hex,
            tool=tool,
            caller_id=caller.caller_id,
            role=caller.role,
            timestamp=self.store.now.isoformat(),
            student_id=student_id,
            **values,
        )
        self.store.commit(action)

    def reschedule_session(
        self, args: MoveArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        rows = [s for s in self.store.sessions if s.session_id == args.session_id]
        if not rows or any(s.student_id not in allowed for s in rows):
            raise ToolError("forbidden", "You cannot access this session.")
        if any(s != rows[0] for s in rows):
            raise ToolError(
                "needs_clarification",
                "Session records conflict. Ask the assigned coach.",
            )
        row = rows[0]
        student = authorize(self.store, allowed, row.student_id)
        old, new, now = (
            self.store.instant(row.start),
            self.store.instant(args.new_datetime),
            self.store.now,
        )
        if row.status != "scheduled" or old <= now or student.status != "active":
            raise ToolError(
                "invalid_request",
                "Only future scheduled sessions for active students can be moved.",
            )
        if new == old or new <= now:
            raise ToolError("invalid_request", "Choose a different future time.")
        policy = next(
            (
                r
                for r in self.current_faqs("teen")
                if normalize(r.question) == "how do i reschedule a session?"
            ),
            None,
        )
        notice = re.search(r"at least (\d+) hours", policy.answer) if policy else None
        quota = (
            re.search(r"up to (\d+) sessions a month", policy.answer)
            if policy
            else None
        )
        if notice is None or quota is None:
            raise ToolError(
                "needs_clarification",
                "Scheduling policy is unavailable. Ask the coach.",
            )
        minimum = timedelta(hours=int(notice[1]))
        if old - now < minimum or new - now < minimum:
            raise ToolError(
                "invalid_request",
                "Insufficient rescheduling notice. Choose a later eligible session and time.",
            )
        count = sum(
            a.tool == "reschedule_session"
            and a.student_id == row.student_id
            and self.store.instant(a.timestamp).strftime("%Y-%m")
            == now.strftime("%Y-%m")
            for a in self.store.actions
        )
        if count >= int(quota[1]):
            raise ToolError(
                "invalid_request", "Monthly rescheduling allowance exhausted."
            )
        end = new + timedelta(minutes=row.duration_min)
        # The source closure spans the year boundary; test the whole appointment interval.
        for year in range(new.year - 1, end.year + 1):
            start_break = datetime.combine(date(year, 12, 30), time(), self.store.zone)
            end_break = datetime.combine(date(year + 1, 1, 4), time(), self.store.zone)
            if new < end_break and end > start_break:
                raise ToolError(
                    "invalid_request",
                    "No sessions during the winter closure, 30 December through 3 January.",
                )
        for other in self.store.sessions:
            if other.session_id == row.session_id or other.status != "scheduled":
                continue
            if other.student_id == row.student_id or other.mentor_id == row.mentor_id:
                begin = self.store.instant(other.start)
                if new < begin + timedelta(minutes=other.duration_min) and end > begin:
                    raise ToolError(
                        "invalid_request",
                        "The student or mentor is unavailable at that time. Choose another slot.",
                    )
        updated = row.model_copy(update={"start": new.isoformat()})
        response = {"session": self.safe_session(updated)}
        self.record(
            "reschedule_session",
            caller,
            row.student_id,
            session_id=row.session_id,
            old_datetime=row.start,
            new_datetime=new.isoformat(),
        )
        return response

    def escalate_to_coach(
        self, args: EscalateArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        student = self.store.students[args.student_id]
        coach = self.store.coaches.get(student.coach_id)
        if coach is None or student.student_id not in coach.student_ids:
            raise ToolError(
                "needs_clarification",
                "Coach assignment needs clarification. Contact programme support.",
            )
        task = Task(
            task_id="T-" + uuid4().hex,
            student_id=student.student_id,
            coach_id=coach.coach_id,
            reason=args.reason,
        )
        self.record(
            "escalate_to_coach",
            caller,
            args.student_id,
            task=task,
            summary=args.summary,
        )
        return {"task": task.model_dump()}

    def log_feedback(
        self, args: FeedbackArgs, caller: Envelope, allowed: set[str]
    ) -> dict[str, Any]:
        feedback = Feedback(feedback_id="FB-" + uuid4().hex, student_id=args.student_id)
        self.record(
            "log_feedback", caller, args.student_id, feedback=feedback, text=args.text
        )
        return {"feedback": feedback.model_dump()}
