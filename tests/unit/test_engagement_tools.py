"""Unit tests for mcp_server.engagement.tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from mcp_server.engagement import tools as eng_tools


class _StubRepo:
    """In-memory stub for ElicitationRepository."""

    def __init__(
        self,
        *,
        board: list[dict[str, Any]] | None = None,
        trajectory: list[dict[str, Any]] | None = None,
        statements: list[dict[str, Any]] | None = None,
        conflicts: list[dict[str, Any]] | None = None,
        questions: list[dict[str, Any]] | None = None,
        uncertainties: list[dict[str, Any]] | None = None,
        error: Exception | None = None,
    ) -> None:
        self._board = board or []
        self._trajectory = trajectory or []
        self._statements = statements or []
        self._conflicts = conflicts or []
        self._questions = questions or []
        self._uncertainties = uncertainties or []
        self._error = error
        self.closed = False

    def _maybe_raise(self) -> None:
        if self._error is not None:
            raise self._error

    def get_subjects_maturity_board(self, engagement: str) -> list[dict[str, Any]]:
        self._maybe_raise()
        return list(self._board)

    def get_subject_trajectory(self, engagement: str, subject: str) -> list[dict[str, Any]]:
        self._maybe_raise()
        return list(self._trajectory)

    def get_active_statements(self, engagement: str) -> list[dict[str, Any]]:
        self._maybe_raise()
        return list(self._statements)

    def get_conflicts(self, engagement: str, status: str = "open") -> list[dict[str, Any]]:
        self._maybe_raise()
        return [c for c in self._conflicts if c.get("status", "open") == status]

    def get_open_questions(self, engagement: str) -> list[dict[str, Any]]:
        self._maybe_raise()
        return list(self._questions)

    def get_uncertainties(self, engagement: str) -> list[dict[str, Any]]:
        self._maybe_raise()
        return list(self._uncertainties)

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def allow_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eng_tools, "authorise_action", lambda eng, action: None)


def _patch_repo(monkeypatch: pytest.MonkeyPatch, repo: _StubRepo) -> None:
    monkeypatch.setattr(eng_tools, "_get_repo", lambda engagement=None, db_path=None: repo)


# --- Helpers -------------------------------------------------------------------------------------


def test_mermaid_label_handles_empty_quotes_newlines_and_truncation() -> None:
    assert eng_tools._mermaid_label("") == '""'
    assert eng_tools._mermaid_label('Line "one"\nLine two') == "\"Line 'one' Line two\""
    long_text = "a" * 60
    truncated = eng_tools._mermaid_label(long_text, max_len=10)
    assert truncated == f'"{"a" * 9}…"'


def test_get_repo_uses_explicit_db_path_or_engagement_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    created: list[Path] = []

    class _FakeRepo:
        def __init__(self, db_path: Path) -> None:
            created.append(db_path)

    monkeypatch.setattr(eng_tools, "ElicitationRepository", _FakeRepo)
    monkeypatch.setattr(eng_tools, "get_engagement_path", lambda eng_id: tmp_path / f"{eng_id}.lbug")

    explicit = tmp_path / "custom.lbug"
    eng_tools._get_repo(engagement="alpha", db_path=explicit)
    eng_tools._get_repo(engagement="alpha")
    assert created == [explicit, tmp_path / "alpha.lbug"]


# --- Missing engagement guard across all tools ---------------------------------------------------


def test_tools_return_invalid_argument_when_no_engagement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eng_tools, "resolve_engagement", lambda engagement=None: None)

    for res in (
        eng_tools.get_subject("net"),
        eng_tools.get_subject_trajectory("net"),
        eng_tools.get_board(),
        eng_tools.get_statements(),
        eng_tools.get_conflicts(),
        eng_tools.get_open_questions(),
        eng_tools.get_diagram_graph(),
        eng_tools.get_dangling_references(),
        eng_tools.get_render_payload(),
        eng_tools.get_engagement_export(),
        eng_tools.query_graph("MATCH (n) RETURN n"),
    ):
        assert res["status"] == "invalid_argument"


# --- get_subject & get_subject_trajectory --------------------------------------------------------


def test_get_subject_found_missing_validation_and_errors(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    assert eng_tools.get_subject("", engagement="eng-1")["status"] == "invalid_argument"

    repo = _StubRepo(board=[{"subject": "transport", "level": "L2_decomposed"}])
    _patch_repo(monkeypatch, repo)
    found = eng_tools.get_subject("transport", engagement="eng-1")
    assert found["status"] == "ok" and found["count"] == 1 and found["data"]["subject"] == "transport"
    assert repo.closed

    missing = eng_tools.get_subject("unknown", engagement="eng-1")
    assert missing["status"] == "not_found"

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError("no db")))
    assert eng_tools.get_subject("transport", engagement="eng-1")["status"] == "not_found"

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("boom")))
    assert eng_tools.get_subject("transport", engagement="eng-1")["status"] == "error"


def test_get_subject_trajectory_paths(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    assert eng_tools.get_subject_trajectory("", engagement="eng-1")["status"] == "invalid_argument"

    repo = _StubRepo(trajectory=[{"step": 1, "level": "L1_framed"}])
    _patch_repo(monkeypatch, repo)
    res = eng_tools.get_subject_trajectory("transport", engagement="eng-1")
    assert res["status"] == "ok" and len(res["data"]) == 1 and repo.closed

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError("missing")))
    res_nf = eng_tools.get_subject_trajectory("transport", engagement="eng-1")
    assert res_nf["status"] == "ok" and res_nf["data"] == []

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("db fail")))
    assert eng_tools.get_subject_trajectory("transport", engagement="eng-1")["status"] == "error"


# --- get_board, get_statements, get_conflicts, get_open_questions --------------------------------


def test_get_board_paths(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    repo = _StubRepo(board=[{"subject": "s1", "level": "L3_specified"}])
    _patch_repo(monkeypatch, repo)
    res = eng_tools.get_board(engagement="eng-1")
    assert res["status"] == "ok" and res["count"] == 1 and repo.closed

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError()))
    assert eng_tools.get_board(engagement="eng-1")["data"] == []

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("err")))
    assert eng_tools.get_board(engagement="eng-1")["status"] == "error"


def test_get_statements_filters_and_errors(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    stmts = [
        {"id": "ST-1", "subject": "net", "section": "sec-a", "status": "active"},
        {"id": "ST-2", "subject": "net", "section": "sec-b", "status": "contested"},
        {"id": "ST-3", "subject": "iam", "section": "sec-a", "status": "active"},
    ]
    _patch_repo(monkeypatch, _StubRepo(statements=stmts))

    assert len(eng_tools.get_statements(engagement="eng-1")["data"]) == 3
    assert [s["id"] for s in eng_tools.get_statements(engagement="eng-1", subject="net")["data"]] == ["ST-1", "ST-2"]
    assert [s["id"] for s in eng_tools.get_statements(engagement="eng-1", section="sec-a")["data"]] == ["ST-1", "ST-3"]
    assert [s["id"] for s in eng_tools.get_statements(engagement="eng-1", status="contested")["data"]] == ["ST-2"]
    filtered = eng_tools.get_statements(engagement="eng-1", subject="net", section="sec-a", status="active")
    assert [s["id"] for s in filtered["data"]] == ["ST-1"]

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError()))
    assert eng_tools.get_statements(engagement="eng-1")["data"] == []

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("err")))
    assert eng_tools.get_statements(engagement="eng-1")["status"] == "error"


def test_get_conflicts_paths(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    _patch_repo(
        monkeypatch,
        _StubRepo(conflicts=[{"id": "C-1", "status": "open"}, {"id": "C-2", "status": "arbitrated"}]),
    )
    assert [c["id"] for c in eng_tools.get_conflicts(engagement="eng-1")["data"]] == ["C-1"]
    assert [c["id"] for c in eng_tools.get_conflicts(engagement="eng-1", status="arbitrated")["data"]] == ["C-2"]

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError()))
    assert eng_tools.get_conflicts(engagement="eng-1")["data"] == []

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("err")))
    assert eng_tools.get_conflicts(engagement="eng-1")["status"] == "error"


def test_get_open_questions_paths(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    _patch_repo(
        monkeypatch,
        _StubRepo(
            questions=[
                {"id": "Q-1", "routed_to": "security-architect"},
                {"id": "Q-2", "routed_to": "chief-architect"},
            ]
        ),
    )
    assert len(eng_tools.get_open_questions(engagement="eng-1")["data"]) == 2
    by_role = eng_tools.get_open_questions(engagement="eng-1", role="security-architect")
    assert [q["id"] for q in by_role["data"]] == ["Q-1"]

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError()))
    assert eng_tools.get_open_questions(engagement="eng-1")["data"] == []

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("err")))
    assert eng_tools.get_open_questions(engagement="eng-1")["status"] == "error"


# --- get_diagram_graph, get_dangling_references, get_render_payload, export ----------------------


def test_get_diagram_graph_populated_empty_and_errors(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    _patch_repo(monkeypatch, _StubRepo(board=[], statements=[]))
    empty = eng_tools.get_diagram_graph(engagement="eng-1", format="mermaid")
    assert empty["status"] == "ok" and empty["count"] == 0 and empty["data"]["mermaid"] == "flowchart TD"

    _patch_repo(
        monkeypatch,
        _StubRepo(
            board=[{"subject": "core", "level": "L3_specified"}],
            statements=[{"id": "ST-1", "subject": "core", "predicate": "uses", "value": 'HSM "FIPS"'}],
        ),
    )
    res = eng_tools.get_diagram_graph(engagement="eng-1", format="mermaid")
    assert res["status"] == "ok" and res["count"] == 1
    assert "core" in res["data"]["mermaid"]
    assert "node_t_0" in res["data"]["mermaid"]
    assert len(res["data"]["edges"]) == 1

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError()))
    nf = eng_tools.get_diagram_graph(engagement="eng-1")
    assert nf["status"] == "ok" and nf["count"] == 0 and nf["data"]["nodes"] == []

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("err")))
    assert eng_tools.get_diagram_graph(engagement="eng-1")["status"] == "error"


def test_get_dangling_references_paths(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    _patch_repo(
        monkeypatch,
        _StubRepo(
            statements=[
                {
                    "id": "ST-1",
                    "based_on": [
                        {"id": "ADR-0001", "resolved": True},
                        {"id": "REF-MISSING-1", "resolved": False, "note": "missing asset"},
                        {"id": "REF-MISSING-2", "resolved": False},
                    ],
                }
            ]
        ),
    )
    res = eng_tools.get_dangling_references(engagement="eng-1")
    assert res["status"] == "ok" and len(res["data"]) == 2
    assert res["data"][0]["note"] == "missing asset"
    assert "not present in the knowledge base" in res["data"][1]["note"]

    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError()))
    assert eng_tools.get_dangling_references(engagement="eng-1")["data"] == []

    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("err")))
    assert eng_tools.get_dangling_references(engagement="eng-1")["status"] == "error"


def test_get_render_payload_final_provisional_and_errors(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    # Final: no open conflicts and all subjects ripe (L3+)
    _patch_repo(
        monkeypatch,
        _StubRepo(
            board=[{"subject": "core", "level": "L3_specified"}],
            statements=[{"id": "ST-1"}],
            conflicts=[],
            uncertainties=[],
        ),
    )
    final_res = eng_tools.get_render_payload(engagement="eng-1")
    assert final_res["data"]["status"] == "final"
    assert final_res["data"]["is_provisional"] is False
    assert final_res["data"]["unripe_subjects"] == []

    # Provisional: unripe subject + open conflict
    _patch_repo(
        monkeypatch,
        _StubRepo(
            board=[{"subject": "edge", "level": "L1_framed"}],
            statements=[],
            conflicts=[{"id": "C-1", "status": "open"}],
            uncertainties=[{"id": "U-1"}],
        ),
    )
    prov_res = eng_tools.get_render_payload(engagement="eng-1")
    assert prov_res["data"]["status"] == "provisional"
    assert prov_res["data"]["is_provisional"] is True
    assert prov_res["data"]["unripe_subjects"] == ["edge"]

    # FileNotFoundError returns empty provisional payload
    _patch_repo(monkeypatch, _StubRepo(error=FileNotFoundError()))
    nf_res = eng_tools.get_render_payload(engagement="eng-1")
    assert nf_res["status"] == "ok" and nf_res["data"]["is_provisional"] is True

    # Generic error
    _patch_repo(monkeypatch, _StubRepo(error=RuntimeError("boom")))
    assert eng_tools.get_render_payload(engagement="eng-1")["status"] == "error"


def test_get_engagement_export_aggregates_all_sections(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    _patch_repo(
        monkeypatch,
        _StubRepo(
            board=[{"subject": "core", "level": "L3_specified"}],
            statements=[{"id": "ST-1", "subject": "core", "predicate": "uses", "value": "TLS"}],
        ),
    )
    res = eng_tools.get_engagement_export(engagement="eng-1")
    assert res["status"] == "ok"
    data = res["data"]
    assert data["engagement"] == "eng-1"
    assert len(data["board"]) == 1
    assert data["render_payload"]["status"] == "final"
    assert "flowchart TD" in data["diagram_graph"]["mermaid"]


# --- query_graph & get_graph_summary -------------------------------------------------------------


def test_query_graph_success_not_found_and_error(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    mock_conn = MagicMock()
    mock_conn.execute_cypher.return_value = [{"cnt": 3}]
    monkeypatch.setattr(eng_tools, "open_connection", lambda scope: mock_conn)

    ok = eng_tools.query_graph("MATCH (n) RETURN count(n) AS cnt", engagement="eng-1")
    assert ok["status"] == "ok" and ok["data"] == [{"cnt": 3}]

    def _raise_nf(scope: str) -> Any:
        raise FileNotFoundError(f"missing {scope}")

    monkeypatch.setattr(eng_tools, "open_connection", _raise_nf)
    nf = eng_tools.query_graph("MATCH (n) RETURN n", engagement="eng-1")
    assert nf["status"] == "not_found"

    def _raise_err(scope: str) -> Any:
        raise RuntimeError("cypher error")

    monkeypatch.setattr(eng_tools, "open_connection", _raise_err)
    err = eng_tools.query_graph("BAD CYPHER", engagement="eng-1")
    assert err["status"] == "error"


def test_get_graph_summary_delegates_to_knowledge_tools(monkeypatch: pytest.MonkeyPatch, allow_auth: None) -> None:
    import mcp_server.knowledge.tools as kb_tools

    monkeypatch.setattr(kb_tools, "get_graph_summary", lambda: {"status": "ok", "data": {"nodes": 42}})
    res = eng_tools.get_graph_summary()
    assert res["status"] == "ok" and res["data"]["nodes"] == 42
