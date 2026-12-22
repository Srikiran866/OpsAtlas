"""HNSW vs exact vs IVFFlat bench on docs.chunks under RLS (tester, T-016 review).

Evidence for config/thresholds.yaml store.hnsw_m / hnsw_ef_construction / hnsw_ef_search.
RANDOM-VECTOR EVIDENCE: embeddings are random unit vectors (dim from the table), because the
embedder is chosen in T-017. Re-run with real embeddings in T-017 (`--keep-embeddings`).

Usage: python -I eval/bench_hnsw.py [--seeds 3] [--queries 50] [--out eval/reports/step2-hnsw-bench]
       python -I eval/bench_hnsw.py --golden-model KEY --out eval/reports/step2-hnsw-real-KEY

--golden-model KEY (T-017, real vectors): read-only on the stored embeddings (which must be KEY's;
load them first with `python -m opsatlas.embed.load --model KEY`). Embeds every
golden/cross/adversarial query with KEY and runs the PRODUCTION retriever SQL (opsatlas.retrieval.dense.DENSE_SQL:
ACL pre-filter in the WHERE, RLS via opsatlas.store.session) as the item's persona, on the production
index chunks_embedding_hnsw, at ef_search 40/100/200 and as an exact scan. Reports short results
(< k rows although the persona sees >= k), recall vs exact, and latency. Implies --keep-embeddings.

Writes to the live `opsatlas` DB as the owner (postgres): fills docs.chunks.embedding with random
vectors, builds bench indexes, and in `finally` restores the original state (embedding/model NULL
unless --keep-embeddings, production index chunks_embedding_hnsw re-created from schema.sql
parameters). Persona sessions connect as the login roles with app.* set, so RLS applies.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "data"))
import datalib as d  # noqa: E402

LOGIN = {"support_agent": "opsatlas_support", "sre_engineer": "opsatlas_sre", "finance_analyst": "opsatlas_finance"}
K = 10
Q = f"SELECT chunk_id FROM docs.chunks ORDER BY embedding <=> %s::vector LIMIT {K}"


def unit(v: list[float]) -> list[float]:
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


def lit(v: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in v) + "]"


def pct(xs: list[float], p: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, round(p * (len(s) - 1))))]


def persona_conn(pid: str) -> Any:
    p = d.personas()[pid]
    c = d.connect(LOGIN[p["role"]], autocommit=False)
    c.execute(
        "SELECT set_config('app.user_id', %s, false), set_config('app.team_id', %s, false)",
        (p["employee_id"], p["team_id"]),
    )
    c.commit()
    return c


def run_queries(conn: Any, settings: list[str], queries: list[str]) -> tuple[list[list[str]], list[float], bool]:
    for s in settings:
        conn.execute(s)
    res, lat = [], []
    for q in queries:
        t = time.perf_counter()
        res.append([r[0] for r in conn.execute(Q, (q,))])
        lat.append((time.perf_counter() - t) * 1000)
    plan = "\n".join(r[0] for r in conn.execute("EXPLAIN " + Q, (queries[0],)))
    conn.rollback()
    return res, lat, "bench_idx" in plan


CONFIGS: list[tuple[str, str, list[tuple[str, list[str]]]]] = [
    (
        "hnsw m16 efc64",
        "CREATE INDEX bench_idx ON docs.chunks USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=64)",
        [(f"ef{e}", [f"SET LOCAL hnsw.ef_search = {e}"]) for e in (10, 20, 40, 64, 100, 200)],
    ),
    (
        "hnsw m8 efc32",
        "CREATE INDEX bench_idx ON docs.chunks USING hnsw (embedding vector_cosine_ops) WITH (m=8, ef_construction=32)",
        [(f"ef{e}", [f"SET LOCAL hnsw.ef_search = {e}"]) for e in (40, 100)],
    ),
    (
        "hnsw m32 efc128",
        "CREATE INDEX bench_idx ON docs.chunks USING hnsw (embedding vector_cosine_ops) WITH (m=32, ef_construction=128)",
        [(f"ef{e}", [f"SET LOCAL hnsw.ef_search = {e}"]) for e in (40, 100)],
    ),
    (
        "ivfflat lists30",
        "CREATE INDEX bench_idx ON docs.chunks USING ivfflat (embedding vector_cosine_ops) WITH (lists=30)",
        [(f"probes{p}", [f"SET LOCAL ivfflat.probes = {p}"]) for p in (1, 5, 10)],
    ),
]


def golden_bench(model: str, efs: list[int], out: Path) -> int:
    sys.path.insert(0, str(ROOT))
    from eval import corpus as C
    from opsatlas.config import load_store_config
    from opsatlas.embed.base import to_pgvector
    from opsatlas.embed.fastembed_impl import FastEmbedder
    from opsatlas.embed.registry import get_spec
    from opsatlas.retrieval.dense import DENSE_SQL, acl_params
    from opsatlas.store.session import DbTarget, load_persona_contexts, open_persona_session

    cfg = load_store_config()
    own = d.connect("postgres")
    own.execute("ANALYZE docs.chunks")  # fresh stats after a model reload, so plans are comparable
    # dead tuples left by previous model reloads (UPDATE) stay in the HNSW graph until VACUUM and
    # use up ef_search candidates, so the short count depends on this; record it with the result
    dead = own.execute("SELECT n_dead_tup, last_vacuum, last_autovacuum FROM pg_stat_user_tables "
                       "WHERE relid = 'docs.chunks'::regclass").fetchone()
    models = dict(own.execute("SELECT coalesce(embedding_model,'<null>'), count(*) FROM docs.chunks GROUP BY 1").fetchall())
    idx = own.execute("SELECT indexdef FROM pg_indexes WHERE schemaname='docs' AND indexname='chunks_embedding_hnsw'").fetchone()
    own.close()
    if set(models) != {model}:
        raise SystemExit(f"docs.chunks holds {models}, not only {model}: load it first")
    if not idx:
        raise SystemExit("production index chunks_embedding_hnsw missing")
    # all eval queries (answerable, refusal, adversarial leak): refusal/leak queries aim at hidden docs,
    # which is exactly where post-scan filtering empties the candidate list
    items, _ = C.load_items(["docs", "cross", "adversarial"])
    emb = FastEmbedder(get_spec(model))
    vecs = [to_pgvector(v) for v in emb.embed_queries([it.query for it in items])]
    personas = load_persona_contexts()
    target = DbTarget.from_env()
    conns = {p: open_persona_session(personas[p], target=target, statement_timeout_ms=cfg.statement_timeout_ms)
             for p in sorted({it.persona for it in items})}
    # "prod": exactly the retriever's settings (planner free to pick a plan; uses_index shows its pick).
    # efN: forced onto the HNSW index (seq and bitmap scans off), so short counts measure the index.
    modes: list[tuple[str, list[tuple[str, str]]]] = [("exact", [("enable_indexscan", "off")])] + [
        (f"ef{e}", [("hnsw.ef_search", str(e)), ("enable_seqscan", "off"), ("enable_bitmapscan", "off")])
        for e in efs] + [("prod", [("hnsw.ef_search", str(cfg.hnsw_ef_search))])]
    res: dict[str, dict[str, Any]] = {}
    exact_ids: list[list[str]] = []
    visible: dict[str, int] = {}
    for p, c in conns.items():
        with c.transaction():
            visible[p] = int(c.execute("SELECT count(*) FROM docs.chunks").fetchone()[0])
    for mode, settings in modes:
        lat: list[float] = []
        ids_all: list[list[str]] = []
        uses = True
        for it, v in zip(items, vecs):
            c = conns[it.persona]
            params = {"q": v, "model": model, "k": K, **acl_params(personas[it.persona])}
            with c.transaction():
                for name, val in settings:
                    c.execute("SELECT set_config(%s, %s, true)", (name, val))
                t = time.perf_counter()
                ids = [r[0] for r in c.execute(DENSE_SQL, params).fetchall()]
                lat.append((time.perf_counter() - t) * 1000)
                if mode != "exact":
                    plan = "\n".join(r[0] for r in c.execute("EXPLAIN " + DENSE_SQL, params).fetchall())
                    uses &= "chunks_embedding_hnsw" in plan
            ids_all.append(ids)
        if mode == "exact":
            exact_ids = ids_all
        short = [it.id for it, ids in zip(items, ids_all) if len(ids) < min(K, visible[it.persona])]
        rec = [len(set(a_) & set(b_)) / len(b_) for a_, b_ in zip(ids_all, exact_ids) if b_]
        res[mode] = {"short_queries": len(short), "short_items": short,
                     "short_rows_min": min((len(x) for x in ids_all), default=0),
                     "recall_vs_exact_mean": round(statistics.mean(rec), 4), "recall_vs_exact_min": round(min(rec), 3),
                     "p50_ms": round(pct(lat, .5), 2), "p95_ms": round(pct(lat, .95), 2),
                     "uses_index": uses if mode != "exact" else False}
    for c in conns.values():
        c.close()
    by_kind = {k: {m: sum(1 for it in items if it.kind == k and it.id in r["short_items"]) for m, r in res.items()}
               for k in sorted({it.kind for it in items})}
    rep = {"n_dead_tup_at_start": int(dead[0]), "last_vacuum": str(dead[1]), "last_autovacuum": str(dead[2]),
           "short_by_kind": by_kind, "model": model, "rows": sum(models.values()), "k": K, "queries": len(items), "index": idx[0],
           "sql": "opsatlas.retrieval.dense.DENSE_SQL (ACL WHERE + RLS)", "visible": visible, "modes": res}
    Path(str(out) + ".json").write_text(json.dumps(rep, indent=1) + "\n")
    print(f"{model}: n_dead_tup={dead[0]} queries={len(items)}")
    for mode, r in res.items():
        print(f"{model:20s} {mode:6s} short={r['short_queries']:3d} recall={r['recall_vs_exact_mean']} "
              f"min={r['recall_vs_exact_min']} p50={r['p50_ms']} p95={r['p95_ms']} idx={r['uses_index']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--queries", type=int, default=50)
    ap.add_argument("--out", default=str(ROOT / "eval" / "reports" / "step2-hnsw-bench"))
    ap.add_argument("--keep-embeddings", action="store_true", help="use existing (real) embeddings; do not reset")
    ap.add_argument("--golden-model", help="real-query mode (see module doc); read-only")
    ap.add_argument("--efs", default="40,100,200")
    a = ap.parse_args()
    if a.golden_model:
        return golden_bench(a.golden_model, [int(x) for x in a.efs.split(",")], Path(a.out))

    own = d.connect("postgres", autocommit=False)
    dim = own.execute("SELECT atttypmod FROM pg_attribute WHERE attrelid='docs.chunks'::regclass AND attname='embedding'").fetchone()[0]
    ids = [r[0] for r in own.execute("SELECT chunk_id FROM docs.chunks ORDER BY chunk_id")]
    prod_idx = own.execute("SELECT indexdef FROM pg_indexes WHERE schemaname='docs' AND indexname='chunks_embedding_hnsw'").fetchone()
    own.commit()
    out: dict[str, Any] = {"rows": len(ids), "dim": dim, "k": K, "seeds": a.seeds, "queries_per_seed": a.queries,
                           "vectors": "existing" if a.keep_embeddings else "random unit (gauss)", "seed_results": []}
    sessions = {pid: persona_conn(pid) for pid in d.personas()}
    try:
        own.execute("DROP INDEX IF EXISTS docs.chunks_embedding_hnsw")
        own.commit()
        out["visible"] = {pid: s.execute("SELECT count(*) FROM docs.chunks").fetchone()[0] for pid, s in sessions.items()}
        for s in sessions.values():
            s.rollback()
        for seed in range(a.seeds):
            rnd = random.Random(20261222 + seed)
            if a.keep_embeddings:
                base = [json.loads(r[0]) for r in own.execute("SELECT embedding::text FROM docs.chunks WHERE embedding IS NOT NULL")]
            else:
                vecs = {i: unit([rnd.gauss(0, 1) for _ in range(dim)]) for i in ids}
                with own.cursor() as cur:
                    cur.executemany(
                        "UPDATE docs.chunks SET embedding=%s::vector, embedding_model='bench-random' WHERE chunk_id=%s",
                        [(lit(v), i) for i, v in vecs.items()],
                    )
                base = list(vecs.values())
            own.commit()
            own.execute("ANALYZE docs.chunks")
            own.commit()
            half = a.queries // 2
            queries = [lit(unit([x + rnd.gauss(0, 0.05) for x in rnd.choice(base)])) for _ in range(half)] + [
                lit(unit([rnd.gauss(0, 1) for _ in range(dim)])) for _ in range(a.queries - half)
            ]
            sr: dict[str, Any] = {"seed": 20261222 + seed, "configs": {}}
            exact: dict[str, list[list[str]]] = {}
            lat_all: list[float] = []
            for pid, s in sessions.items():
                exact[pid], lat, _ = run_queries(s, ["SET LOCAL enable_indexscan = off"], queries)
                lat_all += lat
            sr["configs"]["exact"] = {"recall_min": 1.0, "recall_mean": 1.0, "short": 0,
                                      "p50_ms": round(pct(lat_all, .5), 2), "p95_ms": round(pct(lat_all, .95), 2)}
            for name, ddl, variants in CONFIGS:
                own.execute("DROP INDEX IF EXISTS docs.bench_idx")
                own.commit()
                t = time.perf_counter()
                own.execute(ddl)
                own.commit()
                build = (time.perf_counter() - t) * 1000
                size = own.execute("SELECT pg_relation_size('docs.bench_idx')").fetchone()[0]
                own.commit()
                for label, settings in variants:
                    recs, short, lat_all, uses = [], 0, [], True
                    per: dict[str, float] = {}
                    for pid, s in sessions.items():
                        res, lat, used = run_queries(s, ["SET LOCAL enable_seqscan = off"] + settings, queries)
                        uses &= used
                        r = [len(set(x) & set(y)) / len(y) for x, y in zip(res, exact[pid])]
                        recs += r
                        per[pid] = round(statistics.mean(r), 3)
                        short += sum(1 for x in res if len(x) < K)
                        lat_all += lat
                    sr["configs"][f"{name} {label}"] = {
                        "build_ms": round(build, 1), "size_kb": size // 1024, "uses_index": uses,
                        "recall_min": round(min(recs), 3), "recall_mean": round(statistics.mean(recs), 4),
                        "persona_recall_min": min(per.values()), "worst_persona": min(per, key=lambda k: per[k]),
                        "short": short, "p50_ms": round(pct(lat_all, .5), 2), "p95_ms": round(pct(lat_all, .95), 2),
                    }
                own.execute("DROP INDEX IF EXISTS docs.bench_idx")
                own.commit()
            out["seed_results"].append(sr)
    finally:
        for s in sessions.values():
            s.close()
        own.rollback()
        own.execute("DROP INDEX IF EXISTS docs.bench_idx")
        if not a.keep_embeddings:
            own.execute("UPDATE docs.chunks SET embedding=NULL, embedding_model=NULL")
        if prod_idx:
            own.execute(prod_idx[0].replace("CREATE INDEX", "CREATE INDEX IF NOT EXISTS", 1))
        own.commit()
        out["restored_index"] = bool(prod_idx)
        own.close()
    Path(a.out + ".json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out["visible"]))
    for sr in out["seed_results"]:
        print("seed", sr["seed"])
        for k, v in sr["configs"].items():
            print(f"  {k:28s} {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
