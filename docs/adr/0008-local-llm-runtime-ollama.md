# ADR 0008: Local LLM runtime: Ollama over HTTP, pinned by tag and digest

- Status: proposed (T-034). Model choice is decided by the T-037 bake-off with the APR-009 rule;
  `llm.num_ctx`, `llm.num_predict`, `llm.timeout_s`, `llm.retries` are provisional until G2 (T-038).
- Date: 2026-12-22

## Context
Step 3 needs a local model (APR-009, CLAUDE.md hardware: 4 GB VRAM, <= 5 GB RAM for the app stack)
that turns a question into SQL. Evals must be reproducible: the same prompt must give the same SQL,
and a model must not change under us between runs.

## Options
1. **Runtime**: (a) Ollama HTTP API; (b) llama-cpp-python in-process; (c) transformers + bitsandbytes.
   (c) needs PyTorch (GBs, CUDA wheels) and does not fit the laptop's 4 GB at useful speed. (b) puts the
   model in the app's own process (a crash or OOM takes the app down, a heavy native wheel to pin).
   (a) is the runtime the spec approved (G4 in APR-009), runs the same GGUF Q4_K_M files on CPU (this VM)
   and GPU (laptop), isolates memory in its own process, and needs no Python dependency.
2. **HTTP client**: httpx vs the standard library. Non-streaming JSON POSTs need nothing more than
   `urllib.request`; **no new dependency** was added (pyproject unchanged).
3. **Model identity**: tag only vs tag + digest. Ollama tags are mutable (a re-push changes the
   weights behind `qwen2.5-coder:3b`). **Tag + digest** in `config/llm.yaml`; the provider reads
   `/api/tags` and raises `ModelPinError` if the tag is missing or its digest differs, before the
   first generation. A refusal is loud; a silent model swap would invalidate every eval.
4. **Thinking mode** (qwen3.5): on vs off. Off (`think: false` sent per request, recorded in the pin):
   the generator needs only the SQL, thinking adds hundreds of tokens per call (minutes on CPU), and
   the bake-off compares all three models in the same output regime. Models without a thinking mode
   get no `think` field.

## Choice
`opsatlas.llm.client`: `LlmProvider` protocol (`chat(messages) -> Completion`), `OllamaProvider`
(stdlib HTTP, temperature 0 + fixed seed (APR-009), `num_ctx` and `num_predict` from
`config/thresholds.yaml`, per-request timeout, retries with 1 s / 2 s backoff on connection errors,
timeouts and HTTP 5xx only; HTTP 4xx and malformed replies are never retried), `FakeProvider` for tests.
`Completion` carries text, prompt/eval token counts, total/load/prompt-eval/eval durations and wall
time; tokens/s = eval_count / eval_duration.

## Pinned candidates (Ollama 0.40.25, `GET /api/tags`, 2026-12-22)

| tag | digest | size | params | quant | thinking |
|---|---|---|---|---|---|
| qwen3.5:4b | d8b0f5e9760c...8c04 | 3,324,173,934 B | 4.2B | Q4_K_M | yes, disabled |
| qwen2.5-coder:3b | f72c60cabf62...6225 | 1,929,912,626 B | 3.1B | Q4_K_M | no |
| phi4-mini:3.8b | 78fad5d182a7...3753 | 2,491,876,774 B | 3.8B | Q4_K_M | no |

Full digests in `config/llm.yaml`. qwen3.5:4b's 3.3 GB includes a vision projector; with KV cache
it is the tightest fit for 4 GB VRAM and must be checked on the laptop (APR-009 runtime plan step 2).

## Consequences
- Running against a different Ollama install needs the same digests (`ollama pull <tag>` and compare),
  otherwise the tool refuses to start. Updating a pin is a config change with a new bake-off.
- The VM measures accuracy, CPU latency, tokens/s and process RSS; VRAM and GPU latency come from the
  laptop script.

## Evidence
Developer smoke numbers (13 golden items x 3 models, CPU) are in the T-034 task handoff; the scored
bake-off is T-037 (tester).
