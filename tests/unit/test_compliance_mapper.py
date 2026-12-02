"""Unit tests for compliance mapper, regulatory control detection and gap auditing."""

from pipelines.compliance_mapper import (
    audit_compliance_gaps,
    load_all_controls,
    match_text_to_controls,
)

HAND_CURATED_CONTROLS = 62  # the controls the base held before any framework was ingested from a source; it only grows


def test_load_all_controls():
    controls = load_all_controls("data/kb/controls")
    # A floor, not an exact count: every framework ingestion (`kb ingest-framework`) adds controls to the base.
    assert len(controls) >= HAND_CURATED_CONTROLS
    assert "SNC-REQ-01" in controls
    assert "ISO-27001-A8-09" in controls
    assert "NIS2-ART21-2A" in controls
    assert "3GPP-TS33501-SBI" in controls
    assert "CER-ART13-RESIL" in controls
    assert "CRA-REQ-VULN-01" in controls
    assert "TELCO-RESIL-PTP-01" in controls
    assert "PPDR-RADIO-B68" in controls

    snc_01 = controls["SNC-REQ-01"]
    assert snc_01.framework == "SecNumCloud"
    assert "sovereignty-boundary" in snc_01.terms


def test_match_text_to_controls_sovereignty():
    title = "Local LLM inference within the trust boundary"
    text = "Deploying local models on general-purpose CPUs ensures data localization and protection against Cloud Act extraterritoriality."
    matches = match_text_to_controls(title=title, text=text, threshold=0.35)
    matched_ids = [m.control_id for m in matches]

    assert "SNC-REQ-01" in matched_ids


def test_match_text_to_controls_hsm():
    title = "Hardware security module and KMS envelope encryption"
    text = "All root-of-trust secrets and crypto keys must be managed in a qualified HSM."
    matches = match_text_to_controls(title=title, text=text, threshold=0.35)
    matched_ids = [m.control_id for m in matches]

    assert "SNC-REQ-03" in matched_ids
    assert any(m.control_id in ("ISO-27001-A8-24", "SNC-REQ-03") for m in matches)


def test_match_text_to_controls_gitops():
    title = "GitOps configuration controller"
    text = "Continuous drift detection ensuring Git remains the single source of truth for platform states."
    matches = match_text_to_controls(title=title, text=text, threshold=0.35)
    matched_ids = [m.control_id for m in matches]

    assert "ISO-27001-A8-09" in matched_ids


def test_audit_compliance_gaps_100_percent():
    """Every hand-curated control is implemented by a KB asset; only controls ingested from a source can still be unlinked."""
    controls = load_all_controls("data/kb/controls")
    report = audit_compliance_gaps("data/kb")
    fw = report["frameworks"]

    uncovered = {c["id"] for f in fw.values() for c in f["controls"] if not c["covered"]}
    curated = {cid for cid, c in controls.items() if not c.from_source}
    assert curated, "no hand-curated control left to check"
    assert not (uncovered & curated), f"hand-curated controls without an implementing asset: {sorted(uncovered & curated)}"

    # The report accounts for every control, once.
    assert report["global_total"] == len(controls)
    assert report["global_covered"] == len(controls) - len(uncovered)

    # Frameworks that were fully curated or linked stay fully covered.
    for name in ("NIS2", "SecNumCloud", "ISO27001", "3GPP", "CER", "GSMA", "TELCO-RESIL", "PPDR-DEVICE"):
        assert fw[name]["uncovered"] == 0, name


# --- Controls ingested from a source are matched on their legal text -------------------------------

INGESTED = """---
id: NIS2-ART23-4
title: Reporting obligations
type: control
framework: NIS2
version: "2022/2555"
domain: [security-governance]
severity: mandatory
status: active
---

# NIS2-ART23-4

## Legal Requirement
Entities shall submit an early warning within 24 hours of becoming aware of the significant incident, an incident notification within 72 hours, and a final report not later than one month after the incident notification.

## Architecture Acceptance Criteria
_To be proposed._
"""
CURATED = """---
id: NIS2-ART21-2B
title: Incident handling
type: control
framework: NIS2
version: "2022/2555"
domain: [security-governance]
severity: mandatory
status: active
terms: [incident-handling]
---

# NIS2-ART21-2B

## Legal Requirement
Incident handling.
"""


def _controls(tmp_path):
    d = tmp_path / "controls" / "NIS2"
    d.mkdir(parents=True)
    (d / "NIS2-ART23-4.md").write_text(INGESTED, encoding="utf-8")
    (d / "NIS2-ART21-2B.md").write_text(CURATED, encoding="utf-8")
    return load_all_controls(tmp_path / "controls")


