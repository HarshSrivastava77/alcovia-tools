import copy
import hashlib
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from app.config import ROOT

SAMPLES = json.loads((ROOT / "data/sample_calls.json").read_text(encoding="utf-8"))


def call(
    client: TestClient,
    tool: str,
    args: dict[str, Any],
    caller: str = "ST001",
    role: str = "teen",
) -> dict[str, Any]:
    return client.post(
        "/tools/" + tool, json={"caller_id": caller, "role": role, "args": args}
    ).json()


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["tool"] for s in SAMPLES])
def test_official_samples(client: TestClient, sample: dict[str, Any]) -> None:
    actual = client.post("/tools/" + sample["tool"], json=sample["request"]).json()
    expected = copy.deepcopy(sample["response"])
    if sample["tool"] == "search_faqs":
        assert actual["ok"]
        assert actual["data"]["results"][0] == expected["data"]["results"][0]
        assert not {"F002", "F003", "F020", "F021"} & {
            r["faq_id"] for r in actual["data"]["results"]
        }
        return
    for kind, key in [("task", "task_id"), ("feedback", "feedback_id")]:
        if kind in expected["data"]:
            identifier = actual["data"][kind][key]
            assert isinstance(identifier, str) and identifier
            expected["data"][kind][key] = identifier
            log = json.loads(client.app.state.store.log_path.read_text())
            assert log[kind][key] == identifier
    assert actual == expected


@pytest.mark.parametrize(
    ("caller", "role"), [("P007", "parent"), ("ST001", "teen"), ("C03", "coach")]
)
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("get_roadmap", {"student_id": "ST012"}),
        ("list_sessions", {"student_id": "ST012"}),
        ("get_progress", {"student_id": "ST012"}),
        (
            "reschedule_session",
            {"session_id": "S060", "new_datetime": "2026-12-28T10:00:00+05:30"},
        ),
        (
            "escalate_to_coach",
            {"student_id": "ST012", "reason": "support", "summary": "Please help"},
        ),
        ("log_feedback", {"student_id": "ST012", "text": "A complaint"}),
    ],
)
def test_forbidden_scope(
    client: TestClient, caller: str, role: str, tool: str, args: dict[str, Any]
) -> None:
    before = copy.deepcopy(client.app.state.store.sessions)
    result = call(client, tool, args, caller, role)
    assert result["error"]["code"] == "forbidden"
    assert client.app.state.store.sessions == before
    assert client.app.state.store.actions == []
    assert not client.app.state.store.log_path.exists()


@pytest.mark.parametrize(
    ("caller", "role"),
    [("P001", "teen"), ("ST001", "coach"), ("C01", "parent"), ("UNKNOWN", "parent")],
)
@pytest.mark.parametrize(
    "tool,args", [("list_students", {}), ("search_faqs", {"query": "refund policy"})]
)
def test_identity(
    client: TestClient, caller: str, role: str, tool: str, args: dict[str, Any]
) -> None:
    assert call(client, tool, args, caller, role)["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    ("caller", "expected"),
    [("P004", ["ST005", "ST006"]), ("P006", ["ST008"]), ("P007", ["ST008"])],
)
def test_family_links(client: TestClient, caller: str, expected: list[str]) -> None:
    rows = call(client, "list_students", {}, caller, "parent")["data"]["students"]
    assert [r["student_id"] for r in rows] == expected
    assert all(
        set(r) == {"student_id", "name", "grade", "coach_id", "status"} for r in rows
    )


@pytest.mark.parametrize("name", ["aarav", " AARAV ", "AaRaV"])
def test_name_ambiguity(client: TestClient, name: str) -> None:
    rows = call(client, "list_students", {"name": name}, "C02", "coach")["data"][
        "students"
    ]
    assert [r["student_id"] for r in rows] == ["ST003", "ST011"]
    rows = call(client, "list_students", {"name": name}, "P003", "parent")["data"][
        "students"
    ]
    assert [r["student_id"] for r in rows] == ["ST003"]


def test_search_and_paused(client: TestClient) -> None:
    assert (
        call(client, "list_students", {"name": "aarav   khanna"}, "C02", "coach")[
            "data"
        ]["students"][0]["student_id"]
        == "ST011"
    )
    assert (
        call(client, "list_students", {"name": "Zoya"}, "P007", "parent")["data"][
            "students"
        ]
        == []
    )
    assert (
        call(client, "list_students", {}, "ST013")["data"]["students"][0]["status"]
        == "paused"
    )


