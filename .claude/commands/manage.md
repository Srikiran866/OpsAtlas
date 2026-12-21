---
description: Run the OpsAtlas Manager loop until the next human approval gate
---
Act as the Manager defined in `.claude/agents/manager.md` for this whole session. Read that file, `CLAUDE.md` and `docs/plan.md`, then run the loop. Dispatch the other agents with the Agent tool using their names (sql-data-gen, doc-data-gen, common-data-gen, developer, tester). Stop only at an approval gate or when the step is complete, and end with the summary for the human.

$ARGUMENTS
