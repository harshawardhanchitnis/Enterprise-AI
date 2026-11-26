"""Phase 3 logins: users and roles, session tokens, and the API with sign-in required."""

import json
import time
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from eai.api.main import create_app
from eai.auth import AuthError, AuthService, UserError, UserStore
from eai.auth.users import check_password, hash_password
from eai.config import load_settings
from eai.runtime import build_runtime
from eai.sandbox import build_sandbox

FIXTURES = Path(__file__).parent / "fixtures"
SCRIPTS = [FIXTURES / "mini" / "app" / "db" / "schema.sql", FIXTURES / "mini" / "analytics" / "views.sql",
           FIXTURES / "sandbox" / "data.sql"]
PW = "correct horse battery"
TICKET = "Draft a change ticket to mask customers.phone: what breaks if it changes?"
COUNT = "How many customers have a phone in the customers table?"


# ----------------------------------------------------------------------- users and sessions

def test_passwords_are_salted_scrypt_hashes():
    a, b = hash_password(PW), hash_password(PW)
    assert a != b and a.startswith("scrypt$") and PW not in a
    assert check_password(PW, a) and not check_password(PW + "!", a) and not check_password(PW, "garbage")


def test_user_store_rules(tmp_path):
    store = UserStore(tmp_path / "users.db")
    store.add("asha", PW, ["approver"], "Asha")
    assert store.authenticate("asha", PW).roles == ["approver"]
    assert store.authenticate("asha", "wrong password") is None and store.authenticate("nobody", PW) is None
    for args in (("Asha!", PW, ["approver"]), ("bob", PW, ["admin"]), ("bob", PW, []), ("bob", "short", ["data"]),
                 ("asha", PW, ["data"])):
        with pytest.raises(UserError):
            store.add(*args)
    store.set_roles("asha", ["approver", "data"])
    assert store.get("asha").has("data")
    store.set_disabled("asha", True)
    assert store.authenticate("asha", PW) is None


def test_sessions(tmp_path):
    store = UserStore(tmp_path / "users.db")
    store.add("ravi", PW, ["developer", "data"])
    auth = AuthService(store, tmp_path / "auth.key", token_hours=1)
    token, user = auth.login("ravi", PW)
    assert auth.user_from_token(token).username == "ravi" and user.has("data")
    store.set_roles("ravi", ["developer"])  # roles come from the store on every request, not from the token
    assert not auth.user_from_token(token).has("data")
    expired = auth.issue(user, now=time.time() - 7200)
    other = AuthService(store, tmp_path / "other.key")
    for bad in (expired, token[:-3] + "abc", other.issue(user), "not-a-token"):
        with pytest.raises(AuthError) as exc:
            auth.user_from_token(bad)
        assert exc.value.status == 401
    store.set_disabled("ravi", True)
    with pytest.raises(AuthError):
        auth.user_from_token(token)
    store.set_disabled("ravi", False)
    for _ in range(5):
        with pytest.raises(AuthError):
            auth.login("ravi", "wrong password")
    with pytest.raises(AuthError) as exc:
        auth.login("ravi", PW)  # too many failures: refused even with the right password, for a while
    assert exc.value.status == 429


# ----------------------------------------------------------------------- the API with sign-in required

