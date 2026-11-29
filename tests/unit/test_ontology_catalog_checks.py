"""Cohérence interne des feuilles, pureté d'intention et contrat d'export du catalogue (issues #190, #191)."""

import json
from pathlib import Path

import jsonschema
from typer.testing import CliRunner

from pipelines.kb_cli import app
from pipelines.ontology.catalog import validate_clause_leaf_integrity
from pipelines.ontology.catalog_checks import (
    SEVERITY_ERROR,
    SEVERITY_WARNING,
    check_catalog,
    check_clause_controls,
    check_intention_purity,
    check_leaf_coherence,
    has_errors,
)
from pipelines.ontology.catalog_file import load_catalog_document

ROOT = Path(__file__).parent.parent.parent
CATALOG = ROOT / "data" / "snapshots" / "ontology_export.json"
SCHEMA = ROOT / "schemas" / "ontology_catalog.schema.json"
U = "urn:archinex:ontology:test:leaf"


def _leaf(**kw):
    return {"urn": U, "revision": 1, "kind": "leaf", "title": "t", **kw}


def test_rules_without_projections_is_an_error():
    f = check_leaf_coherence({U: _leaf(oracle_rules=["data.x.deny_y"])})
    assert [(x.code, x.severity) for x in f] == [("oracle_rules_without_projections", SEVERITY_ERROR)]


def test_projections_without_clauses_is_a_warning_and_complete_leaf_is_clean():
    f = check_leaf_coherence({U: _leaf(projections={"cipher": "AES-256-GCM"})})
    assert [(x.code, x.severity) for x in f] == [("projections_without_clauses", SEVERITY_WARNING)]
    clean = _leaf(oracle_rules=["r"], projections={"cipher": "AES-256-GCM"}, governed_by_clauses=["urn:archinex:kb:clause:a:b"])
    assert check_leaf_coherence({U: clean}) == []


def test_instantiation_values_are_refused_in_projections_and_graph_model():
    ents = {
        U: _leaf(
            projections={"peer": "10.1.2.3", "net": "192.168.99.0/24", "hw": "aa:bb:cc:dd:ee:ff", "v6": "2001:db8::1:2"},
            hydration_template={"reconciliation_graph": {"ip_underlay_links": [{"subnet": "198.51.100.0/30"}]}},
        )
    }
    kinds = sorted(f.message.split()[0] for f in check_intention_purity(ents))
    assert kinds == ["ipv4", "ipv4", "ipv4", "ipv6", "mac"]
    assert all(f.severity == SEVERITY_ERROR for f in check_intention_purity(ents))


def test_generic_values_versions_and_structural_templates_are_not_flagged():
    ents = {
        U: _leaf(
            projections={"k8s": "1.28.11", "default_route": "0.0.0.0/0", "protocol": "IPsec-ESP-IKEv2"},
            hydration_template={"network_segment": {"name": "OOB-MGMT-VRF", "dhcp_isolated": True}},
        )
    }
    assert check_intention_purity(ents) == []


def test_instance_values_are_refused_in_the_whole_hydration_template():
    """Un gabarit décrit une structure : sous-réseau et VLAN d'un segment sont des instances du projet."""
    ents = {U: _leaf(hydration_template={"network_segment": {"name": "OOB", "vlan_id": 999, "subnet": "192.168.99.0/24"}})}
    found = sorted((f.path, f.message.split()[0]) for f in check_intention_purity(ents))
    assert found == [
        ("hydration_template.network_segment.subnet", "ipv4"),
        ("hydration_template.network_segment.vlan_id", "instance"),
    ]


def test_committed_catalog_has_no_error():
    findings = check_catalog(load_catalog_document(CATALOG))
    assert not has_errors(findings), [f.to_dict() for f in findings if f.severity == SEVERITY_ERROR]


def test_committed_catalog_satisfies_its_schema_and_the_export_contract():
    """Contrat d'export : champs garantis aux consommateurs (Archinex lit `entities`, `triplets`, `clause_index`)."""
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    jsonschema.validate(data, json.loads(SCHEMA.read_text(encoding="utf-8")))
    for guaranteed in ("catalog_version", "generated_at", "entities", "triplets", "clause_index"):
        assert guaranteed in data, f"guaranteed export field lost: {guaranteed}"
    for urn, e in data["entities"].items():
        for field in ("urn", "revision", "kind", "title"):
            assert field in e, f"{urn}: guaranteed entity field lost: {field}"
        assert e["urn"] == urn


