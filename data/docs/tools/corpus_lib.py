"""Shared helpers for the OpsAtlas document corpus generator (T-003).

Content lives in the content_*.py modules as explicit, hand-written markdown bodies.
This module only holds:
  * the access-rule evaluator that turns roles.yaml `documents.rules` into allowed_roles,
  * `derive()`, used ONLY for the deliberate near_duplicate_version hazard docs,
  * small parsing helpers shared by build_corpus.py and verify_corpus.py.
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[3]
ROLES_YAML = REPO / "data" / "common" / "roles.yaml"
CORPUS_DIR = REPO / "data" / "docs" / "corpus"
MANIFEST = REPO / "data" / "docs" / "corpus_manifest.jsonl"

HAZARDS = (
    "near_duplicate_version",
    "exact_code_or_id",
    "paraphrase_only",
    "whole_table",
    "split_fact",
)
DOC_TYPES = ("policy", "runbook", "ticket", "postmortem", "faq")
SENSITIVITIES = ("public", "internal", "restricted")
ROLE_ORDER = ("finance_analyst", "sre_engineer", "support_agent")


def load_roles() -> dict[str, Any]:
    with ROLES_YAML.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _matches(rule: dict[str, Any], doc: dict[str, Any], kinds: dict[str, str], same_team: bool) -> bool:
    """True if every matcher key present in `rule` matches `doc` (lists mean 'any of')."""
    for key, want in rule.items():
        if key in ("id", "why"):
            continue
        if key == "same_team":
            if bool(want) != same_team:
                return False
            continue
        if key == "owner_team_kind":
            have = kinds[doc["owner_team"]]
        else:
            have = doc[key]
        allowed = want if isinstance(want, list) else [want]
        if have not in allowed:
            return False
    return True


def compute_allowed_roles(doc: dict[str, Any], roles: dict[str, Any]) -> list[str]:
    """allowed_roles per roles.yaml: visible = any grant matches and no forbidden entry matches.

    Tickets are team-scoped; roles.yaml says allowed_roles still lists support_agent, so the
    evaluation uses same_team=True (the owning team's own agents).
    """
    kinds = {t["team_id"]: t["kind"] for t in roles["teams"]}
    rules = roles["documents"]["rules"]
    global_grants = rules.get("all_roles", {}).get("grants", [])
    out = []
    for role in roles["roles"]:
        r = rules.get(role, {})
        grants = list(global_grants) + list(r.get("grants", []))
        granted = any(_matches(g, doc, kinds, same_team=True) for g in grants)
        denied = any(_matches(f, doc, kinds, same_team=True) for f in r.get("forbidden", []))
        if granted and not denied:
            out.append(role)
    return sorted(out, key=ROLE_ORDER.index)


def derive(base: dict[str, Any], *, replace: list[tuple[str, str]], **meta: Any) -> dict[str, Any]:
    """Build a deliberate near-duplicate version of `base`.

    Every `old` string must occur in the base body, so a typo cannot silently produce an
    identical copy. Meta keys (doc_id, version, updated_at, hazards, hazard_notes, ...) override.
    """
    doc = copy.deepcopy(base)
    body = doc["body"]
    for old, new in replace:
        if old not in body:
            raise ValueError(f"derive({meta.get('doc_id')}): text not found in base: {old[:60]!r}")
        body = body.replace(old, new)
    doc["body"] = body
    doc.update(meta)
    return doc


HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$", re.MULTILINE)


def headings(body: str) -> list[str]:
    return [m.group(2) for m in HEADING_RE.finditer(body)]


def split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---\n"):
        raise ValueError("missing front matter")
    end = text.index("\n---\n", 4)
    return yaml.safe_load(text[4:end]), text[end + 5 :]


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text))


def approx_tokens(text: str) -> int:
    return round(word_count(text) * 1.3)
