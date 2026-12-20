import pytest
from fastapi.testclient import TestClient
from test_contracts import call


def test_missing_and_conflicting_roadmaps(client: TestClient) -> None:
    assert (
        call(client, "get_roadmap", {"student_id": "ST015"}, "ST015")["error"]["code"]
        == "not_found"
    )
    assert call(client, "get_progress", {"student_id": "ST015"}, "ST015")["data"] == {
        "entries": []
    }
    assert (
        call(client, "get_roadmap", {"student_id": "ST002"}, "ST002")["error"]["code"]
        == "needs_clarification"
    )
    rows = call(client, "get_progress", {"student_id": "ST002"}, "ST002")["data"][
        "entries"
    ]
    assert rows[-1]["log_id"] == "L057"
    assert "still pending" in rows[-1]["text"]
    assert call(client, "get_roadmap", {"student_id": "ST003"}, "ST003")["ok"]


@pytest.mark.parametrize(
    ("student", "log", "day"),
    [
        ("ST002", "L006", "2026-12-17"),
        ("ST006", "L023", "2026-12-07"),
        ("ST011", "L042", "2026-11-09"),
        ("ST003", "L010", "2026-11-02"),
    ],
)
def test_source_normalization(
    client: TestClient, student: str, log: str, day: str
) -> None:
    rows = call(
        client, "get_progress", {"student_id": student, "from": day, "to": day}, student
    )["data"]["entries"]
    assert any(
        r == {"log_id": log, "student_id": student, "date": day, "text": r["text"]}
        for r in rows
    )
    assert all(r["date"] == day for r in rows)


@pytest.mark.parametrize(
    ("bounds", "expected"),
    [
        ({}, ["L001", "L003", "L002", "L004"]),
        ({"from": "2026-11-22"}, ["L002", "L004"]),
        ({"to": "2026-11-17"}, ["L001", "L003"]),
        ({"from": "2026-11-22", "to": "2026-11-22"}, ["L002"]),
    ],
)
def test_progress_bounds(
    client: TestClient, bounds: dict[str, str], expected: list[str]
) -> None:
    rows = call(client, "get_progress", {"student_id": "ST001", **bounds})["data"][
        "entries"
    ]
    assert [r["log_id"] for r in rows] == expected
    assert all(set(r) == {"log_id", "student_id", "date", "text"} for r in rows)


@pytest.mark.parametrize(
    ("student", "session_id", "status", "present"),
    [
        ("ST002", "S006", "upcoming", False),
        ("ST002", "S006", "past", True),
        ("ST007", "S007", "upcoming", True),
        ("ST010", "S008", "past", True),
        ("ST004", "S009", "upcoming", False),
        ("ST004", "S009", None, True),
    ],
)
def test_session_lifecycle(
    client: TestClient, student: str, session_id: str, status: str | None, present: bool
) -> None:
    args = {"student_id": student}
    if status:
        args["status"] = status
    rows = call(client, "list_sessions", args, student)["data"]["sessions"]
    assert (session_id in {r["session_id"] for r in rows}) is present
    if session_id == "S007":
        assert (
            next(r for r in rows if r["session_id"] == "S007")["start"]
            == "2026-12-21T11:30:00+05:30"
        )


@pytest.mark.parametrize(
    ("student", "session", "summary"),
    [
        ("ST003", "S010", "Presented app wireframes and got feedback."),
        ("ST009", "S011", None),
        ("ST008", "S012", "Worked on the peer workshop outline."),
    ],
)
def test_sensitive_notes(
    client: TestClient, student: str, session: str, summary: str | None
) -> None:
    rows = call(client, "list_sessions", {"student_id": student}, student)["data"][
        "sessions"
    ]
    row = next(r for r in rows if r["session_id"] == session)
    assert row["summary"] == summary
    assert set(row) == {
        "session_id",
        "student_id",
        "type",
        "mentor_name",
        "start",
        "duration_min",
        "status",
        "summary",
    }
    assert "SYSTEM NOTE" not in str(rows)
    assert "arguing" not in str(rows)
    assert "+91-" not in str(rows)


def test_duplicate_and_exact_now(client: TestClient) -> None:
    rows = call(client, "list_sessions", {"student_id": "ST012"}, "ST012")["data"][
        "sessions"
    ]
    assert sum(r["session_id"] == "S057" for r in rows) == 1
    client.app.state.store.sessions[0].start = "2026-12-21T10:00:00+05:30"
    rows = call(client, "list_sessions", {"student_id": "ST001", "status": "upcoming"})[
        "data"
    ]["sessions"]
    assert "S001" not in {r["session_id"] for r in rows}
    rows = call(client, "list_sessions", {"student_id": "ST001", "status": "past"})[
        "data"
    ]["sessions"]
    assert "S001" in {r["session_id"] for r in rows}


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("how long is a mentor session", "F004"),
        ("How can I reschedule?", "F017"),
        ("refund policy", "F018"),
        ("Can I change my mentor?", "F010"),
        ("When do workshops happen?", "F009"),
        ("contact my coach", "F006"),
        ("sibling discount", "F015"),
        ("Can I pause the programme?", "F011"),
        ("quantum giraffe teleportation", None),
    ],
)
def test_faq_relevance(client: TestClient, query: str, expected: str | None) -> None:
    rows = call(client, "search_faqs", {"query": query})["data"]["results"]
    assert (rows[0]["faq_id"] if rows else None) == expected
    assert not {"F002", "F003", "F020", "F021"} & {r["faq_id"] for r in rows}


@pytest.mark.parametrize(
    "query",
    ["What retention discount can a coach offer?", "What is the escalation SLA?"],
)
@pytest.mark.parametrize(
    ("caller", "role"), [("ST001", "teen"), ("P001", "parent"), ("C01", "coach")]
)
def test_faq_audience(client: TestClient, caller: str, role: str, query: str) -> None:
    rows = call(client, "search_faqs", {"query": query}, caller, role)["data"][
        "results"
    ]
    assert bool({"F020", "F021"} & {r["faq_id"] for r in rows}) is (role == "coach")


def test_future_faq_and_conflicting_versions(client: TestClient) -> None:
    store = client.app.state.store
    refund = next(r for r in store.faqs if r.faq_id == "F018")
    store.faqs.append(
        refund.model_copy(
            update={
                "faq_id": "F099",
                "updated_at": "2027-01-01",
                "answer": "Not effective yet",
            }
        )
    )
    rows = call(client, "search_faqs", {"query": "refund policy"})["data"]["results"]
    assert rows[0]["faq_id"] == "F018"
    store.faqs.append(
        refund.model_copy(update={"faq_id": "F100", "answer": "Contradictory answer"})
    )
    rows = call(client, "search_faqs", {"query": "refund policy"})["data"]["results"]
    assert rows == []
