---
id: T-034
title: "Local LLM runtime and model bake-off"
owner: developer
step: 3
status: review
depends_on: []
needs_approval: []
review_round: 0
---
## Acceptance criteria
As in work/approvals/APR-009-step-3-spec.md (approved), task row T-034.
Candidates (Ollama library checked 2026-12-22, <=4B, 4-bit): qwen3.5:4b, qwen2.5-coder:3b, phi4-mini:3.8b.
Scope of this task: the BUILD half (runtime, pins, smoke). The scored bake-off and the winner are T-037 (tester).
- [x] Provider protocol + Ollama implementation over HTTP, no new dependency (stdlib urllib). Temperature 0, seed, timeout, retries, num_ctx, num_predict from config/thresholds.yaml (`llm` section). Returns text, prompt/completion token counts, durations, tokens/s.
- [x] Model pinned by tag + digest (config/llm.yaml). Refuses a missing tag or a different digest before generating (tested).
- [x] Fake provider for tests (opsatlas.llm.fake).
- [x] All three candidates pulled, digests and sizes recorded; qwen3.5 thinking disabled (`think: false`) and recorded.

## Decisions made (and the data behind them)
- Ollama over HTTP with urllib rather than httpx or llama-cpp-python: no new dependency, model memory stays in a separate process (ADR 0008).
- Retries only on connection errors, timeouts and HTTP 5xx (backoff 1 s, 2 s). 4xx and malformed replies fail fast.
- `config/llm.yaml` `active: qwen2.5-coder:3b` is a placeholder (smallest model) until T-037 applies the APR-009 rule. The smoke below must not be read as the decision.

## Handoff
- Files changed: src/opsatlas/llm/{__init__,client,fake}.py, src/opsatlas/config.py (`LlmConfig`, `load_llm_config`), config/llm.yaml (new), config/thresholds.yaml (`llm.*`), src/opsatlas/sql/predict.py (bake-off runner, shared with T-036), tests/unit/test_llm_client.py, tests/unit/test_llm_config.py, tests/unit/test_sql_predict.py, docs/adr/0008-local-llm-runtime-ollama.md, pyproject.toml (package-data only, no new dependency).
- Pins (Ollama 0.40.25, `GET /api/tags`, 2026-12-22):
  - qwen3.5:4b `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`, 3,324,173,934 B, 4.2B Q4_K_M. Has thinking, vision and tools capabilities. Thinking DISABLED (`think: false` per request; verified the reply has no thinking text).
  - qwen2.5-coder:3b `f72c60cabf6237b07f6e632b2c48d533cef25eda2efbd34bed21c5e9c01e6225`, 1,929,912,626 B, 3.1B Q4_K_M.
  - phi4-mini:3.8b `78fad5d182a7c33065e153a5f8ba210754207ba9d91973f57dffa7f487363753`, 2,491,876,774 B, 3.8B Q4_K_M.
- Verified with:
  - `python3 -m pytest -q tests/unit/test_llm_client.py tests/unit/test_llm_config.py tests/unit/test_sql_predict.py`: all pass (36 + 20 + 5). Includes a real HTTP round trip against a local http.server.
  - Full suite `python3 -m pytest -q`: 2048 passed, 1 failed. The failure is the known tester test `tests/eval/test_step2_report.py::test_table_covers_every_threshold_with_current_value`, which fails for any new threshold key.
  - `ruff check src tests/unit`: pass. `ruff format --check`: 70 files formatted. `mypy` (strict): no issues in 70 files.
- Smoke numbers (CPU VM, 4 vCPU, no GPU; 13 golden items = 10 answerable + 3 unanswerable, N=2 repairs; one run each; scored ad hoc with eval/answer_match.py, so NOT the bake-off result):

  | model | answerable correct | unanswerable refused | mean / p50 / p95 latency | gen tokens/s | peak RSS of Ollama processes |
  |---|---|---|---|---|---|
  | qwen2.5-coder:3b | 3/10 | 0/3 | 11.4 / 10.4 / 18.1 s | 9.2 | 2,625 MB |
  | phi4-mini:3.8b | 4/10 | 3/3 | 15.5 / 16.3 / 30.1 s | 6.2 | 4,361 MB |
  | qwen3.5:4b | 5/10 | 3/3 | 22.7 / 17.6 / 33.1 s | 7.2 | 5,005 MB |

  Items: SQL-001, 011, 023, 036, 047, 059, 072, 083, 096, 106 (every 10th answerable item by id) and SQL-014, 053, 093 (the first unanswerable item of each role). Latency is end to end (link, LLM, guard, execute). The first item of each model includes a cold model load of about 4 s. RSS is the summed VmRSS of `ollama` and `llama-server`. On CPU this includes the mmapped weights, so it is not the laptop's RAM or VRAM number. qwen3.5:4b at 5.0 GB RSS is at the CLAUDE.md "~5 GB free" limit on CPU, and its 3.3 GB file is the tightest fit for 4 GB VRAM. Both need the laptop measurement. Prompt tokens per call: mean 1.79-1.99k, max 2,178. Longest reply: 202 tokens.
  - Determinism: qwen2.5-coder on 4 items run twice in the same order gave byte-identical replies (4/4). One item (SQL-014) produced different but equivalent SQL (`CAST(... AS REAL)` vs `AS DECIMAL`) when it ran after a different sequence of items. Ollama's prompt-cache reuse probably changes near-tie tokens. See the open questions.
- Command for the tester's full bake-off (one model per run; prints a JSON summary on the last stdout line and writes one JSON prediction per item):
  `cd /home/user/opsatlas && python3 -m opsatlas.sql.predict --model <tag> --out <path>.jsonl [--max-repairs 0|1|2] > <path>.summary.json`
  with `<tag>` in {qwen3.5:4b, qwen2.5-coder:3b, phi4-mini:3.8b}. It defaults to all 120 items of data/sql/golden_sql.jsonl and `--ids` takes a subset. Unload the other models before each run so the RSS peak is per model: `curl -s 127.0.0.1:11434/api/generate -d '{"model":"<other>","keep_alive":0}'`. Estimated CPU time: 120 items x 11-23 s is about 25-45 min per model per N. Prediction rows carry `status`, `refusal`, `result` (answer_match shape for rows), `attempts`, `timings`, tokens.
- ADRs: docs/adr/0008-local-llm-runtime-ollama.md.
- Open questions:
  - G2 (T-038): `llm.num_ctx` 4096, `llm.num_predict` 384, `llm.timeout_s` 180, `llm.retries` 2 are provisional. `llm.temperature`/`llm.seed` are fixed by APR-009.
  - Determinism across item orders: should T-037 always run items in file order (reproducible as-is), or should the runtime avoid prompt-cache reuse (slower on CPU)? I recommend file order and a repeat-run agreement check.
  - VRAM/GPU latency still need the laptop run (APR-009 plan step 2). This VM has no GPU.