def test_relationship_conflicts_fail_closed(client: TestClient) -> None:
    client.app.state.store.students["ST001"].parent_ids = []
    assert call(client, "list_students", {}, "P001", "parent")["data"]["students"] == []
    client.app.state.store.coaches["C01"].student_ids.remove("ST001")
    assert (
        call(client, "get_progress", {"student_id": "ST001"}, "C01", "coach")["error"][
            "code"
        ]
        == "forbidden"
    )
    assert (
        call(
            client,
            "escalate_to_coach",
            {"student_id": "ST001", "reason": "help", "summary": "Help please"},
        )["error"]["code"]
        == "needs_clarification"
    )


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"caller_id": "ST001", "role": "admin", "args": {}},
        {"caller_id": 1, "role": "teen", "args": {}},
        {"caller_id": "ST001", "role": "teen", "args": [], "extra": 1},
    ],
)
def test_invalid_envelopes(client: TestClient, body: Any) -> None:
    result = client.post("/tools/list_students", json=body)
    assert result.status_code == 400
    assert set(result.json()) == {"ok", "error"}
    assert result.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("content", ["{bad json", "", "null"])
def test_malformed_json(client: TestClient, content: str) -> None:
    result = client.post(
        "/tools/list_students",
        content=content,
        headers={"content-type": "application/json"},
    )
    assert result.json()["error"]["code"] == "invalid_request"


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("get_roadmap", {}),
        ("get_roadmap", {"student_id": 1}),
        ("list_students", {"role": "coach"}),
        ("list_students", {"name": "  "}),
        ("list_sessions", {"student_id": "ST001", "status": "cancelled"}),
        ("get_progress", {"student_id": "ST001", "from": "2026-02-30"}),
        ("get_progress", {"student_id": "ST001", "to": "21/12/2026"}),
        (
            "get_progress",
            {"student_id": "ST001", "from": "2026-12-01", "to": "2026-11-01"},
        ),
        ("search_faqs", {"query": ""}),
        ("search_faqs", {"query": "the is my"}),
        (
            "reschedule_session",
            {"session_id": "S001", "new_datetime": "2026-12-28T12:00:00"},
        ),
        ("reschedule_session", {"session_id": "S001", "new_datetime": "invalid"}),
        (
            "escalate_to_coach",
            {"student_id": "ST001", "reason": " ", "summary": "help"},
        ),
        (
            "escalate_to_coach",
            {"student_id": "ST001", "reason": "help", "summary": " "},
        ),
        ("log_feedback", {"student_id": "ST001", "text": " "}),
        ("log_feedback", {"student_id": "ST001", "text": "hello", "caller_id": "C01"}),
    ],
)
def test_invalid_arguments(client: TestClient, tool: str, args: dict[str, Any]) -> None:
    result = call(client, tool, args)
    assert result["error"]["code"] == "invalid_request"
    assert client.app.state.store.actions == []


def test_unknown_routes(client: TestClient) -> None:
    assert call(client, "missing", {})["error"]["code"] == "not_found"
    assert client.get("/private").json()["error"]["code"] == "not_found"
    assert client.get("/reset").json()["error"]["code"] == "invalid_request"


def test_discovery(client: TestClient) -> None:
    tools = client.get("/tools").json()
    assert len(tools) == 8
    assert {t["name"] for t in tools} == {s["tool"] for s in SAMPLES}
    for tool in tools:
        assert len(tool["description"]) > 100
        schema = tool["parameters"]
        Draft202012Validator.check_schema(schema)
        assert schema["additionalProperties"] is False
        assert not {"caller_id", "role"} & schema["properties"].keys()
        sample = next(s for s in SAMPLES if s["tool"] == tool["name"])
        Draft202012Validator(schema).validate(sample["request"]["args"])


def test_dataset_hashes() -> None:
    baseline = json.loads(
        (ROOT / "dataset_hashes.json").read_text(encoding="utf-8-sig")
    )
    for item in baseline:
        assert (
            hashlib.sha256((ROOT / "data" / item["file"]).read_bytes())
            .hexdigest()
            .upper()
            == item["Hash"]
        )


@pytest.mark.parametrize(
    ("caller", "role"), [("ST001", "teen"), ("P001", "parent"), ("C01", "coach")]
)
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("list_students", {}),
        ("get_roadmap", {"student_id": "ST001"}),
        ("list_sessions", {"student_id": "ST001"}),
        ("get_progress", {"student_id": "ST001"}),
        ("search_faqs", {"query": "refund policy"}),
        (
            "reschedule_session",
            {"session_id": "S001", "new_datetime": "2026-12-28T12:00:00+05:30"},
        ),
        (
            "escalate_to_coach",
            {"student_id": "ST001", "reason": "support", "summary": "Please help"},
        ),
        (
            "log_feedback",
            {"student_id": "ST001", "text": "The workshop pace was helpful"},
        ),
    ],
)
def test_authorized_roles_on_every_tool(
    client: TestClient, caller: str, role: str, tool: str, args: dict[str, Any]
) -> None:
    assert call(client, tool, args, caller, role)["ok"] is True