def test_cli_exit_codes(tmp_path):
    runner = CliRunner()
    ok = runner.invoke(app, ["ontology", "catalog-check", "--catalog", str(CATALOG)])
    assert ok.exit_code == 0, ok.output

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"entities": {U: _leaf(oracle_rules=["r"])}}), encoding="utf-8")
    res = runner.invoke(app, ["ontology", "catalog-check", "--catalog", str(bad)])
    assert res.exit_code == 1
    assert "oracle_rules_without_projections" in res.output

    # --strict : un avertissement suffit à échouer.
    warn = tmp_path / "warn.json"
    warn.write_text(json.dumps({"entities": {U: _leaf(projections={"a": "b"})}}), encoding="utf-8")
    assert runner.invoke(app, ["ontology", "catalog-check", "--catalog", str(warn)]).exit_code == 0
    assert runner.invoke(app, ["ontology", "catalog-check", "--catalog", str(warn), "--strict"]).exit_code == 1

    # --strict sur le catalogue livré : 0 erreur et 0 avertissement.
    strict_ok = runner.invoke(app, ["ontology", "catalog-check", "--catalog", str(CATALOG), "--strict"])
    assert strict_ok.exit_code == 0, strict_ok.output


def test_clause_controls_rejects_unregistered_clause_and_missing_kb_control(tmp_path):
    kb_dir = tmp_path / "controls"
    kb_dir.mkdir()
    (kb_dir / "CTRL-1.md").write_text("# CTRL-1\n", encoding="utf-8")
    reg = tmp_path / "clause_controls.json"
    reg.write_text(
        json.dumps(
            {
                "clauses": {
                    "urn:archinex:kb:clause:ok:one": {"controls": ["CTRL-1"]},
                    "urn:archinex:kb:clause:broken:two": {"controls": ["CTRL-MISSING"]},
                }
            }
        ),
        encoding="utf-8",
    )
    cat = {
        "entities": {
            U: _leaf(
                governed_by_clauses=[
                    "urn:archinex:kb:clause:ok:one",
                    "urn:archinex:kb:clause:unknown:three",
                ]
            )
        },
        "rule_cards": {
            "data.archinex.edp.multiaxis.deny_x": {
                "clauses": ["urn:archinex:kb:clause:broken:two"]
            }
        },
    }
    findings = check_clause_controls(cat, clause_controls_path=reg, controls_dir=kb_dir)
    codes = sorted((f.code, f.severity, f.urn) for f in findings)
    assert (
        "clause_control_missing",
        SEVERITY_ERROR,
        "urn:archinex:kb:clause:broken:two",
    ) in codes
    assert (
        "clause_control_missing",
        SEVERITY_ERROR,
        "data.archinex.edp.multiaxis.deny_x",
    ) in codes
    assert ("unregistered_clause_urn", SEVERITY_ERROR, U) in codes


def test_committed_catalog_clauses_have_kb_controls_and_concrete_rationales():
    cat = load_catalog_document(CATALOG)
    assert validate_clause_leaf_integrity(cat) == []
    assert check_catalog(cat) == []
    reg_path = ROOT / "data" / "kb" / "ontology" / "clause_controls.json"
    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    controls_dir = ROOT / "data" / "kb" / "controls"
    available_controls = {p.stem for p in controls_dir.rglob("*.md")}

    used_clauses = {
        c
        for e in cat["entities"].values()
        if e.get("kind") == "leaf"
        for c in (e.get("governed_by_clauses") or [])
    } | {
        c
        for card in (cat.get("rule_cards") or {}).values()
        for c in (card.get("clauses") or [])
    }
    assert used_clauses <= set(reg["clauses"])
    for clause_urn in used_clauses:
        mapped = reg["clauses"][clause_urn]["controls"]
        assert mapped and all(ctrl in available_controls for ctrl in mapped)

    sc_triplets = [t for t in cat["triplets"] if t["predicate"] == "satisfies_clause"]
    assert len(sc_triplets) == 74
    for t in sc_triplets:
        assert "à rédiger" not in t["rationale"]
        assert "à rattacher" not in t["rationale"]
