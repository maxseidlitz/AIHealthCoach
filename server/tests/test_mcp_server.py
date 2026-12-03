"""D4/D5: MCP server (plan m3-plan.md "MCP", brief §9, §12.3).

Black-box tests: ASGI app mounted at ``/mcp`` in ``app.main.app`` (Streamable HTTP, Bearer
``MCP_TOKEN``) and ``python -m app.mcp_server --stdio``. The client side is hand-written
JSON-RPC (MCP spec 2025-06-18, https://modelcontextprotocol.io/specification/2025-06-18/basic/transports),
so the test does not import ``mcp`` and does not depend on the SDK version.

ASSUMPTIONS the orchestrator must reconcile after P3 landed:
- Module names are not imported at all; only ``app.main.app`` and the module path
  ``app.mcp_server`` (``-m``) are used.
- The server's DB sessions come from ``app.db.session.SessionLocal`` (rebound to the test
  engine via ``SessionLocal.configure(bind=...)``); the stdio subprocess uses DATABASE_URL.
- ``MCP_TOKEN`` is read per request (``get_settings`` cache is cleared by the tests).
- The mount accepts ``POST /mcp`` (a 307 redirect to ``/mcp/`` is followed).
- The client Host is ``localhost`` (matters only if MCP_ALLOWED_HOSTS is set).
- Tool errors are reported either as ``result.isError == true`` (text content) or as a
  JSON-RPC ``error``; both count as "MCP error".
- Tool results are JSON in ``structuredContent`` or in the first text content block.
- Lifespan of the mounted app is run by ``with TestClient(app)``.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.db.models import CoachMemory, PlanItem
from app.tools.settings import set_setting
from scripts.seed_testdata import seed
from tests.conftest import SERVER_DIR, clear_settings_cache

# The server uses the real clock for "today", so the seed is anchored on the real local day.
TODAY = datetime.now(ZoneInfo("Europe/Berlin")).date()
FUTURE = (TODAY + timedelta(days=7)).isoformat()
TOMORROW = (TODAY + timedelta(days=1)).isoformat()
GOOD = "mcp-test-credential-0123456789abcdef"  # >= 32 chars (shorter counts as unset)
WRONG_SAME_LENGTH = "x" * len(GOOD)
ALL_TOOLS = {
    "get_overview",
    "get_days",
    "get_trend",
    "get_calendar",
    "get_patterns",
    "get_checkins",
    "get_plan",
    "save_plan",
    "request_health_check",
    "remember",
}
WRITE_TOOLS = {"save_plan", "request_health_check", "remember"}
LOCK_MESSAGE = "Tageswerte sind vom Nutzer gesperrt (share_daily_data=false)."
INIT_PARAMS = {
    "protocolVersion": "2025-06-18",
    "capabilities": {},
    "clientInfo": {"name": "baseline-tests", "version": "0"},
}


@pytest.fixture
def seeded_engine(engine: Engine) -> Engine:
    with Session(engine) as s:
        seed(s, days=60, seed=7, today=TODAY)
        s.commit()
    return engine


@pytest.fixture
def http(seeded_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """TestClient on app.main.app with MCP_TOKEN set and the DB rebound to the test engine."""
    from app.db.session import SessionLocal
    from app.main import app

    monkeypatch.setenv("MCP_TOKEN", GOOD)
    clear_settings_cache()
    old_bind = SessionLocal.kw.get("bind")
    SessionLocal.configure(bind=seeded_engine)
    try:
        with TestClient(app, base_url="http://localhost") as c:
            yield c
    finally:
        SessionLocal.configure(bind=old_bind)


def _auth(token: str = GOOD) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _parse(resp_text: str, content_type: str, rpc_id: int | None) -> dict[str, Any]:
    """Body is plain JSON or an SSE stream; return the JSON-RPC message with ``rpc_id``."""
    if "text/event-stream" in content_type:
        for block in resp_text.split("\n\n"):
            data = "".join(
                line[5:].strip() for line in block.splitlines() if line.startswith("data:")
            )
            if data:
                msg = json.loads(data)
                if msg.get("id") == rpc_id:
                    assert isinstance(msg, dict)
                    return msg
        raise AssertionError(f"no response with id {rpc_id} in SSE body: {resp_text[:300]}")
    msg = json.loads(resp_text)
    assert isinstance(msg, dict)
    return msg


class McpHttp:
    """Minimal Streamable-HTTP client (JSON-RPC over POST)."""

    def __init__(self, client: TestClient, token: str = GOOD) -> None:
        self.client = client
        self.headers = {
            **_auth(token),
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": "2025-06-18",
        }
        self._id = 0

    def post(self, body: dict[str, Any]) -> Any:
        return self.client.post("/mcp", json=body, headers=self.headers)

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        resp = self.post(
            {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}}
        )
        assert resp.status_code == 200, resp.text
        sid = resp.headers.get("mcp-session-id")
        if sid:
            self.headers["Mcp-Session-Id"] = sid
        return _parse(resp.text, resp.headers.get("content-type", ""), self._id)

    def initialize(self) -> dict[str, Any]:
        msg = self.rpc("initialize", INIT_PARAMS)
        notif = self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert notif.status_code in (200, 202)
        return msg

    def tool_names(self) -> set[str]:
        msg = self.rpc("tools/list")
        return {t["name"] for t in msg["result"]["tools"]}

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, Any]:
        """(is_error, payload). payload: parsed JSON for success, text for errors."""
        msg = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        return _interpret(msg)


def _interpret(msg: dict[str, Any]) -> tuple[bool, Any]:
    if "error" in msg:
        return True, str(msg["error"].get("message", ""))
    result = msg["result"]
    text = "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    if result.get("isError"):
        return True, text
    if result.get("structuredContent") is not None:
        return False, result["structuredContent"]
    return False, json.loads(text)


@pytest.fixture
def mcp(http: TestClient) -> McpHttp:
    client = McpHttp(http)
    client.initialize()
    return client


# ------------------------------------------------------------------ auth (plan: Auth)


def test_503_when_token_not_configured(
    seeded_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app

    monkeypatch.delenv("MCP_TOKEN", raising=False)
    clear_settings_cache()
    with TestClient(app, base_url="http://localhost") as c:
        for headers in ({}, _auth(GOOD), _auth("")):
            resp = c.post(
                "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=headers
            )
            assert resp.status_code == 503


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer "},
        {"Authorization": f"Bearer {WRONG_SAME_LENGTH}"},
        {"Authorization": "Bearer wrong"},
        {"Authorization": f"Basic {GOOD}"},
        {"Authorization": GOOD},
        {"Authorization": f"Bearer {GOOD}x"},
        {"Authorization": f"Bearer {GOOD[:-1]}"},
    ],
)
def test_401_for_missing_or_wrong_token(http: TestClient, headers: dict[str, str]) -> None:
    resp = http.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INIT_PARAMS},
        headers={"Accept": "application/json, text/event-stream", **headers},
    )
    assert resp.status_code == 401


def test_401_also_for_get_and_delete(http: TestClient) -> None:
    assert http.get("/mcp").status_code == 401
    assert http.delete("/mcp").status_code == 401


def test_wrong_token_does_not_leak_data(http: TestClient) -> None:
    resp = http.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_overview", "arguments": {}},
        },
        headers={"Accept": "application/json, text/event-stream", **_auth("nope")},
    )
    assert resp.status_code == 401
    assert "readiness" not in resp.text


def test_correct_token_initializes(http: TestClient) -> None:
    msg = McpHttp(http).initialize()
    assert "result" in msg
    assert msg["result"]["serverInfo"]["name"]
    assert "tools" in msg["result"]["capabilities"]


def test_other_routes_unaffected_by_mcp_auth(http: TestClient) -> None:
    assert http.get("/health").status_code == 200


# ------------------------------------------------------------------ tools/list (D4, D5)


def test_lists_exactly_the_ten_tools(mcp: McpHttp) -> None:
    msg = mcp.rpc("tools/list")
    tools = msg["result"]["tools"]
    assert {t["name"] for t in tools} == ALL_TOOLS
    assert len(tools) == 10
    for t in tools:
        assert t["description"].strip()
        assert t["inputSchema"]["type"] == "object"


def test_write_tools_enabled_by_default(mcp: McpHttp) -> None:
    assert mcp.tool_names() >= WRITE_TOOLS


def _set_write_tools(engine: Engine, value: bool) -> None:
    with Session(engine) as s:
        set_setting(s, "mcp_write_tools", value)
        s.commit()


def test_write_tools_hidden_when_disabled(mcp: McpHttp, seeded_engine: Engine) -> None:
    _set_write_tools(seeded_engine, False)
    names = mcp.tool_names()
    assert names == ALL_TOOLS - WRITE_TOOLS
    assert len(names) == 7


def test_write_tools_uncallable_when_disabled(mcp: McpHttp, seeded_engine: Engine) -> None:
    _set_write_tools(seeded_engine, False)
    calls: dict[str, dict[str, Any]] = {
        "remember": {"key": "goal", "value": "x"},
        "save_plan": {"items": [], "replace_from": FUTURE},
        "request_health_check": {
            "kind": "checkin",
            "due_at": "2030-01-01T08:00:00+01:00",
            "reason": "r",
        },
    }
    for name, args in calls.items():
        is_error, _ = mcp.call(name, args)
        assert is_error, name
    with Session(seeded_engine) as s:
        assert s.scalar(select(func.count()).select_from(CoachMemory)) == 0
        # seed: 6 plan items; the failed save_plan(items=[]) must not have cleared any
        assert s.scalar(select(func.count()).select_from(PlanItem)) == 6


def test_read_tools_still_work_when_writes_disabled(mcp: McpHttp, seeded_engine: Engine) -> None:
    _set_write_tools(seeded_engine, False)
    is_error, payload = mcp.call("get_overview")
    assert not is_error
    assert isinstance(payload["readiness"], int)


def test_write_tools_can_be_reenabled(mcp: McpHttp, seeded_engine: Engine) -> None:
    _set_write_tools(seeded_engine, False)
    assert len(mcp.tool_names()) == 7
    _set_write_tools(seeded_engine, True)
    assert mcp.tool_names() == ALL_TOOLS


# ------------------------------------------------------------------ tools/call (D4, D7 proof)


def test_get_overview_returns_seed_data(mcp: McpHttp) -> None:
    """D7 (automatable part): the MCP client gets seed data for the example question."""
    is_error, out = mcp.call("get_overview")
    assert not is_error
    assert 5 <= out["readiness"] <= 99
    assert out["hrv_streak_days"] >= 3  # seed: HRV 47/45/43/41 (weekday-dependent baseline)


def test_get_days_returns_seed_data(mcp: McpHttp) -> None:
    is_error, out = mcp.call("get_days", {"days": 7})
    assert not is_error
    assert len(out["days"]) == 7
    assert out["days"][-1]["date"] == TODAY.isoformat()
    assert out["days"][-1]["hrv_ms"] == 41  # seed: today HRV


def test_validation_error_is_mcp_error(mcp: McpHttp) -> None:
    is_error, text = mcp.call("get_days", {"days": 31})
    assert is_error
    assert text


def test_unknown_tool_is_mcp_error(mcp: McpHttp) -> None:
    is_error, _ = mcp.call("does_not_exist", {})
    assert is_error


def test_extra_argument_is_mcp_error(mcp: McpHttp) -> None:
    is_error, _ = mcp.call("get_days", {"days": 3, "bogus": True})
    assert is_error


def test_locked_get_days_returns_tool_error_text(mcp: McpHttp, seeded_engine: Engine) -> None:
    with Session(seeded_engine) as s:
        set_setting(s, "share_daily_data", False)
        s.commit()
    is_error, text = mcp.call("get_days", {"days": 7})
    assert is_error
    assert LOCK_MESSAGE in text
    assert not any(ch.isdigit() for ch in text.replace("share_daily_data=false", ""))


def test_write_tool_commits(mcp: McpHttp, seeded_engine: Engine) -> None:
    is_error, _ = mcp.call("remember", {"key": "goal", "value": "Halbmarathon"})
    assert not is_error
    with Session(seeded_engine) as s:  # fresh session: proves the write was committed
        assert s.get(CoachMemory, "goal") is not None
    is_error, out = mcp.call("get_overview")
    assert out["goal"] == "Halbmarathon"


def test_failed_write_tool_leaves_no_partial_state(mcp: McpHttp, seeded_engine: Engine) -> None:
    is_error, _ = mcp.call(
        "save_plan",
        {
            "items": [
                {
                    "date": FUTURE,
                    "time": "07:00",
                    "title": "ok",
                    "minutes": 30,
                    "type": "Training",
                },
                {
                    "date": FUTURE,
                    "time": "99:99",
                    "title": "bad",
                    "minutes": 30,
                    "type": "Training",
                },
            ],
            "replace_from": TOMORROW,
        },
    )
    assert is_error
    with Session(seeded_engine) as s:
        assert s.scalar(select(func.count()).select_from(PlanItem)) == 6


def test_save_plan_collision_reported_without_calendar_titles(mcp: McpHttp) -> None:
    """D3 via MCP: today's 08:30-10:00 'Vorlesung' (seed) blocks a 09:00 item."""
    is_error, out = mcp.call(
        "save_plan",
        {
            "items": [
                {
                    "date": TODAY.isoformat(),
                    "time": "09:00",
                    "title": "Lauf",
                    "minutes": 30,
                    "type": "Training",
                }
            ],
            "replace_from": TODAY.isoformat(),
        },
    )
    assert not is_error
    assert len(out["rejected"]) == 1
    assert out["saved"] == []
    assert "Vorlesung" not in json.dumps(out)


