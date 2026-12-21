# OpsAtlas — instructions for every Claude Code session in this repo

OpsAtlas is a permission-aware agentic copilot over company documents and an
operations database. See `docs/plan.md` for the step plan.

## Standing rules (from the project owner)
1. Enterprise production standard: typed code, tests, docs, no shortcuts.
2. Every decision is data driven. If you cannot point to a number, it is a proposal, not a decision.
3. Every threshold has unit tests AND a written story: where the value came from (baseline run, distribution, cost trade-off). Thresholds live in `config/thresholds.yaml` with a `rationale:` and `evidence:` link per value.
4. Work step by step, never in phases. A step ends at its gate; the next step starts only after the human approves that gate.
5. Evals at every step. Numbers over hunches.
6. Test data comes before development code.

## The team
The main session runs as the **Manager** (start it with `/manage`). The Manager
dispatches the five subagents in `.claude/agents/` and never writes product code.

| Agent | Owns (may write) | Reviewed by |
|---|---|---|
| manager | `work/`, `docs/plan.md` | human (approval gates) |
| sql-data-gen | `data/sql/` | common-data-gen, then tester |
| doc-data-gen | `data/docs/` | common-data-gen, then tester |
| common-data-gen | `data/common/`, `work/reviews/data-*` | tester, then manager |
| developer | `src/`, `config/`, `tests/unit/`, `docs/adr/`, `pyproject.toml` | tester |
| tester | `tests/` (except `tests/unit/`), `eval/`, `work/reviews/test-*` | manager |

An agent writes only inside the paths it owns. If it needs a change elsewhere,
it says so in its handoff and the Manager creates a task for the owner. The
Manager checks `git diff --stat` after every task against this table and
rejects any out-of-lane change.

## Task protocol
- Tasks live in `work/tasks/T-###-slug.md` (template: `work/tasks/_TEMPLATE.md`).
- Status flow: `todo -> in_progress -> review -> done`, or `blocked`.
- Every task has acceptance criteria that are checkable (a test, a count, a metric).
- A task finishes with a **handoff** section filled in: what changed, how it was verified (commands + numbers), open questions.
- At most 2 review rounds per task. A third disagreement becomes an approval request.
- `work/board.md` is the single view of all tasks; only the Manager edits it.

## Human approval gates (agents STOP and ask)
The Manager writes `work/approvals/APR-###-slug.md` (template in that folder) and
stops dispatching any work that depends on it. Gates:
- **G1 Requirements**: the spec for each step, before work on it starts.
- **G2 Thresholds**: any metric target or threshold value, with its data story.
- **G3 Step exit**: the step's report (dataset card, eval report) before the next step.
- **G4 Spend or dependencies**: a new paid service, cloud account, or heavy dependency.
- **G5 Frozen data**: any change to a golden or adversarial set after it is frozen.
- **G6 Irreversible or external**: push, deploy, deleting data, anything outside this repo.
- **G7 Deadlock**: a review disagreement not settled in 2 rounds.

Everything else, the agents decide themselves and record why in the task file.

## Hardware constraints (decide with these in mind)
Dev laptop: i5-10300H, 8 GB RAM, GTX 1650 Ti 4 GB VRAM, Windows (WSL2 + Docker).
Product models must run locally (Ollama, ~3-4B params at 4-bit on GPU; embeddings
and rerankers on CPU). Heavy batch jobs (LLM judge, model bake-offs) may use free
Kaggle/Colab GPUs. Never assume more than ~5 GB RAM free for the app stack.
