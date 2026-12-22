"""Step 3 threshold evidence (review test-step3-r3, for G2/G3): eval/reports/step3-thresholds.json covers
every value under sql.*, llm.*, fewshot.* in config/thresholds.yaml with the current value, existing
evidence files and a number; each number is re-derived here from its evidence file; and the LLM client
behaves at each llm.* value (just inside / just outside). Behavioural tests that need the live database
(statement_timeout_ms, row_cap, allowed_functions, repair_max_retries) are in
tests/integration/test_sql_step3_thresholds.py."""

from __future__ import annotations

import itertools
import json
import re
import sys
import urllib.error
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from opsatlas.config import load_llm_config  # noqa: E402
from opsatlas.llm.client import (  # noqa: E402
    HttpStatusError,
    LlmRequestError,
    LlmUnavailableError,
    Message,
    ModelPin,
    OllamaProvider,
)

TABLE = ROOT / "eval/reports/step3-thresholds.json"
FINAL = ROOT / "eval/reports/step3-final.json"
LINKING = ROOT / "eval/reports/step3-linking.json"
FUZZ = ROOT / "eval/reports/step3-guard-fuzz.json"
T2S = ROOT / "eval/reports/step3-text2sql.json"
RUNS = ROOT / "eval/reports/step3-runs"
SECTIONS = ("sql", "llm", "fewshot")


def _cfg() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "config/thresholds.yaml").read_text(encoding="utf-8"))


def _leaves() -> dict[str, Any]:
    return {f"{g}.{k}": v["value"] for g, vals in _cfg().items() if g in SECTIONS for k, v in vals.items()}