# ------------------------------------------------------------------ hardening (fix round 1)


@pytest.mark.parametrize("token", ["short", "x" * 31])
def test_token_shorter_than_32_chars_counts_as_unset(
    seeded_engine: Engine, monkeypatch: pytest.MonkeyPatch, token: str
) -> None:
    from app.main import app

    monkeypatch.setenv("MCP_TOKEN", token)
    clear_settings_cache()
    with TestClient(app, base_url="http://localhost") as c:
        resp = c.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers=_auth(token),
        )
        assert resp.status_code == 503


def test_token_of_exactly_32_chars_works(
    seeded_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app

    token = "t" * 32
    monkeypatch.setenv("MCP_TOKEN", token)
    clear_settings_cache()
    with TestClient(app, base_url="http://localhost") as c:
        resp = c.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={
                **_auth(token),
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 200, resp.text


def test_failed_auth_is_logged_with_metadata_only(
    http: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    secret_attempt = "super-secret-attempt-value"  # noqa: S105
    with caplog.at_level(logging.DEBUG):
        resp = http.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={**_auth(secret_attempt), "X-Other": "header-value-xyz"},
        )
    assert resp.status_code == 401
    records = [r for r in caplog.records if "MCP auth failed" in r.getMessage()]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert "/mcp" in records[0].getMessage()
    assert secret_attempt not in caplog.text
    assert "header-value-xyz" not in caplog.text
    assert GOOD not in caplog.text


def test_body_limit_is_256_kb(mcp: McpHttp) -> None:
    big = {"jsonrpc": "2.0", "id": 99, "method": "ping", "params": {"pad": "a" * (257 * 1024)}}
    resp = mcp.post(big)
    assert resp.status_code == 413, resp.status_code


def test_tool_arguments_and_results_never_reach_logs(
    mcp: McpHttp, caplog: pytest.LogCaptureFixture
) -> None:
    marker = "MARKER-7f3a9c-do-not-log"
    with caplog.at_level(logging.DEBUG):
        is_error, _ = mcp.call("remember", {"key": "note", "value": marker})
        assert not is_error
        is_error, days = mcp.call("get_days", {"days": 7})
        assert not is_error
    assert marker not in caplog.text
    numbers = {
        str(v)
        for day in days["days"]
        for v in day.values()
        if isinstance(v, float) and len(str(v)) >= 4
    }
    assert numbers, "expected rounded floats in get_days output"
    for n in numbers:
        assert n not in caplog.text, f"value {n} leaked into logs"


def test_noisy_loggers_pinned_to_warning(http: TestClient) -> None:
    for name in ("mcp", "sse_starlette", "httpx2"):
        assert logging.getLogger(name).getEffectiveLevel() >= logging.WARNING


def test_allowed_hosts_enable_host_check(
    seeded_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app

    monkeypatch.setenv("MCP_TOKEN", GOOD)
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "baseline.example:*, localhost")
    clear_settings_cache()
    body = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    headers = {
        **_auth(),
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    with TestClient(app, base_url="http://localhost") as c:
        assert c.post("/mcp", json=body, headers=headers).status_code == 200
        bad = c.post("/mcp", json=body, headers={**headers, "Host": "evil.example"})
        assert bad.status_code == 421, bad.status_code  # SDK: invalid Host header
        good = c.post("/mcp", json=body, headers={**headers, "Host": "baseline.example:8443"})
        assert good.status_code == 200


def test_host_check_is_off_by_default(http: TestClient) -> None:
    resp = http.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={
            **_auth(),
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Host": "any.example",
        },
    )
    assert resp.status_code == 200, resp.text


# ------------------------------------------------------------------ stdio (D4)


def _stdio(db_url: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Send ``messages`` one by one, waiting for the reply of every request (stdin stays
    open until all replies arrived; closing it early may cancel in-flight requests).

    Deterministic start-up: after ``notifications/initialized`` a ``ping`` request is sent and
    its reply awaited before the next message, so the server has processed the notification
    (a request racing ahead of it fails with "before initialization"). The ping reply is part
    of the returned list (id ``"sync-ping"``). Server stderr goes to a temp file that is
    included in every assertion message.
    """
    env = {k: v for k, v in os.environ.items() if k != "MCP_TOKEN"}
    env["DATABASE_URL"] = db_url
    with tempfile.TemporaryFile("w+") as err:
        proc = subprocess.Popen(
            [sys.executable, "-m", "app.mcp_server", "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=err,
            text=True,
            cwd=SERVER_DIR,
            env=env,
        )
        assert proc.stdin is not None
        assert proc.stdout is not None
        lines: queue.Queue[str] = queue.Queue()

        def pump() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                lines.put(line)
            lines.put("")

        threading.Thread(target=pump, daemon=True).start()

        def stderr_text() -> str:
            err.flush()
            err.seek(0)
            return err.read()[-2000:]

        replies: list[dict[str, Any]] = []

        def send(message: dict[str, Any]) -> None:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            if "id" not in message:
                return
            while True:
                try:
                    line = lines.get(timeout=60)
                except queue.Empty:
                    raise AssertionError(
                        f"no reply to {message!r} within 60 s; stderr: {stderr_text()}"
                    ) from None
                assert line, f"stdout closed before reply to {message!r}; stderr: {stderr_text()}"
                if line.strip():
                    reply = json.loads(line)  # stdout carries protocol messages only
                    replies.append(reply)
                    if reply.get("id") == message["id"]:
                        break

        try:
            for message in messages:
                send(message)
                if message.get("method") == "notifications/initialized":
                    send({"jsonrpc": "2.0", "id": "sync-ping", "method": "ping"})
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
    return replies


def test_stdio_initialize_and_tools_list(seeded_engine: Engine, db_url: str) -> None:
    replies = _stdio(
        db_url,
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INIT_PARAMS},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_overview", "arguments": {}},
            },
        ],
    )
    by_id = {r["id"]: r for r in replies if "id" in r}
    assert "result" in by_id[1], f"initialize failed: {by_id[1]}"
    assert by_id[1]["result"]["serverInfo"]["name"], by_id[1]
    assert "result" in by_id["sync-ping"], f"ping failed: {by_id['sync-ping']}"
    assert "result" in by_id[2], f"tools/list failed: {by_id[2]}"
    assert {t["name"] for t in by_id[2]["result"]["tools"]} == ALL_TOOLS, by_id[2]
    is_error, out = _interpret(by_id[3])
    assert not is_error, f"get_overview failed: {by_id[3]}"
    assert 5 <= out["readiness"] <= 99 or out["readiness"] is None, out


def test_stdio_needs_no_bearer_token(seeded_engine: Engine, db_url: str) -> None:
    """stdio is the local-development transport: no MCP_TOKEN involved (plan)."""
    replies = _stdio(
        db_url, [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INIT_PARAMS}]
    )
    assert replies, "no reply from the stdio server"
    assert "result" in replies[0], f"initialize failed: {replies[0]}"
