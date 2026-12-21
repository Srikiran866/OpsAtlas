"""Blind-labeler helper: run one read-only query as a sampled item's role login and persona (RLS applied).

Usage: python3 -I eval/agreement/run_as_persona.py <ITEM-ID> "<SELECT ...>"
Prints the result JSON ({"columns", "rows", "row_count"} or {"error": {"sqlstate", "message"}}), which can be
pasted into labels_blind.jsonl as `answer_result`. Reads only blind_sheet.jsonl, never the labels.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "data"))
sys.path.insert(0, str(ROOT / "eval" / "agreement"))
import datalib as D  # noqa: E402
from compute_kappa import READ_ONLY, WRITE_WORDS  # noqa: E402


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    item_id, sql = sys.argv[1], sys.argv[2]
    rows = {r["id"]: r for r in D.load_jsonl(ROOT / "eval" / "agreement" / "blind_sheet.jsonl")}
    if item_id not in rows:
        print(f"{item_id} is not in the blind sheet")
        return 2
    if not READ_ONLY.match(sql) or WRITE_WORDS.search(sql):
        print("only a single read-only SELECT/WITH is allowed")
        return 2
    r = rows[item_id]
    print(json.dumps(D.run_as(r["db_login_role"], D.personas()[r["persona"]], sql), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
