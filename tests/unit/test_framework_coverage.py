"""Unit tests for pipelines.frameworks.coverage (coverage calculation, declarations, markdown report)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from pipelines.frameworks.coverage import (
    CoverageDeclarationError,
    compute_framework_coverage,
    declare_coverage,
    framework_coverage,
    framework_primary_domain,
    render_coverage_report,
)
from pipelines.frameworks.ingest import write_manifest


@pytest.fixture(autouse=True)
def _isolate_governance_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure prior integration tests leaving GOVERNANCE_DATABASE_URL do not shadow tmp_path owners.yaml."""
    monkeypatch.delenv("GOVERNANCE_DATABASE_URL", raising=False)
    monkeypatch.delenv("CANDIDATES_BACKEND", raising=False)


def _write_owners(kb: Path, owners: dict[str, dict]) -> None:
    kb.mkdir(parents=True, exist_ok=True)
    (kb / "owners.yaml").write_text(yaml.safe_dump({"owners": owners}), encoding="utf-8")


def _write_control(
    kb: Path,
    framework: str,
    cid: str,
    *,
    status: str = "active",
    validated_by: str | None = "@sec",
    covers: list[str] | None = None,
    domain: list[str] | None = None,
    version: str = "1.0",
) -> None:
    d = kb / "controls" / framework
    d.mkdir(parents=True, exist_ok=True)
    fm: dict = {
        "id": cid,
        "title": f"Control {cid}",
        "type": "control",
        "framework": framework,
        "version": version,
        "status": status,
        "domain": domain or ["security-governance"],
    }
    if validated_by is not None:
        fm["validated_by"] = validated_by
    if covers:
        fm["covers"] = covers
    body = f"---\n{yaml.safe_dump(fm, sort_keys=False)}---\n\n# {cid}\n"
    (d / f"{cid}.md").write_text(body, encoding="utf-8")


def test_controls_ignores_underscored_and_invalid_files(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    d = kb / "controls" / "DEMO"
    d.mkdir(parents=True)
    (d / "_template.md").write_text("---\nid: IGNORED\n---\n", encoding="utf-8")
    (d / "no_frontmatter.md").write_text("# Plain markdown\n", encoding="utf-8")
    _write_control(kb, "DEMO", "DEMO-1")

    cov = framework_coverage("DEMO", kb)
    assert cov["status"] == "partial"
    assert cov["present"] == 1
    assert cov["validated"] == 1
    assert cov["expected"] is None


def test_framework_coverage_with_covers_and_status_transitions(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    _write_owners(kb, {"@sec": {"email": "sec@example.org"}})
    _write_control(kb, "ALPHA", "ALPHA-1", covers=["ALPHA-2"])
    write_manifest(
        kb,
        "ALPHA",
        {
            "framework": "ALPHA",
            "version": "2.0",
            "provisional": False,
            "source_sha256": "abc123",
            "expected_requirements": ["ALPHA-1", "ALPHA-2"],
        },
    )

    before = framework_coverage("ALPHA", kb)
    assert before["status"] == "partial"
    assert before["present"] == 2
    assert before["validated"] == 2
    assert before["missing_ids"] == []

    after = declare_coverage("ALPHA", "@sec", kb)
    assert after["status"] == "covered"
    assert after["declared_by"] == "@sec"
    assert after["declared_at"] is not None

    batch = compute_framework_coverage(["ALPHA", "", "UNKNOWN"], kb)
    assert set(batch) == {"ALPHA", "UNKNOWN"}
    assert batch["ALPHA"]["status"] == "covered"
    assert batch["UNKNOWN"]["status"] == "missing"


def test_declare_coverage_refuses_all_invalid_preconditions(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    _write_owners(kb, {"@sec": {"email": "sec@example.org"}})
    _write_control(kb, "FW", "FW-1", status="draft", validated_by=None)

    # 1. Unknown owner
    with pytest.raises(CoverageDeclarationError, match="not an owner"):
        declare_coverage("FW", "@ghost", kb)

    # 2. Missing manifest
    with pytest.raises(CoverageDeclarationError, match="No manifest"):
        declare_coverage("FW", "@sec", kb)

    # 3. Provisional manifest (no ingested source)
    write_manifest(kb, "FW", {"framework": "FW", "provisional": True, "expected_requirements": ["FW-1"]})
    with pytest.raises(CoverageDeclarationError, match="provisional"):
        declare_coverage("FW", "@sec", kb)

    # 4. Non-provisional manifest with no expected requirements
    write_manifest(kb, "FW", {"framework": "FW", "provisional": False, "source_sha256": "sha", "expected_requirements": []})
    with pytest.raises(CoverageDeclarationError, match="no expected requirement"):
        declare_coverage("FW", "@sec", kb)

    # 5. Missing + unvalidated requirements
    write_manifest(
        kb,
        "FW",
        {
            "framework": "FW",
            "provisional": False,
            "source_sha256": "sha",
            "expected_requirements": ["FW-1", "FW-2"],
        },
    )
    with pytest.raises(CoverageDeclarationError) as exc_info:
        declare_coverage("FW", "@sec", kb)
    msg = str(exc_info.value)
    assert "missing: ['FW-2']" in msg
    assert "not active and validated" in msg


def test_framework_primary_domain_tie_break_and_empty(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    _write_control(kb, "TIE", "TIE-1", domain=["network"])
    _write_control(kb, "TIE", "TIE-2", domain=["iam"])
    assert framework_primary_domain("TIE", kb) == "iam"  # alphabetical tie-breaker
    assert framework_primary_domain("EMPTY", kb) is None


def test_render_coverage_report_empty_and_full_variants(tmp_path: Path) -> None:
    empty_kb = tmp_path / "empty_kb"
    empty_report = render_coverage_report(empty_kb)
    assert "# Regulatory coverage of the knowledge base" in empty_report
    assert "_No manifest._" in empty_report

    kb = tmp_path / "kb"
    _write_owners(kb, {"@sec": {"email": "sec@example.org"}})

    # Framework 1: no manifest
    _write_control(kb, "NO-MAN", "NM-1")

    # Framework 2: provisional manifest with note and >40 missing requirements (tests truncation)
    _write_control(kb, "PROV", "PROV-0")
    write_manifest(
        kb,
        "PROV",
        {
            "framework": "PROV",
            "title": "Provisional Standard",
            "provisional": True,
            "source": {"expected": "official PDF", "note": "awaiting license"},
            "expected_requirements": [f"PROV-{i}" for i in range(45)],
        },
    )

    # Framework 3: source manifest, fully covered
    _write_control(kb, "DONE", "DONE-1")
    write_manifest(
        kb,
        "DONE",
        {
            "framework": "DONE",
            "title": "Completed Standard",
            "version": "1.2",
            "provisional": False,
            "source_sha256": "deadbeef",
            "source": {"file": "sources/done.pdf"},
            "expected_requirements": ["DONE-1"],
        },
    )
    declare_coverage("DONE", "@sec", kb)

    report = render_coverage_report(kb)
    assert "| NO-MAN | **partial** |" in report
    assert "| PROV | **partial** |" in report
    assert "| DONE | **covered** |" in report
    assert "### PROV — Provisional Standard" in report
    assert "- Source: **missing** — expected: official PDF" in report
    assert "- Note: awaiting license" in report
    assert "… (+4)" in report  # 44 missing IDs -> 40 shown + 4 truncated
    assert "### DONE — Completed Standard" in report
    assert "SHA-256 `deadbeef`" in report
