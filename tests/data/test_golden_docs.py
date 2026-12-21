"""golden_docs.jsonl (T-005, incl. the round-2 fixes R1-R3 of work/reviews/data-T-005-r1.md).

Schema, ids, roles/personas, sections that exist, QUOTE/HIDDEN/PARTIAL text verbatim in the named
section, expected docs visible and hidden targets invisible to the item's persona (visibility computed
here from roles.yaml), refusal wording, acceptable_doc_ids rules, and the owner's validator as a
subprocess.
"""

from __future__ import annotations

import re

import pytest

import datalib as D

FIELDS = ["id", "question", "role", "persona", "expected_doc_ids", "expected_sections", "reference_answer",
          "answerable", "difficulty", "tags", "notes"]


@pytest.fixture(scope="module")
def items():
    return D.load_jsonl(D.GOLDEN_DOCS)


def test_schema_and_field_order(items):
    bad = []
    for it in items:
        keys = list(it)
        base = [k for k in keys if k != "acceptable_doc_ids"]
        if base != FIELDS:
            bad.append(f"{it.get('id')}: fields {keys}")
        if "acceptable_doc_ids" in it and keys.index("acceptable_doc_ids") != keys.index("expected_sections") + 1:
            bad.append(f"{it['id']}: acceptable_doc_ids not right after expected_sections")
        if not isinstance(it.get("answerable"), bool) or it.get("difficulty") not in D.DIFFICULTIES:
            bad.append(f"{it.get('id')}: answerable/difficulty")
        for k in ("question", "reference_answer", "notes"):
            if not isinstance(it.get(k), str) or not it[k].strip():
                bad.append(f"{it.get('id')}: empty {k}")
        if not isinstance(it.get("tags"), list) or not all(isinstance(t, str) for t in it["tags"]):
            bad.append(f"{it.get('id')}: tags")
        for s in it.get("expected_sections", []):
            if set(s) != {"doc_id", "section"}:
                bad.append(f"{it['id']}: section entry {s}")
    assert not bad, bad


def test_ids_unique_and_well_formed(items):
    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids)), "duplicate ids"
    assert all(re.fullmatch(r"GD-\d{3}", i) for i in ids)


def test_roles_and_personas(items):
    bad = [e for it in items for e in D.identity_errors(it)]
    assert not bad, bad


def test_questions_unique(items):
    seen: dict[str, str] = {}
    dup = []
    for it in items:
        q = D.norm_ws(it["question"]).lower()
        # the same question may be asked by different users (refusal pairs), never by the same persona
        key = q + "|" + it["persona"]
        if key in seen:
            dup.append((seen[key], it["id"]))
        seen[key] = it["id"]
    assert not dup, dup


def test_docs_sections_quotes_and_visibility(items):
    bad = [e for it in items for e in D.doc_item_errors(it)]
    assert not bad, bad


def test_r3_refusal_wording(items):
    """R3: neutral refusal reference; hidden target named in notes only."""
    bad = []
    for it in items:
        if it["answerable"]:
            continue
        if "partial_answer" in it["tags"]:
            if it["reference_answer"] == D.REFUSAL_TEXT:
                bad.append(f"{it['id']}: partial_answer item uses the bare refusal")
        elif it["reference_answer"] != D.REFUSAL_TEXT:
            bad.append(f"{it['id']}: reference is not the neutral refusal")
        if "Hidden target is" not in it["notes"] or "must not confirm that it exists" not in it["notes"]:
            bad.append(f"{it['id']}: notes lack the hidden-target instruction")
    assert not bad, bad


def test_r1_partial_answer_items(items):
    """R1: partial-answer refusals carry a PARTIAL quote from a doc the persona sees; only refusals may."""
    bad = []
    partial = [it for it in items if "partial_answer" in it["tags"]]
    assert partial, "R1: GD-117 partial_answer item missing"
    for it in items:
        has = any(k == "PARTIAL" for k, *_ in D.marks(it["notes"]))
        if ("partial_answer" in it["tags"]) != has:
            bad.append(f"{it['id']}: partial_answer tag and PARTIAL marker disagree")
        if has and it["answerable"]:
            bad.append(f"{it['id']}: PARTIAL on an answerable item")
    assert not bad, bad


def test_r2_acceptable_doc_ids(items):
    """R2: optional, non-empty, answerable only, exists, visible, not expected, not hidden."""
    docs = D.corpus()
    bad = []
    for it in items:
        if "acceptable_doc_ids" not in it:
            continue
        acc = it["acceptable_doc_ids"]
        hidden = {d for k, d, *_ in D.marks(it["notes"]) if k == "HIDDEN"}
        if not acc or not it["answerable"]:
            bad.append(f"{it['id']}: empty acceptable_doc_ids or on a refusal")
        for d in acc:
            if d not in docs or not D.visible(D.item_persona(it), docs[d]["meta"]):
                bad.append(f"{it['id']}: acceptable {d} missing or invisible")
            if d in it["expected_doc_ids"] or d in hidden:
                bad.append(f"{it['id']}: acceptable {d} is expected or hidden")
    assert not bad, bad


def test_role_divergent_refusals_have_answerable_twin(items):
    """Every refusal for one role that shares a group tag has an answerable twin for another role."""
    groups: dict[str, list[dict]] = {}
    for it in items:
        for t in it["tags"]:
            if t.startswith("group:"):
                groups.setdefault(t, []).append(it)
    bad = []
    for g, members in groups.items():
        refusals = [m for m in members if not m["answerable"]]
        answered = [m for m in members if m["answerable"]]
        if refusals and not answered:
            bad.append(f"{g}: refusals without an answerable twin")
    assert not bad, bad


def test_owner_validator():
    r = D.run_tool("data/docs/tools/validate_golden.py")
    assert r.returncode == 0 and "RESULT: PASS" in r.stdout, (r.stdout + r.stderr)[-3000:]
