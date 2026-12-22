"""Attribute the qwen3.5:4b -> qwen3.5:4b-text accuracy change to the TAG or to the PROMPT (test-step3-r2).

The bake-off run (qwen3.5:4b, old system prompt) and the after-fixes run (qwen3.5:4b-text, new system
prompt, ADR 0009 addendum) differ in two things at once. This script separates them on a set of items
by sending the FIRST-attempt messages straight to Ollama (same request body as opsatlas.llm.client):

* ``new/base``  new prompt -> qwen3.5:4b
* ``new/text``  new prompt -> qwen3.5:4b-text   (should equal the after-fixes run's first attempt)
* ``old/text``  old prompt -> qwen3.5:4b-text   (should equal the bake-off run's first attempt if the tag
  changes nothing)

"old" is the bake-off wording, which is the production prompt again since commit 784a6be (ADR 0009
addendum, r2 F4 revert); "new" is the 98831e7 wording (two lines). Either variant is built from the product
system message by swapping exactly those lines, and the script fails loudly if the product prompt holds
neither wording (or both). Messages are built with the product generator and linker
(opsatlas.tools.laptop_snapshot.main, item list patched).

    PGHOST=/tmp/pg python3 -m eval.step3_attribution --ids SQL-002,SQL-019 --out eval/reports/step3-runs/attribution.json
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

NEW_LINES = ("2. a single line: CANNOT_ANSWER: <reason in at most 15 words>\n"
             "Write nothing after the code block or the CANNOT_ANSWER line.\n")
OLD_LINES = "2. a single line: CANNOT_ANSWER: <short reason>\n"
RUNS = ROOT / "eval/reports/step3-runs"


def first_attempts(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out[r["id"]] = r["attempts"][0]["raw_text"]
    return out


def system_variant(sys_msg: str, old: bool) -> str:
    """Return the system message with the bake-off ("old") or 98831e7 ("new") CANNOT_ANSWER lines."""
    has_new, has_old = NEW_LINES in sys_msg, OLD_LINES in sys_msg
    if has_new == has_old:
        raise ValueError("system prompt holds neither or both CANNOT_ANSWER wordings; update NEW_LINES/OLD_LINES")
    if old:
        return sys_msg.replace(NEW_LINES, OLD_LINES) if has_new else sys_msg
    return sys_msg.replace(OLD_LINES, NEW_LINES) if has_old else sys_msg


def chat(base_url: str, model: str, messages: list[dict[str, str]], options: dict[str, Any], timeout: float) -> str:
    body = {"model": model, "messages": messages, "stream": False, "options": options, "think": False}
    req = urllib.request.Request(base_url + "/api/chat", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - local Ollama only
        return str(json.loads(resp.read())["message"]["content"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--base-url", default="http://127.0.0.1:11434")
    a = ap.parse_args(argv)
    ids = tuple(a.ids.split(","))

    from opsatlas.tools import laptop_snapshot as LS

    LS.LAPTOP_ITEMS = ids
    snap_path = a.out.with_suffix(".snapshot.json")
    LS.main(["--out", str(snap_path)])
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    opts, timeout = snap["options"], float(snap["timeout_s"])
    rec_text = first_attempts(RUNS / "qwen3.5-4b-text-n2.jsonl")
    rec_base = first_attempts(RUNS / "qwen3.5-4b-n2.jsonl")

    def variant(msgs: list[dict[str, str]], old: bool) -> list[dict[str, str]]:
        return [{**msgs[0], "content": system_variant(msgs[0]["content"], old)}, *msgs[1:]]

    rows: dict[str, dict[str, Any]] = {it["id"]: {"id": it["id"]} for it in snap["items"]}
    for name, model, old in (("new/text", "qwen3.5:4b-text", False), ("old/text", "qwen3.5:4b-text", True),
                             ("new/base", "qwen3.5:4b", False)):
        for m in ("qwen3.5:4b", "qwen3.5:4b-text"):
            if m != model:
                chat_unload = {"model": m, "keep_alive": 0}
                urllib.request.urlopen(urllib.request.Request(  # noqa: S310
                    a.base_url + "/api/generate", data=json.dumps(chat_unload).encode(), method="POST"), timeout=60).read()
        for it in snap["items"]:
            rows[it["id"]][name] = chat(a.base_url, model, variant(it["messages"], old), opts, timeout)
            print(name, it["id"], flush=True)
    summary = {
        "new/text == recorded text run (first attempt)": sum(r["new/text"] == rec_text[i] for i, r in rows.items()),
        "old/text == recorded bake-off run (first attempt)": sum(r["old/text"] == rec_base[i] for i, r in rows.items()),
        "new/base == new/text (tag effect, same prompt)": sum(r["new/base"] == r["new/text"] for r in rows.values()),
        "n": len(rows),
    }
    for i, r in rows.items():
        r["recorded_text_first"] = rec_text[i]
        r["recorded_base_first"] = rec_base[i]
    a.out.write_text(json.dumps({"summary": summary, "items": list(rows.values())}, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