def test_ingested_control_is_matched_on_its_legal_text(tmp_path):
    controls = _controls(tmp_path)
    text = ("The supplier shall issue an early warning of any significant incident within 24 hours, "
            "an incident notification within 72 hours and a final report within one month.")
    ids = [m.control_id for m in match_text_to_controls("Incident handling", text, controls=controls, threshold=0.30)]
    assert "NIS2-ART23-4" in ids
    match = next(m for m in match_text_to_controls("Incident handling", text, controls=controls, threshold=0.30)
                 if m.control_id == "NIS2-ART23-4")
    assert any(k.startswith("legal:") for k in match.matched_keywords)


def test_unrelated_text_does_not_match_the_ingested_control(tmp_path):
    controls = _controls(tmp_path)
    text = "The supplier shall provide a user manual, a training plan and a delivery calendar for the new building."
    assert match_text_to_controls("Deliverables", text, controls=controls, threshold=0.30) == []


def test_function_words_alone_do_not_match(tmp_path):
    controls = _controls(tmp_path)
    assert match_text_to_controls("x", "the of and to in shall be within", controls=controls, threshold=0.30) == []


def test_curated_control_matching_is_unchanged(tmp_path):
    controls = _controls(tmp_path)
    # A curated control (with terms) never gets a legal-text score: only its terms count.
    text = "Incident handling with early warning within 24 hours and incident notification within 72 hours"
    scores = {m.control_id: m.matched_keywords for m in match_text_to_controls("t", text, controls=controls, threshold=0.0)}
    assert not any(k.startswith("legal:") for k in scores.get("NIS2-ART21-2B", []))


def test_audit_compliance_gaps_recognizes_satisfied_by(tmp_path):
    controls_dir = tmp_path / "controls" / "NIS2"
    controls_dir.mkdir(parents=True)
    (controls_dir / "NIS2-ART23-4.md").write_text(
        INGESTED.replace("status: active\n", "status: active\nsatisfied_by: [P-008]\n"),
        encoding="utf-8",
    )
    report = audit_compliance_gaps(tmp_path)
    assert report["frameworks"]["NIS2"]["covered"] == 1
    assert report["frameworks"]["NIS2"]["uncovered"] == 0
    assert report["frameworks"]["NIS2"]["controls"][0]["implemented_by"] == ["P-008"]


# --- Extended coverage for compliance_mapper helpers, reconciliation, frameworks & conformity snapshot ---


def test_load_all_controls_and_keywords_edge_cases(tmp_path):
    from pipelines.compliance_mapper import (
        RegulatoryControl,
        legal_text_matches,
        load_control_keywords,
    )

    assert load_all_controls(tmp_path / "does-not-exist") == {}
    assert load_control_keywords(str(tmp_path / "missing.yaml")) == {}

    # Empty legal_text returns []
    empty_ctrl = RegulatoryControl(
        id="C1", framework="F", version="1", title="T", title_fr=None,
        domain=["sec"], severity="mandatory", terms=[], source_ref=None, legal_text="",
    )
    assert legal_text_matches("anything here", empty_ctrl) == []

    # Edge cases in controls dir: _ignored, README, no frontmatter, string domain/terms, bad YAML
    d = tmp_path / "controls" / "TEST"
    d.mkdir(parents=True)
    (d / "_ignore.md").write_text("---\nid: IGN\n---\nbody", encoding="utf-8")
    (d / "README.md").write_text("---\nid: IGN2\n---\nbody", encoding="utf-8")
    (d / "no_fm.md").write_text("plain markdown without frontmatter", encoding="utf-8")
    (d / "bad_yaml.md").write_text("---\nid: [unclosed\n---\nbody", encoding="utf-8")
    (d / "STR-01.md").write_text(
        "---\nid: STR-01\nframework: TEST\ndomain: security-ops\nterms: zero-trust\n---\nBody text\n",
        encoding="utf-8",
    )
    loaded = load_all_controls(tmp_path / "controls")
    assert set(loaded) == {"STR-01"}
    assert loaded["STR-01"].domain == ["security-ops"]
    assert loaded["STR-01"].terms == ["zero-trust"]

    # Domain matching (string domain, substring match)
    matches = match_text_to_controls(
        title="Security ops",
        text="unrelated body",
        domain="security-ops-cloud",
        controls=loaded,
        threshold=0.15,
    )
    assert len(matches) == 1 and matches[0].matched_domains == ["security-ops"]