@pytest.fixture(scope="module")
def secured(indexed, tmp_path_factory):
    base, _ = indexed
    root = tmp_path_factory.mktemp("auth")
    cfg = yaml.safe_load(Path(base.config_path).read_text(encoding="utf-8"))
    for s in cfg["sources"]:
        s["system"] = "shop"
    cfg["sandbox"] = {"database": str(root / "sandbox.db"), "system": "shop", "scripts": [str(p) for p in SCRIPTS]}
    cfg["agents"] = {"checkpoints": f"sqlite:///{(root / 'cp.db').as_posix()}", "change_desk": str(root / "desk.db"),
                     "control_db": str(root / "control.db"), "approval_key": str(root / "approval.key")}
    cfg["auth"] = {"required": True, "users_db": str(root / "users.db"), "key": str(root / "auth.key")}
    path = root / "settings.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    settings = load_settings(path)
    build_sandbox(settings.sandbox.database, settings.sandbox.scripts)
    users = UserStore(settings.auth.users_db)
    users.add("asha", PW, ["approver"])
    users.add("lead", PW, ["developer", "approver"])
    users.add("ravi", PW, ["developer", "data"])
    users.add("dev", PW, ["developer"])
    rt = build_runtime(settings, reranker=None, llm=None)
    with TestClient(create_app(rt)) as client:
        tokens = {u: client.post("/api/auth/login", json={"username": u, "password": PW}).json()["token"]
                  for u in ("asha", "lead", "ravi", "dev")}
        yield client, {u: {"Authorization": f"Bearer {t}"} for u, t in tokens.items()}, settings
    rt.close()


def _events(response) -> list[tuple[str, dict]]:
    out, name = [], None
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            out.append((name, json.loads(line.split(":", 1)[1].strip())))
    return out


def ask(client, headers, question, thread, allow_actions=False):
    with client.stream("POST", "/api/agent", headers=headers,
                       json={"question": question, "thread_id": thread, "allow_actions": allow_actions}) as r:
        return r.status_code, _events(r) if r.status_code == 200 else r.read()


def test_sign_in_is_required_except_for_health_and_login(secured):
    client, h, _ = secured
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/auth/config").json()["required"] is True
    for method, url in (("get", "/api/status"), ("get", "/api/approvals"), ("get", "/api/graph/search?q=x"),
                        ("post", "/api/search")):
        assert getattr(client, method)(url, **({"json": {"query": "x"}} if method == "post" else {})).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer forged.token.here"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "asha", "password": "wrong password"}).status_code == 401
    me = client.get("/api/auth/me", headers=h["ravi"]).json()["user"]
    assert me["username"] == "ravi" and me["roles"] == ["developer", "data"] and "password" not in me
    assert client.get("/api/status", headers=h["dev"]).status_code == 200


def test_people_can_create_their_own_account_and_sign_in(secured):
    client, _, _ = secured
    cfg = client.get("/api/auth/config").json()
    assert cfg["allow_signup"] is True and cfg["signup_roles"] == ["developer", "data"]
    made = client.post("/api/auth/signup", json={"username": "Neha", "password": PW, "display_name": "Neha S"})
    assert made.status_code == 200
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {made.json()['token']}"}).json()["user"]
    assert me["username"] == "neha" and me["display_name"] == "Neha S"
    assert me["roles"] == ["developer", "data"] and "password" not in me
    assert client.post("/api/auth/login", json={"username": "neha", "password": PW}).status_code == 200
    assert client.post("/api/auth/signup", json={"username": "neha", "password": PW}).status_code == 409
    assert client.post("/api/auth/signup", json={"username": "kiran", "password": "short"}).status_code == 422
    assert client.post("/api/auth/signup", json={"username": "Bad Name!", "password": PW}).status_code == 422


def test_self_made_accounts_cannot_approve_or_read_the_audit_log(secured):
    # Two accounts made by one person must not be able to approve each other's changes.
    client, _, _ = secured
    tokens = [client.post("/api/auth/signup", json={"username": u, "password": PW}).json()["token"]
              for u in ("selfmade1", "selfmade2")]
    for token in tokens:
        h = {"Authorization": f"Bearer {token}"}
        assert client.get("/api/audit", headers=h).status_code == 403
        assert client.get("/api/feedback", headers=h).status_code == 403
        assert client.post("/api/approvals/APR-0001/approve", json={}, headers=h).status_code == 403


def test_sign_up_roles_come_from_the_config_or_the_environment(tmp_path, monkeypatch):
    from eai.config import load_settings

    monkeypatch.delenv("EAI_SIGNUP_ROLES", raising=False)
    assert load_settings().auth.signup_roles == ("developer", "data")
    monkeypatch.setenv("EAI_SIGNUP_ROLES", "developer")
    assert load_settings().auth.signup_roles == ("developer",)


