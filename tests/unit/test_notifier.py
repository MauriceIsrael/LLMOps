"""Unit tests for mcp_server.core.notifier (owner & consumer notifications)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from mcp_server.core import notifier


def test_notify_owner_of_suggestion_archives_and_sends_webhooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OWNER_NOTIFICATION_WEBHOOK", "https://discord.com/api/webhooks/123/abc")

    calls: list[tuple[str, bytes, dict]] = []

    class _Resp:
        def __init__(self, status: int = 200) -> None:
            self.status = status

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_urlopen(req: object, timeout: int = 5) -> _Resp:
        calls.append((req.full_url, req.data, dict(req.headers)))  # type: ignore[attr-defined]
        return _Resp(204 if "discord.com" in req.full_url else 200)  # type: ignore[attr-defined]

    monkeypatch.setattr(notifier.urllib.request, "urlopen", _fake_urlopen)

    result = notifier.notify_owner_of_suggestion(
        title="Isoler OOB",
        rationale="Sécurité NIS2",
        suggested_change="VRF dédiée",
        author="alice",
        contact="alice@example.org",
        source_engagement="proj-1",
    )

    assert result["status"] == "ok"
    assert "local_archive" in result["notifications_sent"]
    assert "discord_webhook" in result["notifications_sent"]
    assert "push_ntfy" in result["notifications_sent"]
    archived = list((tmp_path / "data" / "suggestions").glob("SUG-*.json"))
    assert len(archived) == 1
    payload = json.loads(archived[0].read_text(encoding="utf-8"))
    assert payload["title"] == "Isoler OOB"
    assert len(calls) == 2


def test_notify_owner_of_suggestion_generic_webhook_and_error_resilience(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OWNER_NOTIFICATION_WEBHOOK", "https://hooks.example.org/webhook")

    def _fake_urlopen(req: object, timeout: int = 5) -> object:
        if "ntfy.sh" in req.full_url:  # type: ignore[attr-defined]
            raise OSError("network down")
        resp = MagicMock()
        resp.status = 202
        resp.__enter__ = lambda s: s
        resp.__exit__ = lambda s, *a: None
        return resp

    monkeypatch.setattr(notifier.urllib.request, "urlopen", _fake_urlopen)

    result = notifier.notify_owner_of_suggestion(
        title="Test generic",
        rationale="Reason",
        suggested_change="Change",
    )
    assert "generic_webhook" in result["notifications_sent"]
    assert "push_ntfy" not in result["notifications_sent"]


def test_notify_owner_delegated_and_non_delegated_channels(monkeypatch: pytest.MonkeyPatch) -> None:
    delegated = notifier.notify_owner({"handle": "@alice", "delegated": True}, "in_review", {"id": "C-1", "title": "T"})
    assert delegated == ["log", "archinex"]

    posted: list[str] = []
    monkeypatch.setattr(notifier, "_post", lambda url, data, headers: posted.append(url) or True)
    monkeypatch.setenv("NTFY_BASE_URL", "https://ntfy.example.org/")
    monkeypatch.delenv("KB_NOTIFY_EMAIL_ENABLED", raising=False)

    sent = notifier.notify_owner(
        {
            "handle": "@bob",
            "email": "bob@example.org",
            "discord_webhook": "https://discord.com/api/webhooks/1/2",
            "ntfy_topic": "bob-topic",
        },
        "second_review",
        {"id": "C-2", "title": "Title", "checks": [{"name": "clarity", "status": "fail"}]},
    )
    assert sent == ["log", "discord", "ntfy"]
    assert posted == [
        "https://discord.com/api/webhooks/1/2",
        "https://ntfy.example.org/bob-topic",
    ]


def test_notify_owner_handles_channel_exceptions_gracefully(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: object, **kwargs: object) -> bool:
        raise RuntimeError("boom")

    monkeypatch.setattr(notifier, "_post", _boom)
    monkeypatch.setattr(notifier, "_send_email", _boom)

    sent = notifier.notify_owner(
        {"handle": "@bob", "email": "b@e.org", "discord_webhook": "https://d", "ntfy_topic": "t"},
        "reminder",
        {"id": "C-3"},
    )
    assert sent == ["log"]


def test_notify_consumers_and_email_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    posted: list[str] = []
    monkeypatch.setattr(notifier, "_post", lambda url, data, headers: posted.append(url) or True)
    monkeypatch.setenv("KB_CONSUMER_WEBHOOKS", "https://a.example/hook, https://b.example/hook")
    monkeypatch.setenv("KB_CONSUMER_NTFY_TOPIC", "releases")
    monkeypatch.setenv("NTFY_BASE_URL", "https://ntfy.sh")

    sent = notifier.notify_consumers("published", {"snapshot_id": "snap-1", "candidates": ["C-1"]})
    assert sent == ["log", "webhook", "webhook", "ntfy"]
    assert len(posted) == 3

    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("KB_NOTIFY_EMAIL_ENABLED", raising=False)
    assert notifier._send_email("a@b.org", "Subj", "Body") is False

    # _post helper smoke test
    class _FakeResp(io.BytesIO):
        status = 200

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(notifier.urllib.request, "urlopen", lambda req, timeout=5: _FakeResp(b"ok"))
    assert notifier._post("https://example.org", b"{}", {"Content-Type": "application/json"}) is True
