"""H2 (plan M8, ADR 0007): ``GET /api/export`` returns a ZIP with one JSON file per table.

Secrets are not exported: push subscription keys and endpoint paths, raw payload bodies.
Data is synthetic; no network access.
"""

from __future__ import annotations

import io
import json
import logging
import zipfile
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import PushSubscription, RawPayload, Setting

SECRET_KEY = "synthetic-p256dh-secret-value"  # noqa: S105
SECRET_AUTH = "synthetic-auth-secret-value"  # noqa: S105
ENDPOINT = "https://push.example.test/send/synthetic-capability-token"
RAW_MARKER = "synthetic-raw-body-marker"


@pytest.fixture
def populated(session: Session, seeded: Any) -> None:
    session.add(
        PushSubscription(endpoint=ENDPOINT, keys={"p256dh": SECRET_KEY, "auth": SECRET_AUTH})
    )
    session.add(
        RawPayload(
            source="hae",
            received_at=datetime(2026, 12, 1, tzinfo=UTC),
            body={"marker": RAW_MARKER},
            status="processed",
            processed_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
    )
    session.add(Setting(key="share_daily_data", value=True))
    session.commit()


def _open(resp_content: bytes) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(resp_content))


def test_export_contains_every_table(api: TestClient, populated: None) -> None:
    resp = api.get("/api/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    zf = _open(resp.content)
    names = set(zf.namelist())
    assert {f"{t}.json" for t in Base.metadata.tables} <= names
    assert "manifest.json" in names
    assert zf.testzip() is None


def test_export_headers(api: TestClient, populated: None) -> None:
    resp = api.get("/api/export")
    disposition = resp.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert "baseline-export-" in disposition and ".zip" in disposition
    assert resp.headers["cache-control"] == "no-store"


def test_export_rows_match_database(api: TestClient, populated: None) -> None:
    zf = _open(api.get("/api/export").content)
    manifest = json.loads(zf.read("manifest.json"))
    for table in Base.metadata.tables:
        rows = json.loads(zf.read(f"{table}.json"))
        assert isinstance(rows, list)
        assert manifest["row_counts"][table] == len(rows)
    samples = json.loads(zf.read("samples.json"))
    assert samples
    first = samples[0]
    assert {"metric", "start", "value", "source", "source_id"} <= set(first)
    assert first["start"].endswith("Z")
    assert json.loads(zf.read("daily_summary.json"))
    assert json.loads(zf.read("plan_items.json"))


def test_export_has_no_secrets(api: TestClient, populated: None) -> None:
    resp = api.get("/api/export")
    zf = _open(resp.content)
    blob = b"".join(zf.read(n) for n in zf.namelist())
    for secret in (SECRET_KEY, SECRET_AUTH, "synthetic-capability-token", RAW_MARKER):
        assert secret.encode() not in blob
    push = json.loads(zf.read("push_subscriptions.json"))
    assert push == [{"created_at": push[0]["created_at"], "endpoint_host": "push.example.test"}]
    raw = json.loads(zf.read("raw_payloads.json"))
    assert len(raw) == 1
    assert "body" not in raw[0]
    assert raw[0]["source"] == "hae"
    assert raw[0]["status"] == "processed"


def test_export_on_empty_database(empty_api: TestClient) -> None:
    zf = _open(empty_api.get("/api/export").content)
    assert json.loads(zf.read("samples.json")) == []


def test_export_requires_auth(app_client: TestClient, seeded: Any) -> None:
    assert app_client.get("/api/export").status_code == 401
    bad = app_client.get("/api/export", headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401


def test_export_works_with_session_cookie(cookie_client: TestClient, seeded: Any) -> None:
    resp = cookie_client.get("/api/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"


def test_export_logs_no_values(
    api: TestClient, populated: None, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        assert api.get("/api/export").status_code == 200
    text = caplog.text
    for secret in (SECRET_KEY, SECRET_AUTH, RAW_MARKER, "synthetic-capability-token"):
        assert secret not in text


def test_export_temp_file_is_removed(
    api: TestClient, populated: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    export_dir = tmp_path
    assert api.get("/api/export").status_code == 200
    assert list(export_dir.glob("baseline-export-*")) == []