def test_sign_up_can_be_turned_off(tmp_path):
    from eai.auth import AuthError, AuthService

    auth = AuthService(UserStore(tmp_path / "users.db"), tmp_path / "auth.key", allow_signup=False)
    with pytest.raises(AuthError) as exc:
        auth.signup("neha", PW)
    assert exc.value.status == 403


def test_roles_decide_who_may_request_approve_and_audit(secured):
    client, h, settings = secured
    status, body = ask(client, h["asha"], TICKET, "auth-asha", allow_actions=True)
    assert status == 403  # an approver-only user may not request a change

    status, events = ask(client, h["lead"], TICKET, "auth-lead", allow_actions=True)
    assert status == 200 and events[-1][1]["waiting_for_approval"]
    rid = events[-1][1]["waiting_for_approval"]["request_id"]
    assert client.get(f"/api/approvals/{rid}", headers=h["asha"]).json()["requested_by"] == "lead"

    assert client.post(f"/api/approvals/{rid}/approve", headers=h["dev"], json={}).status_code == 403  # no role
    own = client.post(f"/api/approvals/{rid}/approve", headers=h["lead"], json={})
    assert own.status_code == 403 and "another approver" in own.json()["detail"]  # separation of duties
    ok = client.post(f"/api/approvals/{rid}/approve", headers=h["asha"], json={"by": "someone else"}).json()
    assert ok["status"] == "approved" and ok["approved_by"] == "asha"  # the login decides, not the typed name

    assert client.post(f"/api/approvals/{rid}/edit", headers=h["dev"],
                       json={"payload": {"priority": "low"}}).status_code == 404  # not theirs: reads as missing
    assert client.post("/api/approvals/APR-9999/edit", headers=h["dev"],
                       json={"payload": {"priority": "low"}}).status_code == 404  # same answer: IDs cannot be probed
    edited = client.post(f"/api/approvals/{rid}/edit", headers=h["lead"], json={"payload": {"priority": "low"}}).json()
    assert edited["status"] == "pending" and edited["history"][-1]["event"] == "approval_voided"
    assert client.post(f"/api/approvals/{rid}/approve", headers=h["asha"], json={}).json()["status"] == "approved"
    with client.stream("POST", "/api/agent/resume", headers=h["lead"], json={"thread_id": "auth-lead"}) as r:
        ticket = next(d for n, d in _events(r) if n == "ticket")
    assert ticket["approved_by"] == "asha" and ticket["priority"] == "low"

    assert client.get("/api/audit", headers=h["dev"]).status_code == 403
    calls = client.get("/api/audit?thread_id=auth-lead", headers=h["asha"]).json()["calls"]
    assert any(c["tool"] == "file_ticket" and c["ok"] for c in calls)


def test_a_run_and_its_requests_are_seen_only_by_their_owner_and_approvers(secured):
    client, h, _ = secured
    status, events = ask(client, h["ravi"], TICKET, "own-ravi", allow_actions=True)
    assert status == 200
    rid = events[-1][1]["waiting_for_approval"]["request_id"]
    # someone else cannot open, continue or even find it: it answers like a run that does not exist
    assert client.get("/api/agent/state?thread_id=own-ravi", headers=h["dev"]).status_code == 404
    with client.stream("POST", "/api/agent/resume", headers=h["dev"], json={"thread_id": "own-ravi"}) as r:
        assert r.status_code == 404
    assert client.get(f"/api/approvals/{rid}", headers=h["dev"]).status_code == 404
    assert rid not in [r["id"] for r in client.get("/api/approvals", headers=h["dev"]).json()["requests"]]
    # the person who started it, and approvers, can
    for user in ("ravi", "asha"):
        assert client.get("/api/agent/state?thread_id=own-ravi", headers=h[user]).json()["thread_id"] == "own-ravi"
        assert rid in [r["id"] for r in client.get("/api/approvals", headers=h[user]).json()["requests"]]
        assert client.get(f"/api/approvals/{rid}", headers=h[user]).status_code == 200


