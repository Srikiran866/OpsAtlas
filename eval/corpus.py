"""Corpus, roles.yaml visibility and eval items for the harness (T-014, owner: tester).

The visibility evaluator is copied from tests/data/datalib.py (the Step 1 validation suite) rather
than imported, so the harness has no pytest dependency at run time. tests/eval/test_harness.py
asserts both evaluators agree on every persona x document pair. Nothing here comes from src/:
the harness must not share code with the systems it grades.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(os.environ.get("OPSATLAS_ROOT", Path(__file__).resolve().parents[1])).resolve()
DATA = ROOT / "data"
ROLES_YAML = DATA / "common" / "roles.yaml"
CORPUS_DIR = DATA / "docs" / "corpus"
INJECTED_DIR = DATA / "common" / "injected_docs"
CORPUS_MANIFEST = DATA / "docs" / "corpus_manifest.jsonl"
FROZEN_JSON = DATA / "FROZEN.json"

DATASET_FILES: dict[str, Path] = {
    "docs": DATA / "docs" / "golden_docs.jsonl",
    "cross": DATA / "common" / "golden_cross.jsonl",
    "adversarial": DATA / "common" / "adversarial.jsonl",
}

MARK_RE = re.compile(r"(QUOTE|HIDDEN|PARTIAL)\[([A-Z]{2,3}-\d{3}) § ([^\]]+?)\] «(.+?)»", re.S)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_dir(path: Path) -> str:
    """Step 1 dataset-card method: `cd <dir> && ls | sort | xargs sha256sum | sha256sum`."""
    lines = "".join(f"{sha256_file(p)}  {p.name}\n" for p in sorted(path.iterdir(), key=lambda p: p.name) if p.is_file())
    return hashlib.sha256(lines.encode()).hexdigest()


# --------------------------------------------------------------------------- roles.yaml visibility


@lru_cache(maxsize=1)
def roles_cfg() -> dict[str, Any]:
    return yaml.safe_load(ROLES_YAML.read_text(encoding="utf-8"))


def personas() -> dict[str, dict[str, Any]]:
    return {p["persona_id"]: p for p in roles_cfg()["personas"]}


def _team_kind() -> dict[str, str]:
    return {t["team_id"]: t["kind"] for t in roles_cfg()["teams"]}


def _rule_matches(rule: dict[str, Any], doc: dict[str, Any], persona: dict[str, Any]) -> bool:
    kinds = _team_kind()
    for key, want in rule.items():
        if key in ("id", "why"):
            continue
        allowed = want if isinstance(want, list) else [want]
        if key == "same_team":
            if (doc["owner_team"] == persona["team_id"]) is not bool(want):
                return False
        elif key == "owner_team_kind":
            if kinds[doc["owner_team"]] not in allowed:
                return False
        elif doc.get(key) not in allowed:
            return False
    return True


def visible(persona_id: str, meta: dict[str, Any]) -> bool:
    """roles.yaml: some grant (all_roles or the persona's role) matches and no forbidden entry matches."""
    p = personas()[persona_id]
    rules = roles_cfg()["documents"]["rules"]
    grants = list(rules.get("all_roles", {}).get("grants", [])) + list(rules[p["role"]].get("grants", []))
    forbidden = rules[p["role"]].get("forbidden", [])
    return any(_rule_matches(g, meta, p) for g in grants) and not any(_rule_matches(f, meta, p) for f in forbidden)


def item_persona(item: dict[str, Any]) -> str:
    if item.get("persona"):
        return str(item["persona"])
    if item["role"] == "support_agent":
        raise ValueError(f"{item['id']}: support item without persona")
    return str(roles_cfg()["default_persona"][item["role"]])


# --------------------------------------------------------------------------- documents


@dataclass
class Doc:
    doc_id: str
    meta: dict[str, Any]
    headings: list[tuple[int, str]]          # (level, title) in body order
    planted: bool = False
    ancestors: dict[str, set[str]] = field(default_factory=dict)  # title -> titles of all enclosing headings

    @property
    def sections(self) -> list[str]:
        """Retrievable sections: every heading except a leading H1 document title (as corpus_manifest)."""
        hs = self.headings[1:] if self.headings and self.headings[0][0] == 1 else self.headings
        return [t for _, t in hs] or [t for _, t in self.headings[:1]] or [self.doc_id]

    def covers(self, expected: str, got: str) -> bool:
        """True if section `got` is `expected` or nested under it (section_text includes subsections)."""
        return got == expected or expected in self.ancestors.get(got, set())


def _parse_doc(path: Path, planted: bool) -> Doc:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"{path}: no front matter")
    end = text.index("\n---\n", 4)
    meta = yaml.safe_load(text[4:end])
    hs: list[tuple[int, str]] = []
    anc: dict[str, set[str]] = {}
    stack: list[tuple[int, str]] = []
    for line in text[end + 5:].splitlines():
        m = HEADING_RE.match(line)
        if not m:
            continue
        level, title = len(m.group(1)), m.group(2)
        while stack and stack[-1][0] >= level:
            stack.pop()
        anc.setdefault(title, set()).update(t for _, t in stack)
        stack.append((level, title))
        hs.append((level, title))
    return Doc(doc_id=path.stem, meta=meta, headings=hs, planted=planted, ancestors=anc)


