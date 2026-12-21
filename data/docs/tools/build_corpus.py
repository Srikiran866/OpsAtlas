"""Render the OpsAtlas document corpus (T-003).

Usage:  python3 data/docs/tools/build_corpus.py

Reads the hand-written content modules, computes allowed_roles from
data/common/roles.yaml, and writes:
  data/docs/corpus/<doc_id>.md        one file per document (YAML front matter + markdown)
  data/docs/corpus_manifest.jsonl     per-doc hazard notes and section list (for golden writing
                                      and for verify_corpus.py; never indexed by the app)
Deterministic: same inputs give byte-identical output.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import content_faqs  # noqa: E402
import content_policies  # noqa: E402
import content_postmortems  # noqa: E402
import content_runbooks  # noqa: E402
import content_tickets  # noqa: E402
from corpus_lib import (  # noqa: E402
    CORPUS_DIR,
    MANIFEST,
    compute_allowed_roles,
    headings,
    load_roles,
)


def all_docs() -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    for mod in (content_policies, content_runbooks, content_tickets, content_postmortems, content_faqs):
        docs.extend(mod.DOCS)
    return docs


def q(s: str) -> str:
    """Quote a scalar as JSON, which is valid YAML."""
    return json.dumps(s, ensure_ascii=False)


def link_lines(doc: dict[str, Any]) -> list[str]:
    """DB link keys (roles.yaml link_rules C-LINK-1/2): tickets -> tickets.ticket_id, postmortems -> incidents.postmortem_ref."""
    key = {"ticket": "db_ticket_id", "postmortem": "postmortem_ref"}.get(doc["doc_type"])
    if key is None:
        return []
    if not doc.get(key):
        raise SystemExit(f"{doc['doc_id']}: {doc['doc_type']} doc without {key}")
    return [f"{key}: {doc[key]}"]


def render(doc: dict[str, Any], allowed: list[str]) -> str:
    fm = [
        "---",
        f"doc_id: {doc['doc_id']}",
        f"title: {q(doc['title'])}",
        f"doc_type: {doc['doc_type']}",
        f"owner_team: {doc['owner_team']}",
        f"allowed_roles: [{', '.join(allowed)}]",
        f"sensitivity: {doc['sensitivity']}",
        f"version: {q(doc['version'])}",
        f"updated_at: {q(doc['updated_at'])}",
        f"hazards: [{', '.join(doc.get('hazards', []))}]",
        *link_lines(doc),
        "---",
        "",
        f"# {doc['title']}",
        "",
    ]
    return "\n".join(fm) + "\n" + doc["body"].strip() + "\n"


def main() -> None:
    roles = load_roles()
    docs = sorted(all_docs(), key=lambda d: d["doc_id"])
    ids = [d["doc_id"] for d in docs]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise SystemExit(f"duplicate doc_ids: {sorted(dupes)}")
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    for old in CORPUS_DIR.glob("*.md"):
        if old.stem not in ids:
            old.unlink()
    manifest_lines = []
    for doc in docs:
        allowed = compute_allowed_roles(doc, roles)
        (CORPUS_DIR / f"{doc['doc_id']}.md").write_text(render(doc, allowed), encoding="utf-8")
        manifest_lines.append(
            json.dumps(
                {
                    "doc_id": doc["doc_id"],
                    "doc_type": doc["doc_type"],
                    "owner_team": doc["owner_team"],
                    "sensitivity": doc["sensitivity"],
                    "allowed_roles": allowed,
                    "hazards": doc.get("hazards", []),
                    "hazard_notes": doc.get("hazard_notes", {}),
                    "siblings": doc.get("siblings", []),
                    "sections": headings(doc["body"]),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    MANIFEST.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    print(f"wrote {len(docs)} docs to {CORPUS_DIR} and {MANIFEST.name}")


if __name__ == "__main__":
    main()