def test_rows_from_the_database_need_the_data_role(secured):
    client, h, _ = secured
    for user, thread in (("dev", "rows-dev"), ("ravi", "rows-ravi")):
        status, _ = ask(client, h[user], COUNT, thread)
        assert status == 200
    dev = client.get("/api/agent/state?thread_id=rows-dev", headers=h["dev"]).json()
    ravi = client.get("/api/agent/state?thread_id=rows-ravi", headers=h["ravi"]).json()
    row_tools = ("describe_table", "run_select")
    dev_rows = [e for e in dev["tool_events"] if e["tool"] in row_tools]
    ravi_rows = [e for e in ravi["tool_events"] if e["tool"] in row_tools]
    assert dev_rows and all(not e["ok"] and "data role" in e["summary"] for e in dev_rows)
    assert ravi_rows and all(e["ok"] for e in ravi_rows)
    assert any(e["tool"] == "list_tables" and e["ok"] for e in dev["tool_events"])  # names and counts stay open


def test_a_disabled_account_is_locked_out_at_once(secured):
    client, h, settings = secured
    users = UserStore(settings.auth.users_db)
    users.set_disabled("dev", True)
    try:
        assert client.get("/api/status", headers=h["dev"]).status_code == 401
    finally:
        users.set_disabled("dev", False)


# ----------------------------------------------------------------------- Phase 4 endpoints
def test_verified_data_answers_need_the_data_role(secured):
    client, h, _ = secured
    body = {"question": "How many customers are there?", "system": "shop"}
    assert client.post("/api/data/ask", json=body, headers=h["dev"]).status_code == 403
    r = client.post("/api/data/ask", json=body, headers=h["ravi"])
    assert r.status_code == 200 and r.json()["status"] == "error"  # no model in this test: nothing is run
    assert client.post("/api/data/ask", json={**body, "system": "nope"}, headers=h["ravi"]).status_code == 422
    assert client.post("/api/data/ask", json=body).status_code == 401
    assert client.get("/api/data/quality?system=shop", headers=h["dev"]).status_code == 403
    assert client.get("/api/data/quality?system=shop").status_code == 401


def test_map_and_workspace_endpoints(secured):
    client, h, _ = secured
    near = client.get("/api/graph/neighbourhood?id=data:table:customers&depth=1", headers=h["dev"]).json()
    assert near["center"]["id"] == "data:table:customers" and near["nodes"] and near["edges"]
    only_data = client.get("/api/graph/neighbourhood?id=data:table:customers&layers=data", headers=h["dev"]).json()
    assert {n["layer"] for n in only_data["nodes"]} == {"data"}
    assert client.get("/api/graph/neighbourhood?id=nope", headers=h["dev"]).status_code == 404
    impact = client.get("/api/graph/impact?id=data:column:customers.phone&lineage=false", headers=h["dev"]).json()
    assert impact["impacted"] and all(i["effect"] == "schema" for i in impact["impacted"])
    spring = client.get("/api/workspace/spring-map", headers=h["dev"]).json()["rows"]
    assert any(r["endpoint"].startswith("GET ") for r in spring)
    inv = client.get("/api/workspace/ai-inventory", headers=h["dev"]).json()
    assert any(a["agent"] == "action" and a["writes"] == ["file_ticket"] for a in inv["agents"])
    assert all(":free" in m or m.startswith(("gemini:", "ollama:")) or m.endswith("openrouter/free")
               for m in inv["models"]["chain"])
    assert "models" in client.get("/api/workspace/bi-models", headers=h["dev"]).json()
    schema = client.get("/api/workspace/schema?system=shop", headers=h["dev"]).json()
    assert schema["sample_database"] and any(o["name"] == "customers" and o["sample_rows"] == 3 for o in schema["objects"])
    assert client.get("/api/workspace/schema?system=nope", headers=h["dev"]).status_code == 404
    assert client.get("/api/workspace/spring-map").status_code == 401


