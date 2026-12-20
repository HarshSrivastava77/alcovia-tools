from app.errors import ToolError
from app.models import Envelope, Student
from app.store import Store


def scope(store: Store, caller: Envelope) -> set[str]:
    identifier = caller.caller_id
    if caller.role == "teen" and identifier in store.students:
        return {identifier}
    if caller.role == "parent" and identifier in store.parents:
        parent = store.parents[identifier]
        return {
            s.student_id
            for s in store.students.values()
            if s.student_id in parent.student_ids and identifier in s.parent_ids
        }
    if caller.role == "coach" and identifier in store.coaches:
        coach = store.coaches[identifier]
        return {
            s.student_id
            for s in store.students.values()
            if s.student_id in coach.student_ids and s.coach_id == identifier
        }
    raise ToolError("forbidden", "Caller identity does not match the supplied role.")


def authorize(store: Store, allowed: set[str], student_id: str) -> Student:
    if student_id not in allowed:
        raise ToolError("forbidden", "You cannot access this student.")
    return store.students[student_id]
