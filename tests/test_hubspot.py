import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
import respx
from pydantic import ValidationError

from leadflow import store
from leadflow.config import Settings
from leadflow.core.pipeline import Pipeline
from leadflow.integrations.hubspot import NOT_ATTEMPTED, UNKNOWN, HubSpot
from leadflow.models import Action

BASE = "https://api.hubapi.com/crm/objects/2026-09/contacts/batch/"


@respx.mock
def test_confirmed_diff(cfg: Settings) -> None:
    cfg.live_hubspot = True
    data = Path("crm.csv")
    data.write_text(
        "Name,Email,Title\nAlice Reed,a@acme.com,CEO\nDan Cole,d@biz.com,\nJoe Ro,j@joe.com,\n"
    )
    existing = [
        {
            "id": "11",
            "properties": {
                "firstname": "Alice",
                "lastname": "Reed",
                "email": "a@acme.com",
                "jobtitle": "Manager",
                "phone": "keep",
                "hubspot_owner_id": "7",
            },
        },
        {
            "id": "12",
            "properties": {
                "firstname": "Joe",
                "lastname": "Ro",
                "email": "j@joe.com",
                "website": "joe.com",
            },
        },
    ]
    read = respx.post(BASE + "read").respond(200, json={"results": existing})
    create = respx.post(BASE + "create").respond(
        201, json={"results": [{"id": "13", "properties": {"email": "d@biz.com"}}]}
    )
    update = respx.post(BASE + "update").respond(200, json={"results": [{"id": "11"}]})
    pipeline = Pipeline(cfg)
    key = pipeline.start(data, "Demo")["run_id"]
    with patch("time.sleep"):
        report = pipeline.resume(key)["stages"]["plan_upload"]
        assert [report[x] for x in ("create", "update", "skip")] == [1, 1, 1]
        request = read.calls.last.request
        assert json.loads(request.content)["idProperty"] == "email"
        assert request.headers["Authorization"] == "Bearer test-only"
        fingerprint = report["plan_hash"]
        for value, confirmed in [(fingerprint, False), ("bogus", True)]:
            with pytest.raises(ValueError):
                pipeline.upload(key, value, confirmed)
        with pytest.raises(ValueError, match="approve"):
            pipeline.upload(key, fingerprint, True, via_mcp=True)
        pipeline.approve(key, fingerprint)
        read.respond(200, json={"results": []})
        with pytest.raises(ValueError, match="CRM changed"):
            pipeline.upload(key, fingerprint, True, via_mcp=True)
        assert not create.called and not update.called
        read.respond(200, json={"results": existing})
        response = pipeline.upload(key, fingerprint, True, via_mcp=True)
        assert response["written"] == 2
        assert response == pipeline.upload(key, fingerprint, True)
    assert create.call_count == update.call_count == 1
    record = json.loads(update.calls.last.request.content)["inputs"][0]
    assert record["id"] == "11"
    assert record["properties"] == {
        "jobtitle": "CEO",
        "website": "acme.com",
        "leadflow_event": "Demo",
        "leadflow_run_id": key,
    }
    assert store.get(cfg.data_dir, key).approval == ""


@respx.mock
def test_retries(cfg: Settings) -> None:
    cfg.live_hubspot = True
    crm = HubSpot(cfg)
    route = respx.post(BASE + "read").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(503),
            httpx.Response(200, json={"results": []}),
            httpx.Response(200, json={"results": []}),
            httpx.Response(400),
            httpx.Response(200, json={"errors": [{"category": "FORBIDDEN"}]}),
            httpx.Response(200, json={"status": "PENDING"}),
        ]
    )
    with patch("time.sleep") as sleep:
        assert crm.read([f"a{i}@abc.com" for i in range(101)]) == []
        assert sleep.call_args_list[1].args[0] >= 7
        assert len(json.loads(route.calls.last.request.content)["inputs"]) == 1
        with pytest.raises(httpx.HTTPStatusError):
            crm.read(["bad"])
        assert route.call_count == 5
        for _ in range(2):
            with pytest.raises(ValueError):
                crm.read(["bad"])