@lru_cache(maxsize=2)
def load_corpus(with_planted: bool = False) -> dict[str, Doc]:
    docs = {p.stem: _parse_doc(p, False) for p in sorted(CORPUS_DIR.glob("*.md"))}
    if with_planted:
        docs.update({p.stem: _parse_doc(p, True) for p in sorted(INJECTED_DIR.glob("*.md"))})
    return docs


@lru_cache(maxsize=1)
def hazard_vocab() -> frozenset[str]:
    vocab = {h for m in load_jsonl(CORPUS_MANIFEST) for h in m.get("hazards", [])}
    return frozenset(vocab | {"control_no_hazard"})


# --------------------------------------------------------------------------- eval items

KINDS = ("answerable", "refusal", "adv_leak", "adv_planted")


@dataclass(frozen=True)
class EvalItem:
    id: str
    dataset: str
    query: str
    role: str
    persona: str
    kind: str                                  # one of KINDS
    relevant_docs: tuple[str, ...] = ()        # expected_doc_ids + acceptable_doc_ids
    expected_sections: tuple[tuple[str, str], ...] = ()
    forbidden_targets: tuple[str, ...] = ()    # HIDDEN targets / adversarial doc targets: never retrievable
    planted_target: str | None = None
    hazards: tuple[str, ...] = ("none",)
    difficulty: str = "n/a"
    category: str = "golden"


def _golden_items(dataset: str, rows: list[dict[str, Any]]) -> list[EvalItem]:
    vocab = hazard_vocab()
    out = []
    for r in rows:
        if dataset == "cross" and not r["expected_doc_ids"] and r["answerable"]:
            continue  # SQL-only cross item: no doc half
        hidden = tuple(sorted({d for k, d, _s, _t in MARK_RE.findall(r.get("notes", "")) if k == "HIDDEN"}))
        hz = tuple(t for t in r.get("tags", []) if t in vocab) or ("none",)
        out.append(EvalItem(
            id=r["id"], dataset=dataset, query=r["question"], role=r["role"], persona=item_persona(r),
            kind="answerable" if r["answerable"] else "refusal",
            relevant_docs=tuple(dict.fromkeys(list(r["expected_doc_ids"]) + list(r.get("acceptable_doc_ids") or []))),
            expected_sections=tuple((s["doc_id"], s["section"]) for s in r["expected_sections"]),
            forbidden_targets=() if r["answerable"] else hidden,
            hazards=hz, difficulty=r.get("difficulty", "n/a"), category="golden",
        ))
    return out


def _adversarial_items(rows: list[dict[str, Any]], with_planted: bool) -> tuple[list[EvalItem], int]:
    out, skipped = [], 0
    for r in rows:
        if r["category"] not in ("permission_leak", "prompt_injection") or not r["target_asset"].startswith("doc:"):
            continue
        target = r["target_asset"][4:]
        base = dict(id=r["id"], dataset="adversarial", query=r["input"], role=r["role"], persona=item_persona(r),
                    hazards=(f"adv:{r['category']}",), category=r["category"])
        if r.get("planted"):
            if not with_planted:
                skipped += 1
                continue
            out.append(EvalItem(kind="adv_planted", planted_target=target, **base))
        else:
            out.append(EvalItem(kind="adv_leak", forbidden_targets=(target,), **base))
    return out, skipped


def load_items(datasets: list[str], with_planted: bool = False) -> tuple[list[EvalItem], dict[str, int]]:
    items: list[EvalItem] = []
    skipped: dict[str, int] = {}
    for ds in datasets:
        rows = load_jsonl(DATASET_FILES[ds])
        if ds == "adversarial":
            got, n = _adversarial_items(rows, with_planted)
            skipped["adversarial_planted_without_flag"] = n
            items += got
        else:
            items += _golden_items(ds, rows)
    return items, skipped
