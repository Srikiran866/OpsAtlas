# OpsAtlas

Permission-aware agentic copilot over company documents and an operations database.
Built step by step by a team of Claude Code agents with human approval gates.

## Running the agent team
1. Install Claude Code and open this folder: `claude`
2. Type `/manage`. The Manager plans the current step, dispatches the agents, and keeps going until it reaches a human gate.
3. Type `/approvals` to see what is waiting on you. Approve by editing `status:` in the file under `work/approvals/`, then run `/manage` again.

Unattended run (stops by itself at the next gate):
`claude -p "/manage" --permission-mode acceptEdits`

See `CLAUDE.md` for lanes, gates and rules, and `docs/plan.md` for the steps.

## Checking the setup
`python -m pytest tests/setup -q`
