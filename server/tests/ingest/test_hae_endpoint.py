"""``POST /ingest/hae`` (plan M2 C1, C2, C3, C6; brief §7.1).

Contract from docs/loop/m2-plan.md: Bearer ``INGEST_TOKEN`` (``hmac.compare_digest``)
→ 401 on mismatch, 503 when no token is configured (never open), body limit
``INGEST_MAX_BYTES`` → 413, invalid JSON → 400, otherwise the raw body is stored in
``raw_payloads`` and ``202 {"status": "accepted", "id": …}`` is returned; parsing runs
as a FastAPI background task in its own session (TestClient runs it synchronously
before returning). Token values are synthetic.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import DailySummary, RawPayload, Sample, SleepSession, Workout
from tests.ingest.helpers import TEST_TOKEN, load_fixture

URL = "/ingest/hae"
AUTH = {"Authorization": f"Bearer {TEST_TOKEN}"}


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("INGEST_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()
    return TEST_TOKEN


def _count(session: Session, model: type[Any]) -> int:
    session.expire_all()
    return int(session.execute(select(func.count()).select_from(model)).scalar_one())


def _post(client: TestClient, payload: Any, headers: dict[str, str] | None = None) -> Any:
    return client.post(URL, json=payload, headers=AUTH if headers is None else headers)


# --- auth -----------------------------------------------------------------------------


def test_503_when_ingest_token_not_configured(client: TestClient, session: Session) -> None:
    r = _post(client, load_fixture("metrics_v2.json"))

    assert r.status_code == 503
    assert _count(session, RawPayload) == 0


def test_503_when_ingest_token_empty(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_TOKEN", "")
    get_settings.cache_clear()

    r = client.post(URL, json={"data": {}}, headers={"Authorization": "Bearer "})

    assert r.status_code == 503
    assert _count(session, RawPayload) == 0


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Bearer {TEST_TOKEN}x"},
        {"Authorization": f"Bearer {TEST_TOKEN[:-1]}"},
        {"Authorization": f"Basic {TEST_TOKEN}"},
        {"Authorization": TEST_TOKEN},
    ],
)
def test_401_on_missing_or_wrong_token(
    client: TestClient, session: Session, token: str, headers: dict[str, str]
) -> None:
    r = _post(client, load_fixture("metrics_v2.json"), headers=headers)

    assert r.status_code == 401
    assert _count(session, RawPayload) == 0
    assert _count(session, Sample) == 0


# --- C3: fast accept, raw storage, background processing -----------------------------


def test_202_accepted_with_raw_payload_id(client: TestClient, session: Session, token: str) -> None:
    payload = load_fixture("metrics_v2.json")

    r = _post(client, payload)

    assert r.status_code == 202
    body = r.json()
    assert body["status"] == "accepted"
    assert isinstance(body["id"], int)
    session.expire_all()
    raw = session.get(RawPayload, body["id"])
    assert raw is not None
    assert raw.source == "hae"
    assert raw.body == payload


def test_background_processing_imports_rows(
    client: TestClient, session: Session, token: str
) -> None:
    r = _post(client, load_fixture("combined_example.json"))
    assert r.status_code == 202

    assert _count(session, Sample) == 2  # hrv + steps
    assert _count(session, Workout) == 1
    session.expire_all()
    w = session.scalars(select(Workout)).one()
    assert w.source_id == "3F1B6C2A-9D4E-4A7B-8C11-2E5F0A9B7D10"


def test_processed_payload_gets_marker(client: TestClient, session: Session, token: str) -> None:
    assert _post(client, load_fixture("combined_example.json")).status_code == 202

    session.expire_all()
    raw = session.scalars(select(RawPayload)).one()
    assert raw.status == "processed"
    assert raw.processed_at is not None


def test_failed_processing_marks_payload_failed(
    client: TestClient, session: Session, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr("app.ingest.routes_hae.process_hae_payload", boom)
    assert _post(client, load_fixture("combined_example.json")).status_code == 202

    session.expire_all()
    raw = session.scalars(select(RawPayload)).one()
    assert raw.status == "failed"
    assert raw.processed_at is not None
    assert _count(session, Sample) == 0


def test_endpoint_imports_metrics_and_sleep(
    client: TestClient, session: Session, token: str
) -> None:
    assert _post(client, load_fixture("metrics_v2.json")).status_code == 202
    assert _post(client, load_fixture("workouts_v2.json")).status_code == 202

    assert _count(session, Sample) == 8
    assert _count(session, SleepSession) == 1
    assert _count(session, Workout) == 2


def test_endpoint_recomputes_daily_summary(
    client: TestClient, session: Session, token: str
) -> None:
    assert _post(client, load_fixture("metrics_v2.json")).status_code == 202

    session.expire_all()
    row = session.get(DailySummary, date(2025, 1, 14))
    assert row is not None
    assert row.steps == 1320 + 1185 + 412
    assert row.sleep_h == pytest.approx(7.25)


# --- C2 via the endpoint ---------------------------------------------------------------


def test_repeated_post_creates_no_duplicates(
    client: TestClient, session: Session, token: str
) -> None:
    for _ in range(3):
        assert _post(client, load_fixture("combined_example.json")).status_code == 202

    assert _count(session, Sample) == 2
    assert _count(session, Workout) == 1
    # Every request is kept raw (replay/debug).
    assert _count(session, RawPayload) == 3


# --- C3: invalid input ---------------------------------------------------------------


@pytest.mark.parametrize("body", [b"{not json", b"", b'{"data": '])
def test_400_on_invalid_json(client: TestClient, session: Session, token: str, body: bytes) -> None:
    r = client.post(URL, content=body, headers={**AUTH, "Content-Type": "application/json"})

    assert r.status_code == 400
    assert _count(session, Sample) == 0


def _body_of_size(size: int) -> bytes:
    """A valid JSON object of exactly ``size`` bytes."""
    base = b'{"data":{},"pad":""}'
    body = base[:-2] + b"x" * (size - len(base)) + base[-2:]
    assert len(body) == size
    json.loads(body)
    return body


def test_413_when_body_exceeds_limit(
    client: TestClient, session: Session, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_MAX_BYTES", "200")
    get_settings.cache_clear()

    r = client.post(
        URL,
        content=_body_of_size(201),
        headers={**AUTH, "Content-Type": "application/json"},
    )

    assert r.status_code == 413
    assert _count(session, RawPayload) == 0


def test_body_exactly_at_limit_is_accepted(
    client: TestClient, session: Session, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_MAX_BYTES", "200")
    get_settings.cache_clear()

    r = client.post(
        URL,
        content=_body_of_size(200),
        headers={**AUTH, "Content-Type": "application/json"},
    )

    assert r.status_code == 202
    assert _count(session, RawPayload) == 1


def test_default_max_bytes_is_10_mb() -> None:
    assert get_settings().ingest_max_bytes == 10_000_000


# --- raw payload survives failed processing -------------------------------------------


@pytest.fixture
def lenient_client(engine: Engine) -> Iterator[TestClient]:
    """Like ``client`` but does not re-raise exceptions from background tasks."""
    from app.db.session import get_session
    from app.main import app

    def override_get_session() -> Iterator[Session]:
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = override_get_session
    try:
        with TestClient(app, raise_server_exceptions=False) as c:
            yield c
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "payload",
    [
        {"data": "not-an-object"},
        {"unexpected": True},
        {
            "data": {
                "metrics": [
                    {
                        "name": "step_count",
                        "units": "count",
                        "data": [{"date": "not a date", "qty": 1, "source": "x"}],
                    }
                ]
            }
        },
    ],
)
def test_raw_payload_stored_even_if_processing_fails(
    lenient_client: TestClient, session: Session, token: str, payload: dict[str, Any]
) -> None:
    r = lenient_client.post(URL, json=payload, headers=AUTH)

    assert r.status_code == 202
    session.expire_all()
    [raw] = list(session.scalars(select(RawPayload)))
    assert raw.body == payload
    assert _count(session, Sample) == 0


def test_deeply_nested_json_is_400(client: TestClient, session: Session, token: str) -> None:
    depth = 100_000
    body = b"[" * depth + b"]" * depth

    r = client.post(URL, content=body, headers={**AUTH, "Content-Type": "application/json"})

    assert r.status_code == 400
    assert _count(session, RawPayload) == 0
