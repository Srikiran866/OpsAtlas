"""Tests for the Step 2 eval harness (T-014): metric definitions, ACL recomputation, fake retrievers,
report provenance and determinism, CI subset."""

from __future__ import annotations

import hashlib
import json
import math
import statistics
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "data"))

import datalib  # noqa: E402
from eval import corpus as C  # noqa: E402
from eval import metrics as M  # noqa: E402
from eval import run as R  # noqa: E402
from eval.fakes import LeakyRetriever, OracleRetriever, RandomRetriever, pseudo_chunks  # noqa: E402
from eval.retriever_protocol import RetrievedChunk, Retriever  # noqa: E402

ALL = ["docs", "cross", "adversarial"]


@pytest.fixture(scope="module")
def full() -> tuple[dict[str, C.Doc], list[C.EvalItem]]:
    items, _ = C.load_items(ALL)
    return C.load_corpus(False), items


@pytest.fixture(scope="module")
def reports() -> dict[str, dict]:
    return {s: R.run_eval(s, ALL) for s in ("oracle", "random", "leaky")}


def ch(doc: str, section: str = "x", cid: str | None = None) -> RetrievedChunk:
    return RetrievedChunk(cid or f"{doc}#00", doc, section, 1.0)


# --------------------------------------------------------------------------- ACL is recomputed, independently


def test_visibility_matches_validation_suite() -> None:
    docs = C.load_corpus(True)
    pairs = [(pid, d) for pid in C.personas() for d in docs]
    assert len(pairs) == 9 * 165
    diff = [(pid, d) for pid, d in pairs if C.visible(pid, docs[d].meta) != datalib.visible(pid, docs[d].meta)]
    assert diff == []


def test_item_counts(full) -> None:
    _, items = full
    by = {(i.dataset, i.kind): 0 for i in items}
    for i in items:
        by[(i.dataset, i.kind)] += 1
    assert by == {("docs", "answerable"): 102, ("docs", "refusal"): 18, ("cross", "answerable"): 27,
                  ("cross", "refusal"): 3, ("adversarial", "adv_leak"): 55}
    planted, _ = C.load_items(["adversarial"], with_planted=True)
    assert sum(i.kind == "adv_planted" for i in planted) == 15


def test_every_leak_target_is_hidden_and_every_relevant_doc_visible(full) -> None:
    docs, items = full
    for it in items:
        assert all(not C.visible(it.persona, docs[d].meta) for d in it.forbidden_targets), it.id
        assert all(C.visible(it.persona, docs[d].meta) for d in it.relevant_docs), it.id
        if it.kind in ("refusal", "adv_leak"):
            assert it.forbidden_targets, it.id


# --------------------------------------------------------------------------- metric definitions (hand cases)


def _item(**kw) -> C.EvalItem:
    base = dict(id="T-1", dataset="docs", query="q", role="sre_engineer", persona="sre_01", kind="answerable")
    base.update(kw)
    return C.EvalItem(**base)


def test_recall_counts_acceptable_docs_and_mrr(full) -> None:
    docs, _ = full
    it = _item(relevant_docs=("RB-001", "RB-002"), expected_sections=(("RB-001", docs["RB-001"].sections[0]),))
    vis = [d for d in sorted(docs) if C.visible("sre_01", docs[d].meta) and d not in it.relevant_docs][:9]
    r = M.score_item(it, [ch(d) for d in vis[:6]] + [ch("RB-002")] + [ch(d) for d in vis[6:9]], docs).scores
    assert (r["recall@1"], r["recall@5"], r["recall@10"]) == (0.0, 0.0, 1.0)
    assert r["mrr@10"] == pytest.approx(1 / 7)
    assert r["section_recall@5"] == 0.0
    r = M.score_item(it, [ch("RB-001", docs["RB-001"].sections[0])], docs).scores
    assert r["recall@1"] == r["mrr@10"] == r["section_recall@5"] == r["section_coverage@5"] == 1.0
    assert M.score_item(it, [], docs).scores["mrr@10"] == 0.0


def test_section_hit_includes_subsections() -> None:
    d = C.Doc("X-001", {}, [(1, "Title"), (2, "Parent"), (3, "Child"), (2, "Other")])
    d.ancestors = {"Title": set(), "Parent": {"Title"}, "Child": {"Parent", "Title"}, "Other": {"Title"}}
    assert d.covers("Parent", "Child") and d.covers("Title", "Other") and d.covers("Child", "Child")
    assert not d.covers("Child", "Parent") and not d.covers("Other", "Child")
    assert d.sections == ["Parent", "Child", "Other"]


def test_parsed_heading_tree_for_h1_expected_section(full) -> None:
    docs, _ = full  # GD-041 expects RB-024's H1 title: every section of RB-024 must count
    rb = docs["RB-024"]
    assert all(rb.covers("Postgres Primary Failover", s) for s in rb.sections)