def test_reconcile_kb_assets_dry_run_and_write(tmp_path):
    from pipelines.compliance_mapper import reconcile_kb_assets

    cdir = tmp_path / "controls" / "ISO27001"
    cdir.mkdir(parents=True)
    (cdir / "ISO-27001-A8-09.md").write_text(
        "---\nid: ISO-27001-A8-09\nframework: ISO27001\ntitle: Config\ndomain: [ops]\nterms: [gitops]\n---\nBody\n",
        encoding="utf-8",
    )

    ddir = tmp_path / "decisions"
    ddir.mkdir(parents=True)
    (ddir / "_template.md").write_text("---\nid: TPL\n---\n", encoding="utf-8")
    (ddir / "no_fm.md").write_text("plain text", encoding="utf-8")
    adr_path = ddir / "ADR-0001.md"
    adr_path.write_text(
        "---\nid: ADR-0001\ntitle: GitOps platform\ndomain: [ops]\nimplements_controls: ISO-27001-A8-09\n---\nUsing gitops.\n",
        encoding="utf-8",
    )
    pat_dir = tmp_path / "patterns"
    pat_dir.mkdir(parents=True)
    pat_path = pat_dir / "PAT-CUSTOM.md"
    pat_path.write_text(
        "---\nid: PAT-CUSTOM\ntitle: GitOps sync\ndomain: [ops]\nterms: [gitops]\n---\nUsing gitops.\n",
        encoding="utf-8",
    )

    # Dry run does not modify file on disk
    dry = reconcile_kb_assets(tmp_path, dry_run=True)
    assert dry["dry_run"] is True and dry["updated_assets_count"] == 1
    assert dry["updated_assets"][0]["asset_id"] == "PAT-CUSTOM"
    assert "implements_controls" not in pat_path.read_text(encoding="utf-8")

    # Real run writes updated frontmatter
    applied = reconcile_kb_assets(tmp_path, dry_run=False)
    assert applied["dry_run"] is False and applied["updated_assets_count"] == 1
    assert "ISO-27001-A8-09" in pat_path.read_text(encoding="utf-8")


def test_audit_compliance_gaps_edge_cases_and_framework_filter(tmp_path):
    cdir = tmp_path / "controls" / "FW1"
    cdir.mkdir(parents=True)
    (cdir / "_skip.md").write_text("---\nid: SKIP\n---\n", encoding="utf-8")
    (cdir / "no_fm.md").write_text("plain", encoding="utf-8")
    (cdir / "bad.md").write_text("---\nid: [broken\n---\n", encoding="utf-8")
    (cdir / "FW1-1.md").write_text(
        "---\nid: FW1-1\nframework: FW1\ntitle: C1\nsatisfied_by: P-1\n---\nBody\n",
        encoding="utf-8",
    )
    (cdir / "FW2-1.md").write_text(
        "---\nid: FW2-1\nframework: FW2\ntitle: C2\n---\nBody\n",
        encoding="utf-8",
    )
    ddir = tmp_path / "decisions"
    ddir.mkdir(parents=True)
    (ddir / "_skip.md").write_text("---\nid: S\n---\n", encoding="utf-8")
    (ddir / "no_fm.md").write_text("plain", encoding="utf-8")
    (ddir / "bad.md").write_text("---\nid: [broken\n---\n", encoding="utf-8")
    (ddir / "ADR-1.md").write_text(
        "---\nid: ADR-1\nimplements_controls: FW2-1\n---\nBody\n",
        encoding="utf-8",
    )

    filtered = audit_compliance_gaps(tmp_path, framework="FW1")
    assert list(filtered["frameworks"]) == ["FW1"]
    assert filtered["global_total"] == 1 and filtered["global_covered"] == 1

    all_rep = audit_compliance_gaps(tmp_path)
    assert all_rep["global_total"] == 2 and all_rep["global_covered"] == 2


def test_applicable_frameworks_roundtrip_and_corrupt_meta(tmp_path, monkeypatch):
    from pipelines.compliance_mapper import get_applicable_frameworks, set_applicable_frameworks

    monkeypatch.chdir(tmp_path)
    cdir = tmp_path / "data" / "kb" / "controls" / "NIS2"
    cdir.mkdir(parents=True)
    (cdir / "N1.md").write_text("---\nid: N1\nframework: NIS2\n---\nBody\n", encoding="utf-8")

    # Fallback to all controls when no meta file
    assert get_applicable_frameworks("eng-x") == ["NIS2"]

    # Corrupt meta file -> falls back to all controls and can be overwritten by set
    meta = tmp_path / "data" / "engagements" / "eng-x.meta.json"
    meta.parent.mkdir(parents=True, exist_ok=True)
    meta.write_text("{corrupt json", encoding="utf-8")
    assert get_applicable_frameworks("eng-x") == ["NIS2"]

    res = set_applicable_frameworks("eng-x", ["NIS2", "CRA"])
    assert res["status"] == "ok" and res["applicable_frameworks"] == ["NIS2", "CRA"]
    assert get_applicable_frameworks("eng-x") == ["NIS2", "CRA"]

    # Updating preserves existing metadata
    res2 = set_applicable_frameworks("eng-x", ["CRA"])
    assert res2["applicable_frameworks"] == ["CRA"]
    assert get_applicable_frameworks("eng-x") == ["CRA"]