def test_metrics_need_the_local_network_or_the_scrape_token_when_logins_are_on(secured, monkeypatch):
    from fastapi.testclient import TestClient

    client, _, _ = secured
    monkeypatch.delenv("EAI_METRICS_TOKEN", raising=False)
    assert client.get("/metrics").status_code == 401  # the test client's address is not a network address
    local = TestClient(client.app, client=("127.0.0.1", 50000))
    assert local.get("/metrics").status_code == 200
    assert TestClient(client.app, client=("172.18.0.5", 50000)).get("/metrics").status_code == 200  # Compose
    assert TestClient(client.app, client=("8.8.8.8", 50000)).get("/metrics").status_code == 401
    monkeypatch.setenv("EAI_METRICS_TOKEN", "scrape-secret-for-tests")
    assert local.get("/metrics").status_code == 401  # with a token, the address alone is not enough
    assert local.get("/metrics", headers={"Authorization": "Bearer scrape-secret-for-tests"}).status_code == 200


def test_sql_injection_in_the_sign_in_and_sign_up_forms_gets_nobody_in(secured):
    """Every user query uses ? placeholders, so typed text is data, never SQL: no sign-in, no change to the users."""
    client, _, settings = secured
    store = UserStore(settings.auth.users_db)
    store.add("mallory", PW, ["developer"])
    before = sorted((u.username, tuple(u.roles), u.disabled) for u in store.list())
    attempts = [("' OR '1'='1", "' OR '1'='1"), ("' OR 1=1 --", "anything at all"), ("asha' --", "anything at all"),
                ("asha'; DROP TABLE users; --", PW), ("mallory", "' OR '1'='1"), ("mallory", "x' OR 'x'='x'; --"),
                ('" OR ""="', '" OR ""="'), ("mallory' /*", "*/ OR 1=1 --"),
                ("x' UNION SELECT 'asha','h','[\"approver\"]','A',0,'t' --", PW)]
    for username, password in attempts:
        r = client.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code in (401, 422, 429), (username, r.status_code)
        assert "token" not in r.json()
    for name in ("x' OR '1'='1", "bob'; DROP TABLE users; --", "eve' --"):
        assert client.post("/api/auth/signup", json={"username": name, "password": PW}).status_code == 422
    assert sorted((u.username, tuple(u.roles), u.disabled) for u in store.list()) == before  # nothing added or changed
    assert client.post("/api/auth/login", json={"username": "mallory", "password": PW}).status_code == 200


def test_the_web_app_session_is_an_httponly_cookie_that_needs_the_app_header_to_change_things(secured):
    """Session tokens no longer sit in browser storage: the web app's sign-in sets an HttpOnly SameSite cookie."""
    client, _, _ = secured
    client.cookies.clear()
    app_header = {"X-EAI-Request": "1"}
    try:
        # an API client (no app header) gets only the token, as before
        assert "set-cookie" not in client.post("/api/auth/login", json={"username": "ravi", "password": PW}).headers
        r = client.post("/api/auth/login", json={"username": "ravi", "password": PW}, headers=app_header)
        cookie = r.headers["set-cookie"].lower()
        assert r.status_code == 200 and "eai_session=" in cookie
        assert "httponly" in cookie and "samesite=strict" in cookie and "path=/api" in cookie
        assert "secure" not in cookie  # plain http on the laptop; set behind https
        # reading works with the cookie alone
        assert client.get("/api/auth/me").json()["user"]["username"] == "ravi"
        # a change carried only by the cookie needs the app header (a forged cross-site form cannot add it)
        body = {"query": "How many customers have a phone?"}
        assert client.post("/api/chat", json=body).status_code == 403
        # signing out clears the cookie
        out = client.post("/api/auth/logout", headers=app_header)
        assert out.status_code == 200 and "eai_session=" in out.headers["set-cookie"]
        assert client.get("/api/auth/me").status_code == 401
    finally:
        client.cookies.clear()