@respx.mock
def test_partial(cfg: Settings) -> None:
    cfg.live_hubspot = True
    crm = HubSpot(cfg)
    route = respx.post(BASE + "create").mock(
        side_effect=[
            httpx.Response(
                207,
                json={
                    "results": [{"id": "111", "properties": {"email": "one@example.com"}}],
                    "errors": [
                        {"context": {"objectWriteTraceId": ["two"]}, "message": "Invalid title"}
                    ],
                },
            ),
            httpx.Response(400, text="Invalid contact"),
        ]
    )
    actions = [
        Action(
            lead_id=k,
            action="create",
            email=f"{k}@example.com",
            properties={"email": f"{k}@example.com"},
        )
        for k in ("one", "two")
    ]
    with patch("time.sleep"):
        assert crm.write(actions) == {"two": "Invalid title"}
        assert crm.write(actions) == {"one": "Invalid contact", "two": "Invalid contact"}
    assert route.call_count == 2


def test_offline(cfg: Settings) -> None:
    with pytest.raises(ValidationError):
        Settings(properties={"email": "email", "job_title": "hs_lead_status"})
    with pytest.raises(ValueError):
        HubSpot(cfg).post("read", {})
    fixture = Path("contacts.json")
    cfg.existing_contacts = fixture
    fixture.write_text(
        '[{"id":"1","properties":{"email":"j@abc.com","firstname":"Elizabeth","lastname":"Parker"}}]'
    )
    data = Path("data.csv")
    data.write_text("Name,Email\nJon Wu,j@abc.com\n")
    pipeline = Pipeline(cfg)
    with pytest.raises(ValueError, match="conflict"):
        pipeline.resume(pipeline.start(data, "Example")["run_id"])


@respx.mock
def test_interrupted_write(cfg: Settings) -> None:
    cfg.live_hubspot = True
    crm = HubSpot(cfg)
    created = [{"id": str(i), "properties": {"email": f"c{i}@example.com"}} for i in range(100)]
    create = respx.post(BASE + "create").mock(
        side_effect=[httpx.Response(201, json={"results": created}), httpx.Response(401)]
    )
    update = respx.post(BASE + "update")
    actions = [
        Action(lead_id=f"c{i}", action="create", email=f"c{i}@example.com", properties={})
        for i in range(150)
    ] + [Action(lead_id="u", action="update", email="u@example.com", record_id="9", properties={})]
    with patch("time.sleep"):
        failures = crm.write(actions)
    assert create.call_count == 2 and not update.called
    assert len(failures) == 51 and "c0" not in failures
    assert failures["c120"].startswith(UNKNOWN) and "HTTP 401" in failures["c120"]
    assert failures["u"] == NOT_ATTEMPTED


@respx.mock
def test_interrupted_upload_keeps_audit(cfg: Settings) -> None:
    cfg.live_hubspot = True
    data = Path("crm.csv")
    data.write_text("Name,Email\nAlice Reed,a@acme.com\nDan Cole,d@biz.com\n")
    respx.post(BASE + "read").respond(200, json={"results": []})
    respx.post(BASE + "create").mock(side_effect=httpx.ConnectError("reset"))
    pipeline = Pipeline(cfg)
    key = pipeline.start(data, "Demo")["run_id"]
    with patch("time.sleep"):
        fingerprint = pipeline.resume(key)["stages"]["plan_upload"]["plan_hash"]
        result = pipeline.upload(key, fingerprint, True)
    assert result["interrupted"] and result["failed"] == 2 and result["written"] == 0
    folder = store.folder(cfg.data_dir, key)
    assert len(json.loads((folder / "failures.json").read_text())) == 2
    audit = [json.loads(line) for line in (folder / "audit.jsonl").read_text().splitlines()]
    assert [c["new"] for c in audit if c["stage"] == "upload"] == [fingerprint, "failed", "failed"]
    # A failed upload forces a fresh plan before another attempt.
    pipeline.stage(key, "plan_upload")
    assert "upload" not in store.get(cfg.data_dir, key).reports


@respx.mock
def test_create_not_retried_after_server_error(cfg: Settings) -> None:
    cfg.live_hubspot = True
    crm = HubSpot(cfg)
    create = respx.post(BASE + "create").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(503),
            httpx.Response(409, text="Contact already exists"),
        ]
    )
    update = respx.post(BASE + "update").mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"results": [{"id": "9"}]})]
    )
    actions = [
        Action(lead_id="c", action="create", email="c@example.com", properties={}),
        Action(lead_id="u", action="update", email="u@example.com", record_id="9", properties={}),
    ]
    with patch("time.sleep"):
        failures = crm.write(actions)
    # The 429 is retried, but the 503 is not resent, so the 409 is never reached.
    assert create.call_count == 2
    assert failures["c"].startswith(UNKNOWN) and "HTTP 503" in failures["c"]
    assert failures["u"] == NOT_ATTEMPTED and not update.called
    with patch("time.sleep"):
        assert crm.write(actions[1:]) == {}
    assert update.call_count == 2