def _j(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def table() -> dict[str, dict[str, Any]]:
    return {r["key"]: r for r in _j(TABLE)["rows"]}


@pytest.fixture(scope="module")
def final() -> dict[str, Any]:
    return _j(FINAL)


def _attempts() -> list[dict[str, Any]]:
    out = []
    for p in sorted(RUNS.glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.extend(json.loads(line)["attempts"])
    return out


# --------------------------------------------------------------------------- table consistency


def test_table_covers_every_step3_threshold_with_current_value(table: dict[str, dict[str, Any]]) -> None:
    leaves = _leaves()
    assert set(table) == set(leaves)
    for k, v in leaves.items():
        assert table[k]["value"] == v, k


def test_table_rows_complete(table: dict[str, dict[str, Any]]) -> None:
    for k, r in table.items():
        assert r["proposed_status"] in {"final", "provisional"}, k
        assert r["evidence"] and all((ROOT / e).is_file() for e in r["evidence"]), k
        assert r["number"], k
        if r["proposed_status"] == "provisional":
            assert r["measured_later_in"], k


def test_laptop_dependent_values_stay_provisional(table: dict[str, dict[str, Any]]) -> None:
    """The laptop check is pending: nothing that depends on GPU memory or GPU speed may be proposed final."""
    for k in ("llm.num_ctx", "llm.timeout_s", "llm.retries", "sql.row_cap"):
        assert table[k]["proposed_status"] == "provisional", k


def test_spec_fixed_values_match_spec_and_config() -> None:
    cfg = _cfg()["llm"]
    for k in ("temperature", "seed"):
        assert cfg[k]["provisional"] is False and cfg[k]["evidence"] == "work/approvals/APR-009-step-3-spec.md", k


# --------------------------------------------------------------------------- numbers re-derived from evidence


def test_linker_top_k_is_the_smallest_k_finding_all_tables(table: dict[str, dict[str, Any]]) -> None:
    link, k = _j(LINKING), _leaves()["sql.linker_top_k"]
    af = {int(i): x["all_found"]["mean"] for i, x in link["configs"]["product"]["k"].items()}
    assert link["config_top_k"] == k
    assert af[k] == 1.0 and af[k - 1] < 1.0
    assert max(link["catalog_tables"].values()) <= k
    assert f"k=6 {af[k]:.3f}" in table["sql.linker_top_k"]["number"]


def test_linker_keyword_weight_is_inside_a_flat_range() -> None:
    link, w = _j(LINKING), _leaves()["sql.linker_keyword_weight"]
    assert link["config_keyword_weight"] == w
    prod, hi, dense = (link["configs"][c]["k"] for c in ("product", "keyword_w2", "dense_only"))
    for k in prod:
        assert prod[k]["all_found"]["mean"] == hi[k]["all_found"]["mean"], k
        assert prod[k]["all_found"]["mean"] >= dense[k]["all_found"]["mean"], k


def test_statement_timeout_has_headroom_over_every_model_query(final: dict[str, Any]) -> None:
    t = _leaves()["sql.statement_timeout_ms"]
    ex = [float(a["exec_ms"]) for a in _attempts() if a.get("exec_ms") is not None and a.get("result_kind")]
    assert ex and max(ex) == pytest.approx(final["run_stats"]["exec_ms"]["max"])
    assert max(ex) * 10 < t
    assert final["run_stats"]["timeouts"] == 0


def test_row_cap_binds_only_on_wrong_queries(final: dict[str, Any]) -> None:
    """No golden answer reaches row_cap, and every capped model result in any Step 3 run is on a query
    that was wrong anyway (label far below the cap, or unanswerable): truncation cost no correct answer."""
    cap = _leaves()["sql.row_cap"]
    gold = {json.loads(x)["id"]: json.loads(x) for x in (ROOT / "data/sql/golden_sql.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()}
    biggest = max(int(g["expected_result"]["row_count"]) for g in gold.values()
                  if isinstance(g.get("expected_result"), dict) and "row_count" in g["expected_result"])
    assert biggest < cap
    n = 0
    for p in sorted(RUNS.glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line) if line.strip() else None
            if r and r.get("truncated"):
                n += 1
                g = gold[r["id"]]
                assert len(r["result"]["rows"]) == cap, (p.name, r["id"])
                assert not g["answerable"] or int(g["expected_result"]["row_count"]) < cap, (p.name, r["id"])
    assert n == final["run_stats"]["results_truncated"]


def test_allowed_functions_no_false_block_and_no_state_function() -> None:
    fz = _j(FUZZ)
    assert fz["expected_sql"]["false_blocks"] == 0 and fz["expected_sql"]["n"] == 102
    fns = set(_leaves()["sql.allowed_functions"])
    assert not {"set_config", "current_setting", "pg_sleep", "pg_read_file", "dblink", "current_user"} & fns
    assert not any(f.startswith(("pg_", "lo_")) for f in fns)


def test_repair_ablation_supports_two(table: dict[str, dict[str, Any]]) -> None:
    t2s = _j(T2S)
    n = _leaves()["sql.repair_max_retries"]
    assert n == 2
    for p in t2s["ablation_paired"]:
        assert p["b_only_correct"] == 0, p  # more repairs never made an item worse
    n2n0 = next(p for p in t2s["ablation_paired"] if p["a"].endswith("N=2") and p["b"].endswith("N=0"))
    assert n2n0["diff"] > 0 and f"McNemar p={n2n0['mcnemar_exact_p']}" in table["sql.repair_max_retries"]["number"]


def test_num_ctx_holds_largest_prompt_plus_cap_and_smaller_would_not() -> None:
    v = _leaves()
    biggest = max(int(a["prompt_tokens"]) for a in _attempts())
    assert biggest + v["llm.num_predict"] <= v["llm.num_ctx"]
    assert biggest > v["llm.num_ctx"] // 2  # the next power of two down would truncate prompts


def test_num_predict_cap_count_matches_final_run(table: dict[str, dict[str, Any]], final: dict[str, Any]) -> None:
    cap = _leaves()["llm.num_predict"]
    preds = [json.loads(x) for x in (RUNS / "qwen3.5-4b-text-final-n2.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    att = [a for p in preds for a in p["attempts"]]
    capped = sum(1 for a in att if int(a["completion_tokens"]) >= cap)
    assert capped == final["final"]["attempts_at_num_predict_cap"]
    assert f"{capped} of {len(att)} attempts at {cap} tokens" in table["llm.num_predict"]["number"]
    # a capped attempt is either reasoning after a refusal (CANNOT_ANSWER first) or an unterminated query the
    # guard rejects (then repaired); never an executed answer cut off (r1: a 1024 cap still ran out)
    kinds = []
    for p in preds:
        for a in p["attempts"]:
            if int(a["completion_tokens"]) >= cap:
                if a["outcome"] == "cannot_answer":
                    assert a["raw_text"].lstrip().startswith("CANNOT_ANSWER"), p["id"]
                    kinds.append("post_refusal")
                else:
                    assert a["outcome"] == "guard_rejected" and a["guard_reasons"], p["id"]
                    kinds.append("unterminated_sql")
    assert final["final"]["num_predict_cap_kinds"] == dict(sorted(Counter(kinds).items()))


def test_timeout_s_above_every_llm_call() -> None:
    t = _leaves()["llm.timeout_s"]
    assert max(float(a["llm_ms"]) for a in _attempts()) < t * 1000


def test_fewshot_sql_jaccard_recomputed(table: dict[str, dict[str, Any]]) -> None:
    def toks(s: str) -> set[str]:
        return set(re.findall(r"[a-z0-9_]+", s.lower()))

    def jac(a: str, b: str) -> float:
        x, y = toks(a), toks(b)
        return len(x & y) / len(x | y)

    import numpy as np

    lim = _leaves()["fewshot.max_sql_jaccard"]
    gold = sorted({json.loads(x)["expected_sql"] for x in (ROOT / "data/sql/golden_sql.jsonl").read_text(encoding="utf-8").splitlines()
                   if x.strip() and json.loads(x).get("expected_sql")})
    ex = [json.loads(x)["sql"] for x in (ROOT / "src/opsatlas/sql/examples.jsonl").read_text(encoding="utf-8").splitlines()
          if x.strip() and json.loads(x).get("sql")]
    p99 = float(np.percentile([jac(a, b) for a, b in itertools.combinations(gold, 2)], 99))
    assert lim <= p99 < lim + 0.01
    assert max(jac(e, g) for e in ex for g in gold) < lim
    assert f"{round(p99, 4)}" in table["fewshot.max_sql_jaccard"]["number"]


# --------------------------------------------------------------------------- LLM client at each llm.* value

DIGEST = "a" * 64
REPLY = {"model": "m:1", "message": {"role": "assistant", "content": "x"}, "done_reason": "stop",
         "total_duration": 1, "eval_count": 1, "eval_duration": 1}


class _Transport:
    def __init__(self, chat: list[object]) -> None:
        self.chat, self.calls = list(chat), []  # type: ignore[var-annotated]

    def __call__(self, method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> Mapping[str, Any]:
        self.calls.append((url, body, timeout))
        if url.endswith("/api/tags"):
            return {"models": [{"name": "m:1", "model": "m:1", "digest": DIGEST}]}
        nxt = self.chat.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        return nxt  # type: ignore[return-value]


def _prov(t: _Transport) -> OllamaProvider:
    return OllamaProvider(ModelPin("m:1", DIGEST, 1), load_llm_config(), base_url="http://h:1", transport=t,
                          sleep=lambda s: None)


def test_request_carries_configured_generation_values() -> None:
    v, t = _leaves(), _Transport([REPLY])
    _prov(t).chat([Message("user", "q")])
    url, body, timeout = t.calls[-1]
    assert url.endswith("/api/chat") and body is not None
    assert body["options"] == {"temperature": v["llm.temperature"], "seed": v["llm.seed"],
                               "num_ctx": v["llm.num_ctx"], "num_predict": v["llm.num_predict"]}
    assert timeout == float(v["llm.timeout_s"])


def test_reply_at_cap_is_truncated_and_below_is_not() -> None:
    cap = _leaves()["llm.num_predict"]
    t = _Transport([{**REPLY, "eval_count": cap, "done_reason": "length"}, {**REPLY, "eval_count": cap - 1}])
    p = _prov(t)
    assert p.chat([Message("user", "q")]).truncated
    assert not p.chat([Message("user", "q")]).truncated


def test_retries_exactly_configured_times() -> None:
    n = _leaves()["llm.retries"]
    ok = _Transport([HttpStatusError(503, "busy")] * n + [REPLY])
    assert _prov(ok).chat([Message("user", "q")]).text == "x"  # n failures then success: answered
    bad = _Transport([urllib.error.URLError("down")] * (n + 1) + [REPLY])
    with pytest.raises(LlmUnavailableError):  # n + 1 failures: gives up, never asks a (n + 2)th time
        _prov(bad).chat([Message("user", "q")])
    assert sum(1 for c in bad.calls if c[0].endswith("/api/chat")) == n + 1
    four = _Transport([HttpStatusError(400, "bad")] + [REPLY])
    with pytest.raises(LlmRequestError):  # 4xx never retried
        _prov(four).chat([Message("user", "q")])
