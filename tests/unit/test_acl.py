from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

from opsatlas.ingest.acl import (
    AccessRules,
    AclError,
    AclMismatchError,
    DocAttrs,
    Persona,
    check_document,
    compute_allowed_roles,
    load_rules,
    rules_from_mapping,
    visible,
)
from opsatlas.ingest.parser import parse_file

from .conftest import CORPUS, PLANTED, ROLES


def _raw() -> dict[str, Any]:
    data = yaml.safe_load(ROLES.read_text())
    assert isinstance(data, dict)
    return data


def _attrs(path: Path) -> tuple[DocAttrs, tuple[str, ...]]:
    d = parse_file(path)
    return DocAttrs(d.doc_id, d.doc_type, d.sensitivity, d.owner_team), d.allowed_roles


CORPUS_DOCS = sorted(CORPUS.glob("*.md"))
PLANTED_DOCS = sorted(PLANTED.glob("*.md"))


def test_corpus_has_150_docs_and_15_planted() -> None:
    assert len(CORPUS_DOCS) == 150
    assert len(PLANTED_DOCS) == 15


@pytest.mark.parametrize("path", CORPUS_DOCS + PLANTED_DOCS, ids=lambda p: p.stem)
def test_computed_acl_equals_front_matter(path: Path, rules: AccessRules) -> None:
    attrs, declared = _attrs(path)
    assert compute_allowed_roles(attrs, rules) == tuple(sorted(declared))
    assert check_document(attrs, declared, rules) == tuple(sorted(declared))


def test_mismatch_raises(rules: AccessRules) -> None:
    doc = DocAttrs("X", "policy", "restricted", "tm_finance")
    assert compute_allowed_roles(doc, rules) == ("finance_analyst",)
    with pytest.raises(AclMismatchError, match="X"):
        check_document(doc, ["finance_analyst", "sre_engineer"], rules)
    with pytest.raises(AclMismatchError):
        check_document(doc, [], rules)
    with pytest.raises(AclMismatchError):  # duplicates are a mismatch, not silently deduped
        check_document(doc, ["finance_analyst", "finance_analyst"], rules)


def test_public_is_visible_to_all(rules: AccessRules) -> None:
    doc = DocAttrs("X", "runbook", "public", "tm_sre")
    assert compute_allowed_roles(doc, rules) == ("finance_analyst", "sre_engineer", "support_agent")


def test_same_team_ticket_rule(rules: AccessRules) -> None:
    ticket = DocAttrs("T", "ticket", "internal", "tm_sup_identity")
    own = Persona("p1", "support_agent", "tm_sup_identity")
    other = Persona("p2", "support_agent", "tm_sup_payments")
    assert visible(own, ticket, rules)
    assert not visible(other, ticket, rules)
    assert compute_allowed_roles(ticket, rules) == ("support_agent",)


def test_ticket_of_team_without_persona_is_visible_to_no_one(rules: AccessRules) -> None:
    raw = _raw()
    raw["personas"] = [p for p in raw["personas"] if p["team_id"] != "tm_sup_identity"]
    r = rules_from_mapping(raw)
    assert compute_allowed_roles(DocAttrs("T", "ticket", "internal", "tm_sup_identity"), r) == ()


def test_forbidden_wins_over_grant(rules: AccessRules) -> None:
    # restricted support runbook: G-SRE-1 grants SRE; F-SA-1 forbids support despite G-SA-2 kind
    doc = DocAttrs("R", "runbook", "restricted", "tm_sup_payments")
    assert compute_allowed_roles(doc, rules) == ("sre_engineer",)
    # restricted finance policy: no SRE (F-SRE-1), finance via G-FIN-1
    assert compute_allowed_roles(DocAttrs("P", "policy", "restricted", "tm_finance"), rules) == ("finance_analyst",)
    # restricted non-finance policy: nobody (C-DOC-5)
    assert compute_allowed_roles(DocAttrs("P", "policy", "restricted", "tm_people"), rules) == ()


def test_unknown_owner_team_raises(rules: AccessRules) -> None:
    with pytest.raises(AclError, match="owner_team"):
        compute_allowed_roles(DocAttrs("X", "faq", "public", "tm_nope"), rules)


@pytest.mark.parametrize(
    ("mutate", "msg"),
    [
        (lambda r: r["documents"]["rules"]["sre_engineer"]["grants"].append({"color": ["red"]}), "unknown matcher"),
        (lambda r: r["documents"]["rules"]["sre_engineer"]["grants"].append({"doc_type": "faq"}), "list of strings"),
        (lambda r: r["documents"]["rules"]["sre_engineer"]["grants"].append({"same_team": "yes"}), "true or false"),
        (lambda r: r["documents"]["rules"].update({"intern": {"grants": []}}), "unknown role"),
        (lambda r: r["documents"]["rules"]["all_roles"].update({"forbidden": [{"sensitivity": ["x"]}]}), "only"),
        (lambda r: r["documents"]["rules"].update({"sre_engineer": []}), "mapping"),
        (lambda r: r["documents"]["rules"]["sre_engineer"]["grants"].append("x"), "mapping"),
        (lambda r: r["personas"].append({"persona_id": "z", "role": "ceo", "team_id": "tm_sre"}), "unknown role"),
        (lambda r: r["personas"].append({"persona_id": "z", "role": "sre_engineer", "team_id": "x"}), "unknown team"),
        (lambda r: r.pop("teams"), "missing a required key"),
    ],
)
def test_invalid_rules(mutate: Any, msg: str) -> None:
    raw = _raw()
    mutate(raw)
    with pytest.raises(AclError, match=msg):
        rules_from_mapping(raw)


def test_load_rules_rejects_non_mapping(tmp_path: Path) -> None:
    p = tmp_path / "r.yaml"
    p.write_text("- a\n")
    with pytest.raises(AclError, match="not a mapping"):
        load_rules(p)


def test_rules_have_three_roles(rules: AccessRules) -> None:
    assert rules.roles == ("finance_analyst", "sre_engineer", "support_agent")
    assert isinstance(rules.grants, Mapping)