def test_domain_for_category_and_conformity_snapshot(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import MagicMock

    import pytest

    from pipelines.compliance_mapper import (
        _domain_for_category,
        _load_engagement_data,
        compute_framework_coverage,
        to_conformity_snapshot,
    )

    assert _domain_for_category("Cyber Security") == "SECURITY"
    assert _domain_for_category("Securite SI") == "SECURITY"
    assert _domain_for_category("High Resilience") == "RESILIENCE"
    assert _domain_for_category("Core Network") == "NETWORK"
    assert _domain_for_category("Cloud Infrastructure") == "INFRASTRUCTURE"
    assert _domain_for_category("System Architecture") == "ARCHITECTURE"
    assert _domain_for_category("Data Protection") == "DATA"
    assert _domain_for_category("IT Governance") == "GOVERNANCE"
    assert _domain_for_category("Other") == "COMPLIANCE"

    # Missing .lbug returns empty engagement data
    assert _load_engagement_data("absent", tmp_path, tmp_path) == {"requirements": [], "compliance": {"items": []}}

    # Existing .lbug invokes collect/build_data and handles ResolutionError gracefully
    import pipelines.engagement.snapshot as eng_snap
    import pipelines.knowledge_ref as kref
    import tools.elicitation.repository as elic_repo

    (tmp_path / "eng-live.lbug").write_text("stub", encoding="utf-8")
    monkeypatch.setattr(elic_repo, "ElicitationRepository", MagicMock(return_value=MagicMock()))
    monkeypatch.setattr(eng_snap, "collect", lambda repo, eng: {"raw": True})
    monkeypatch.setattr(kref, "load_snapshot", MagicMock(side_effect=kref.ResolutionError("missing_snapshot", "no snap")))
    monkeypatch.setattr(
        eng_snap,
        "build_data",
        lambda raw, eng, cls, snap: {"requirements": [], "compliance": {"items": []}, "snap_was_none": snap is None},
    )
    loaded_live = _load_engagement_data("eng-live", tmp_path, tmp_path)
    assert loaded_live["snap_was_none"] is True

    # Invalid source_system rejected
    with pytest.raises(ValueError, match="source_system is fixed"):
        to_conformity_snapshot(engagement="eng-1", source_system="external", engagement_data={})

    # Partial/invalid RequirementRef rejected
    with pytest.raises(ValueError, match="partial or invalid RequirementRef"):
        to_conformity_snapshot(
            engagement="eng-1",
            engagement_data={"requirements": [{"id": "REQ-1", "ref": {"sourceId": ""}}], "compliance": {"items": []}},
        )

    # Full snapshot with evacuated req, explicit ref, derived ref, asset evidence, decision evidence, framework filter
    eng_data = {
        "requirements": [
            {"id": "REQ-EVAC", "disposition": {"status": "active", "value": "evacuated"}},
            {
                "id": "REQ-1",
                "text": "Encrypt traffic",
                "category": "security",
                "ref": {"sourceId": "rfp:lot-1", "requirementKey": "REQ-1", "version": 2},
            },
            {"id": "REQ-2", "text": "Document DRP", "category": "resilience"},
            {"id": "REQ-3", "text": "Open item", "category": "other"},
        ],
        "compliance": {
            "items": [
                {"requirement_id": "REQ-1", "framework": "NIS2", "status": "allocated", "assets": ["ADR-0001"]},
                {"requirement_id": "REQ-2", "framework": "NIS2", "status": "allocated", "assets": [], "decisions": ["D-0001"]},
                {"requirement_id": "REQ-3", "framework": "NIS2", "status": "proposed", "decisions": ["D-0002"]},
                {"requirement_id": "REQ-3", "framework": "ISO27001", "status": "allocated", "assets": ["ADR-0002"]},
            ]
        },
    }
    snap = to_conformity_snapshot(
        engagement="eng-1",
        framework="NIS2",
        now=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        engagement_data=eng_data,
    )
    assert snap["schemaVersion"] == "4.0"
    assert snap["createdAt"] == "2026-01-02T03:04:05Z"
    assert snap["snapshotId"].startswith("kh-eng-1-nis2-")
    reqs = {r["id"]: r for r in snap["data"]["requirements"]}
    assert set(reqs) == {"REQ-1", "REQ-2", "REQ-3"}
    assert reqs["REQ-1"]["status"] == "allocated"
    assert reqs["REQ-1"]["evidence"][0]["mode"] == "architecture-model"
    assert reqs["REQ-2"]["status"] == "allocated"
    assert reqs["REQ-2"]["evidence"][0]["mode"] == "document-review"
    assert reqs["REQ-3"]["status"] == "identified" and reqs["REQ-3"]["evidence"] == []

    # compute_framework_coverage wrapper
    cov = compute_framework_coverage(["MISSING"], tmp_path)
    assert cov["MISSING"]["status"] == "missing"
