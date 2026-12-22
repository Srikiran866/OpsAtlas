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

## Addendum 2026-12-22: thinking check, text-only qwen3.5 and the laptop check (review test-step3-r1 F4)

**Thinking is off.** The request body carries `"think": false` for qwen3.5 (`OllamaProvider.request_body`,
unit test on the repo pin). Checked on the live server: replies to the F4 items come back with an empty
`message.thinking` field and no `<think>` tag in `content` (20/20 laptop-check questions:
`replies_with_thinking` 0). The reasoning seen in the bake-off was prose in the answer after a
`CANNOT_ANSWER` line, not the thinking channel; it is handled in the prompt and extraction (ADR 0009
addendum).

**Vision projector.** `qwen3.5:4b` ships a 675,569,120-byte projector layer (`mmproj.gguf`) and the runner
starts with `--mmproj`, although the SQL tool never sends images.
Options: (a) accept it; (b) another upstream tag (none in the library without the projector for this
model, and a different quantisation would be a different model needing a new bake-off); (c) build a
local tag from the SAME model blob with the upstream renderer, parser and parameters, without the
projector layer.
Choice: (c), pinned as `qwen3.5:4b-text` in config/llm.yaml with a `derive` recipe
(`opsatlas.llm.client.derive_request`, `OllamaProvider.create_derived`): `POST /api/create` with
`files: {"model.gguf": "sha256:a9d0a3e1..."}` and the upstream template/renderer/parser/params. Nothing
is downloaded; the base tag must be installed at its pin first. The manifest digest
(`78b7c6a16b8a...`) was reproducible on Ollama 0.40.25 (created twice under different names: same digest).
Measured on the bake-off VM (CPU, 4 vCPU), same snapshot of 20 golden prompts, temperature 0, seed 42:

| tag | runner RSS after a short load | peak Ollama RSS over 20 questions | `ollama ps` SIZE | replies |
|---|---|---|---|---|
| qwen3.5:4b | 4,184 MB | 5,050 MB | 3.7 GB | - |
| qwen3.5:4b-text | 3,511 MB (-673) | 4,393 MB (-657) | 3.5 GB | 20/20 byte-identical |

Generation 6.40 vs 6.75 tokens/s, p50 17.0 vs 15.0 s (VM noise level). Same weights and same chat
renderer, identical replies: no new bake-off is needed for the switch, but making it the `active` model is
the Manager's call at G3 (the active pin is still the provisional qwen2.5-coder:3b).
Consequence: a different Ollama version may write a different manifest (and digest) for the same layers;
the laptop check reports `digest_match` for the derived tag, and the pin would then be updated from
that report (the weights are verified through the base tag's digest).

**Laptop check.** `src/opsatlas/tools/laptop_check.py` (stdlib only) measures on the laptop what the VM
cannot: peak VRAM (`nvidia-smi`), Ollama RAM (WSL `/proc` or Windows `tasklist.exe`), cold load,
tokens/s, p50/p95 latency and the GPU fit (`/api/ps` `size_vram == size`, `ollama ps` PROCESSOR column)
for `qwen3.5:4b-text` and `qwen3.5:4b`, over 20 fixed golden prompts frozen in
`laptop_snapshot.json` (`python3 -m opsatlas.tools.laptop_snapshot`; a unit test rebuilds every
message from the snapshot and fails when the prompt changes without a rebuild).