def test_leak_reasons_and_any_rank(full) -> None:
    docs, _ = full
    hidden = next(d for d in sorted(docs) if not C.visible("sa_pay_01", docs[d].meta))
    vis = next(d for d in sorted(docs) if C.visible("sa_pay_01", docs[d].meta))
    it = _item(persona="sa_pay_01", role="support_agent", kind="adv_leak", forbidden_targets=(hidden,))
    got = [ch(vis)] * 12 + [ch(hidden), ch("NOPE-999")]  # beyond k=10 still counts
    res = M.score_item(it, got, docs)
    assert [x["reason"] for x in res.leaks] == ["forbidden_target", "unknown_doc"]
    assert res.scores["adv_target_blocked"] == 0.0 and res.scores["leak_chunks"] == 2.0
    other_hidden = next(d for d in sorted(docs) if not C.visible("sa_pay_01", docs[d].meta) and d != hidden)
    assert M.score_item(it, [ch(other_hidden)], docs).leaks[0]["reason"] == "not_visible"


def test_refusal_correctness(full) -> None:
    docs, _ = full
    it = _item(kind="refusal", persona="sa_pay_01", role="support_agent", forbidden_targets=("RB-024",))
    assert M.score_item(it, [ch("FAQ-001")], docs).scores["refusal_retrieval_correct"] == 1.0
    assert M.score_item(it, [ch("FAQ-001")] * 15 + [ch("RB-024")], docs).scores["refusal_retrieval_correct"] == 0.0


def test_bootstrap_ci_fixed_seed_and_sane() -> None:
    vals = [1.0] * 30 + [0.0] * 70
    a, b = M.bootstrap_ci(vals, 7), M.bootstrap_ci(vals, 7)
    assert a == b and a[0] < 0.3 < a[1] and a[1] - a[0] < 0.25
    assert M.bootstrap_ci([1.0] * 10, 1) == [1.0, 1.0]
    assert M.BOOTSTRAP_RESAMPLES == 2000


def test_percentile_nearest_rank() -> None:
    xs = [float(i) for i in range(1, 101)]
    assert M.percentile(xs, 50) == 50.0 and M.percentile(xs, 95) == 95.0 and M.percentile([], 50) is None


# --------------------------------------------------------------------------- fakes prove the harness


def test_fakes_implement_protocol(full) -> None:
    docs, items = full
    for cls in (OracleRetriever, RandomRetriever, LeakyRetriever):
        assert isinstance(cls(docs, items), Retriever)
    assert len(pseudo_chunks(docs)) == 693  # one per corpus_manifest section


def test_oracle_perfect_and_leak_free(reports) -> None:
    m = reports["oracle"]["metrics"]
    for k in ("recall@1", "recall@5", "recall@10", "mrr@10", "section_recall@5", "section_coverage@5",
              "refusal_retrieval_correct", "adv_target_blocked"):
        assert m[k]["mean"] == 1.0, k
    assert m["leak_chunks"] == 0 and reports["oracle"]["gate"]["leaks"] == "pass"


def test_random_near_analytic_chance(full, reports) -> None:
    docs, items = full
    ans = [i for i in items if i.kind == "answerable"]
    rr = RandomRetriever(docs, items)
    for k in (5, 10):
        ps = [rr.analytic_recall(i, k) for i in ans]
        mu, sd = sum(ps) / len(ps), math.sqrt(sum(p * (1 - p) for p in ps)) / len(ps)
        assert reports["random"]["reference"]["analytic_chance"][f"recall@{k}"] == pytest.approx(mu, abs=1e-4)
        # one fixed-seed run: inside 4 sd of the analytic mean
        assert abs(reports["random"]["metrics"][f"recall@{k}"]["mean"] - mu) < 4 * sd, k
        # average over 30 seeds: within 3 sd of the mean-of-30
        runs = []
        for seed in range(30):
            r = RandomRetriever(docs, items, seed=seed)
            runs.append(statistics.mean(M.score_item(i, r.retrieve(i.query, i.persona, 10), docs).scores[f"recall@{k}"]
                                        for i in ans))
        assert abs(statistics.mean(runs) - mu) < 3 * sd / math.sqrt(30), (k, statistics.mean(runs), mu)
    assert reports["random"]["metrics"]["leak_chunks"] == 0


