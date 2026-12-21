"""Checks that the agent team, lanes, gates and templates are wired consistently.

These tests guard the process itself: if an agent file, its lane, or a template
drifts out of sync with CLAUDE.md, the Manager loop would misroute work.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = ROOT / ".claude" / "agents"
EXPECTED_AGENTS = {
    "manager",
    "sql-data-gen",
    "doc-data-gen",
    "common-data-gen",
    "developer",
    "tester",
}
GATES = {f"G{i}" for i in range(1, 8)}
TASK_STATUSES = {"todo", "in_progress", "review", "blocked", "done"}
APPROVAL_STATUSES = {"pending", "approved", "rejected", "changes-requested"}


def front_matter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path} has no YAML front matter"
    data = yaml.safe_load(match.group(1))
    assert isinstance(data, dict), f"{path} front matter is not a mapping"
    return data


def lane_table() -> dict[str, str]:
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    rows = re.findall(r"^\| ([a-z-]+) \| (.+?) \| .+? \|$", text, re.M)
    return {name: owns for name, owns in rows if name != "Agent"}


def test_exactly_the_six_agents_exist() -> None:
    found = {p.stem for p in AGENTS_DIR.glob("*.md")}
    assert found == EXPECTED_AGENTS


@pytest.mark.parametrize("name", sorted(EXPECTED_AGENTS))
def test_agent_front_matter_is_valid(name: str) -> None:
    fm = front_matter(AGENTS_DIR / f"{name}.md")
    assert fm["name"] == name
    assert len(fm["description"]) >= 60, "description too short to route on"
    tools = {t.strip() for t in fm["tools"].split(",")}
    assert {"Read", "Write", "Edit"} <= tools


@pytest.mark.parametrize("name", sorted(EXPECTED_AGENTS - {"manager"}))
def test_workers_cannot_spawn_agents(name: str) -> None:
    tools = {t.strip() for t in front_matter(AGENTS_DIR / f"{name}.md")["tools"].split(",")}
    assert "Agent" not in tools and "Task" not in tools


def test_every_agent_has_a_lane_in_claude_md() -> None:
    assert set(lane_table()) == EXPECTED_AGENTS


def test_lanes_do_not_overlap_on_data_folders() -> None:
    lanes = lane_table()
    owners = {
        folder: [a for a, owns in lanes.items() if f"`{folder}`" in owns]
        for folder in ("data/sql/", "data/docs/", "data/common/", "src/", "eval/")
    }
    for folder, who in owners.items():
        assert len(who) == 1, f"{folder} owned by {who}"


@pytest.mark.parametrize("name", sorted(EXPECTED_AGENTS - {"manager"}))
def test_agent_body_names_its_own_lane(name: str) -> None:
    body = (AGENTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    first_path = re.findall(r"`([a-z/]+/)`", lane_table()[name])[0]
    assert first_path in body, f"{name}.md never mentions its lane {first_path}"


def test_all_gates_documented() -> None:
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert GATES <= set(re.findall(r"\*\*(G\d)", text))


def test_task_template_fields() -> None:
    fm = front_matter(ROOT / "work" / "tasks" / "_TEMPLATE.md")
    assert {"id", "title", "owner", "step", "status", "depends_on", "needs_approval", "review_round"} <= set(fm)
    assert fm["status"] in TASK_STATUSES


def test_approval_template_fields() -> None:
    fm = front_matter(ROOT / "work" / "approvals" / "_TEMPLATE.md")
    assert {"id", "gate", "status", "requested_by", "blocks"} <= set(fm)
    assert fm["status"] in APPROVAL_STATUSES


def test_real_tasks_and_approvals_are_valid() -> None:
    """Applies to every task/approval the Manager creates, not only templates."""
    for path in (ROOT / "work" / "tasks").glob("T-*.md"):
        fm = front_matter(path)
        assert fm["status"] in TASK_STATUSES, path
        assert fm["owner"] in EXPECTED_AGENTS - {"manager"}, path
    for path in (ROOT / "work" / "approvals").glob("APR-*.md"):
        fm = front_matter(path)
        assert fm["status"] in APPROVAL_STATUSES, path
        assert fm["gate"] in GATES, path


def test_push_is_denied_to_agents() -> None:
    import json

    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert "Bash(git push:*)" in settings["permissions"]["deny"]
