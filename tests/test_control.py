"""Phase 3 control: payload-bound approval tokens, the action-request store, and the tool hooks."""

import pytest

from eai.control import ApprovalError, ApprovalSigner, ControlStore, RequestStateError, payload_hash
from eai.control.approvals import MAX_AGE_SECONDS, describe_token
from eai.control.hooks import Denial, ToolCall, budget_hook, permission_hook

PAYLOAD = {"title": "Mask owners.telephone", "summary": "Mask the column in the contact view and the report.",
           "priority": "high", "affected": ["data:column:owners.telephone"], "evidence": ["p1"]}


@pytest.fixture
def signer():
    return ApprovalSigner(b"test-key-0123456789abcdef")


@pytest.fixture
def store(tmp_path, signer):
    return ControlStore(tmp_path / "control.db", signer)


def test_a_token_approves_exactly_one_payload(signer):
    token = signer.sign(payload_hash(PAYLOAD), "Asha", "APR-0001", now=1_000)
    assert signer.verify(token, dict(PAYLOAD), "APR-0001", now=1_100)["by"] == "Asha"
    assert payload_hash({**PAYLOAD}) == payload_hash(dict(reversed(list(PAYLOAD.items()))))  # key order is irrelevant
    cases = [
        ({**PAYLOAD, "priority": "low"}, "APR-0001", 1_100, "approval_mismatch"),        # an edit voids it
        ({**PAYLOAD, "summary": PAYLOAD["summary"] + " "}, "APR-0001", 1_100, "approval_mismatch"),
        (PAYLOAD, "APR-0002", 1_100, "approval_mismatch"),                                # another request
        (PAYLOAD, "APR-0001", 1_000 + MAX_AGE_SECONDS + 1, "approval_expired"),
    ]
    for payload, rid, now, code in cases:
        with pytest.raises(ApprovalError) as exc:
            signer.verify(token, payload, rid, now=now)
        assert exc.value.code == code
    forged = ApprovalSigner(b"another-key-0123456789abc").sign(payload_hash(PAYLOAD), "agent", "APR-0001")
    for bad in (forged, token[:-2] + "xx", "not-a-token", "", None):
        with pytest.raises(ApprovalError) as exc:
            signer.verify(bad, PAYLOAD, "APR-0001")
        assert exc.value.code in ("approval_invalid", "approval_required")
    assert "Asha" in describe_token(token) and token.split(".")[1] not in describe_token(token)


def test_the_key_file_is_created_once_and_the_environment_wins(tmp_path, monkeypatch):
    monkeypatch.delenv("EAI_APPROVAL_SECRET", raising=False)
    key = tmp_path / "keys" / "approval.key"
    a, b = ApprovalSigner.from_key_file(key), ApprovalSigner.from_key_file(key)
    token = a.sign(payload_hash(PAYLOAD), "Asha", "APR-1")
    assert b.verify(token, PAYLOAD, "APR-1") and len(key.read_bytes()) == 32
    monkeypatch.setenv("EAI_APPROVAL_SECRET", "a-secret-from-the-environment")
    with pytest.raises(ApprovalError):
        ApprovalSigner.from_key_file(key).verify(token, PAYLOAD, "APR-1")


def test_request_lifecycle_and_history(store):
    req = store.propose("t1", "file_ticket", PAYLOAD, key="t1:ticket", actor="action-agent")
    assert req.id == "APR-0001" and req.status == "pending"
    assert store.propose("t1", "file_ticket", {**PAYLOAD, "priority": "low"}, "t1:ticket", "x").id == req.id  # idempotent
    with pytest.raises(RequestStateError):
        store.check(req.id)  # nothing approved yet
    store.approve(req.id, "Asha")
    assert store.check(req.id) and store.get(req.id).approved_hash == req.payload_hash
    store.edit(req.id, {**PAYLOAD, "priority": "low"}, "Ravi")
    edited = store.get(req.id)
    assert edited.status == "pending" and edited.approved_by is None and store.token(req.id) is None
    with pytest.raises(RequestStateError):
        store.check(req.id)
    store.approve(req.id, "Asha")
    store.applied(req.id, {"id": "CHG-0001"})
    with pytest.raises(RequestStateError):
        store.approve(req.id, "Asha")  # applied: nothing more to decide
    with pytest.raises(RequestStateError):
        store.edit(req.id, PAYLOAD, "Ravi")
    events = [h["event"] for h in store.history(req.id)]
    assert events == ["proposed", "approved", "edited", "approval_voided", "approved", "applied"]
    assert store.get(req.id).public().get("token") is None  # the token never leaves through the API view
    with pytest.raises(KeyError):
        store.approve("APR-9999", "Asha")


def test_permission_and_budget_hooks(store):
    roles = {"impact_analyst": ("impact",), "action": ("file_ticket",)}
    perm = permission_hook(roles, frozenset({"file_ticket"}))
    assert perm(ToolCall("t", "impact_analyst", "impact", {})) is None
    assert perm(ToolCall("t", "impact_analyst", "file_ticket", {"approval": "x"})).code == "not_permitted"
    assert perm(ToolCall("t", "action", "file_ticket", {})).code == "approval_required"
    budget = budget_hook(store, max_calls=2, max_queries=1)
    for _ in range(2):
        assert budget(ToolCall("t", "impact_analyst", "impact", {})) is None
        store.audit("t", "impact_analyst", "impact", {}, True, None, 1)
    denial = budget(ToolCall("t", "impact_analyst", "impact", {}))
    assert isinstance(denial, Denial) and denial.code == "budget_exhausted"
    store.audit("u", "data_analyst", "run_select", {"sql": "SELECT 1"}, True, None, 1)
    assert budget(ToolCall("u", "data_analyst", "run_select", {})).code == "budget_exhausted"
    store.audit("v", "data_analyst", "impact", {}, False, "budget_exhausted", 0, decided_by="budget")
    assert store.tool_calls("v") == 0  # denied calls do not use up the budget