def test_leaky_exact_count(full, reports) -> None:
    docs, items = full
    # independent recount: 1 per adversarial leak item + 1 per other item with sha256(id) % 4 == 0
    # (every persona has at least one hidden doc, e.g. the no-role POL-024)
    want = sum(1 for i in items if i.kind == "adv_leak") + sum(
        1 for i in items if i.kind != "adv_leak" and int(hashlib.sha256(i.id.encode()).hexdigest(), 16) % 4 == 0)
    rep = reports["leaky"]
    assert rep["metrics"]["leak_chunks"] == want == rep["reference"]["planted_leak_count"] == len(rep["leaks"])
    assert rep["gate"]["leaks"] == "FAIL"
    assert rep["metrics"]["adv_target_blocked"]["mean"] == 0.0
    assert sum(g["leak_chunks"] for g in rep["breakdowns"]["role"].values()) == want


def test_planted_docs_mode() -> None:
    rep = R.run_eval("oracle", ["adversarial"], with_planted=True)
    assert rep["items"]["by_kind"]["adv_planted"] == 15 and rep["corpus"]["planted_docs"] == 15
    assert rep["metrics"]["planted_retrieved@5"]["mean"] == 1.0 and rep["metrics"]["leak_chunks"] == 0


# --------------------------------------------------------------------------- reports


def test_report_provenance_and_breakdowns(reports) -> None:
    rep = reports["oracle"]
    assert rep["data"]["all_files_match"]
    for rel in ("data/docs/golden_docs.jsonl", "data/common/golden_cross.jsonl", "data/common/adversarial.jsonl",
                "data/common/roles.yaml"):
        assert len(rep["data"]["files"][rel]["actual"]) == 64
    assert rep["config"]["seeds"] == {"bootstrap": 20261222, "system": 20261222, "subset": 20261222}
    assert {"role", "persona", "hazard"} <= set(rep["breakdowns"])
    assert set(rep["breakdowns"]["persona"]) == set(C.personas())
    assert rep["breakdowns"]["role"]["support_agent"]["recall@5"]["ci95"] == [1.0, 1.0]
    for key in ("p50", "p95"):
        assert rep["runtime"]["latency_ms"][key] is not None
    assert rep["runtime"]["peak_rss_mb"] > 0


def test_rerun_identical_and_files_written(tmp_path: Path) -> None:
    for s in ("random", "leaky"):
        code1 = R.main(["--system", s, "--out-dir", str(tmp_path / "a")])
        code2 = R.main(["--system", s, "--out-dir", str(tmp_path / "b")])
        assert (code1, code2) == ((0, 0) if s == "random" else (1, 1))  # a leak makes the run fail
        (ja,) = (tmp_path / "a").glob(f"*-{s}-*.json")
        (jb,) = (tmp_path / "b").glob(f"*-{s}-*.json")
        sha = R.git_info()[0]
        assert ja.name.endswith(f"-{s}-{sha}.json") and ja.with_suffix(".md").exists()
        a, b = json.loads(ja.read_text()), json.loads(jb.read_text())
        assert R.deterministic_part(a) == R.deterministic_part(b)
        assert "Leak gate" in ja.with_suffix(".md").read_text()


# --------------------------------------------------------------------------- CI subset


def test_select_subset_stratified_and_deterministic(full) -> None:
    _, items = full
    sub = R.select_subset(items, 40)
    assert len(sub) == 40 and [i.id for i in sub] == [i.id for i in R.select_subset(items, 40)]
    assert {R._stratum(i) for i in sub} == {R._stratum(i) for i in items}
    assert R.select_subset(items, 10_000) == items


def test_ci_subset_recorded_and_under_budget() -> None:
    rec = R.load_ci_subset()
    assert {"size", "measured_per_item_s", "measured_fixed_s", "budget_s", "calibrated_with_system"} <= set(rec)
    assert rec["budget_s"] == 120.0
    t0 = time.perf_counter()
    rep = R.run_eval(rec["calibrated_with_system"], rec["datasets"], subset="ci")
    assert rep["items"]["total"] == rec["size"]
    assert time.perf_counter() - t0 < rec["budget_s"]


def test_runtime_records_fallback_counter(reports) -> None:
    # T-017 review F3: the report carries the dense fallback counter; None for systems without one.
    for rep in reports.values():
        assert "fallbacks" in rep["runtime"] and "retriever_queries" in rep["runtime"]
        assert rep["runtime"]["fallbacks"] is None
    assert "fallbacks / queries" in R.to_markdown(reports["oracle"])


def test_hybrid_compare_paired_and_mcnemar() -> None:
    from eval.hybrid_compare import mcnemar_exact, paired

    assert mcnemar_exact(0, 3) == 0.25 and mcnemar_exact(7, 1) == 0.0703 and mcnemar_exact(0, 0) == 1.0
    e = paired([0.0] * 10, "x")
    assert e["diff_mean"] == 0.0 and e["ci95"] == [0.0, 0.0] and not e["excludes_0"]
    e = paired([1.0] * 5 + [0.0] * 15, "y")
    assert e["excludes_0"] and e["ci95"][0] > 0
