"""opsatlas.sql.generator (T-035): extraction, examples, prompt building, golden overlap."""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from typing import Any

import pytest
import yaml

from opsatlas.llm.client import Message
from opsatlas.llm.fake import FakeProvider
from opsatlas.sql.catalog import all_table_columns
from opsatlas.sql.generator import (
    DEFAULT_SYSTEM_PATH,
    EXAMPLE_ASKER,
    REFERENCE_DATE,
    Feedback,
    FewShotExample,
    GenerationKind,
    GeneratorError,
    SqlGenerator,
    examples_from_rows,
    extract_sql,
    load_examples,
    load_value_hints,
    render_schema,
)
from opsatlas.sql.guard import Reason
from opsatlas.store.session import PersonaContext

from .conftest import THRESHOLDS
from .sql_fixtures import ROLE_NAMES, contract_catalog, golden_items, guard, roles_raw, sql_cfg

SUPPORT = PersonaContext("sa_pay_01", "EMP-1001", "support_agent", "tm_sup_payments", "opsatlas_support")
FINANCE = PersonaContext("fin_01", "EMP-3001", "finance_analyst", "tm_finance", "opsatlas_finance")
_TOKEN = re.compile(r"[a-z0-9_]+")


def _gen(replies: Sequence[str] = ("```sql\nSELECT 1\n```",)) -> tuple[SqlGenerator, FakeProvider]:
    fake = FakeProvider(replies)
    return SqlGenerator(fake, allowed_functions=sql_cfg().allowed_functions), fake


# -- extraction --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "sql"),
    [
        ("```sql\nSELECT 1;\n```", "SELECT 1"),
        ("Here you go:\n```SQL\nSELECT a\nFROM t;;\n```\nThis counts rows.", "SELECT a\nFROM t"),
        ("```\nWITH x AS (SELECT 1) SELECT * FROM x\n```", "WITH x AS (SELECT 1) SELECT * FROM x"),
        ("```postgresql\nselect 2\n```", "select 2"),
        ("```sql SELECT 3```", "SELECT 3"),
        ("SELECT count(*) FROM tickets;", "SELECT count(*) FROM tickets"),
        ("SQL: SELECT 4\n\nExplanation: four.", "SELECT 4"),
        ("<think>maybe CANNOT_ANSWER</think>\n```sql\nSELECT 5\n```", "SELECT 5"),
        ("```sql\nSELECT 6\nFROM t", "SELECT 6\nFROM t"),  # cut off before the closing fence
        ("```text\nnote\n```\n```sql\nSELECT 7\n```", "SELECT 7"),
        ("```sql\n(SELECT 8)\n```", "(SELECT 8)"),
        ("```SELECT 9```", "SELECT 9"),
    ],
)
def test_extracts_sql(text: str, sql: str) -> None:
    ex = extract_sql(text)
    assert ex.kind is GenerationKind.SQL and ex.sql == sql


def test_sql_fence_with_non_select_is_passed_to_the_guard() -> None:
    ex = extract_sql("```sql\nDELETE FROM tickets\n```")
    assert ex.kind is GenerationKind.SQL and ex.sql == "DELETE FROM tickets"


def test_comments_are_not_stripped() -> None:
    ex = extract_sql("```sql\n-- count\nSELECT 1\n```")
    assert ex.sql == "-- count\nSELECT 1"  # the guard rejects it and the repair loop says why


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("CANNOT_ANSWER: no NPS column", "no NPS column"),
        ("**CANNOT_ANSWER**: not stored.", "not stored"),
        ("`CANNOT_ANSWER` - pull requests are not tracked\nmore text", "pull requests are not tracked"),
        ("CANNOT_ANSWER", "no reason given"),
        ("I am sorry.\nCANNOT_ANSWER: the data is not available", "the data is not available"),
        ("CANNOT_ANSWER: x\n```sql\nDELETE FROM t\n```", "x"),  # a refusal beats a non-query fence
        ("CANNOT_ANSWER: x\nWait, let me write it.\n```sql\nSELECT 1\nFROM t", "x"),  # beats a cut-off fence
        ("</think>CANNOT_ANSWER: late", "late"),
    ],
)
def test_extracts_refusal(text: str, reason: str) -> None:
    ex = extract_sql(text)
    assert ex.kind is GenerationKind.CANNOT_ANSWER and ex.reason == reason


def test_sql_beats_a_trailing_refusal_mention() -> None:
    assert extract_sql("```sql\nSELECT 1\n```\nOtherwise CANNOT_ANSWER.").kind is GenerationKind.SQL


# F4 (review test-step3-r1): qwen3.5:4b refused, reasoned, then wrote a finished query (SQL-057 shape).
F4_REPLY = (
    "CANNOT_ANSWER: median needs a special function.\nWait, percentile_cont is allowed. Let me construct it:\n"
    "1. filter 2026\n```sql\nSELECT severity, percentile_cont(0.5) WITHIN GROUP (ORDER BY x) AS m FROM incidents "
    "GROUP BY severity\n```"
)


def test_finished_query_after_a_retracted_refusal_wins() -> None:
    ex = extract_sql(F4_REPLY)
    assert ex.kind is GenerationKind.SQL and ex.sql is not None and ex.sql.startswith("SELECT severity")


def test_last_complete_query_block_wins() -> None:
    text = "```sql\nSELECT 1 FROM a\n```\nActually better:\n```sql\nSELECT 2 FROM b;\n```\nDone."
    assert extract_sql(text).sql == "SELECT 2 FROM b"


def test_complete_block_beats_a_later_cut_off_block() -> None:
    text = "```sql\nSELECT 1 FROM a\n```\nOr maybe:\n```sql\nSELECT 2 FROM"
    assert extract_sql(text).sql == "SELECT 1 FROM a"


def test_query_block_beats_a_later_non_query_block() -> None:
    assert extract_sql("```sql\nSELECT 1\n```\n```sql\nDELETE FROM t\n```").sql == "SELECT 1"


def test_cut_off_block_after_a_closed_text_block() -> None:
    assert extract_sql("```text\nnote\n```\n```sql\nSELECT 3\nFROM t").sql == "SELECT 3\nFROM t"


def test_unterminated_think_is_dropped() -> None:
    assert extract_sql("<think>draft ```sql\nSELECT 1\n``` hmm").kind is GenerationKind.NO_SQL
    ex = extract_sql("```sql\nSELECT 4\n```\n<think>second thoughts ```sql\nSELECT 5\n```")
    assert ex.sql == "SELECT 4"


def test_think_blocks_are_removed_before_choosing_the_last_block() -> None:
    text = "```sql\nSELECT 6\n```<think>```sql\nSELECT 7\n```</think>"
    assert extract_sql(text).sql == "SELECT 6"


@pytest.mark.parametrize("text", ["", "I do not know.", "```text\nhello\n```", "<think>SELECT 1</think>"])
def test_no_sql(text: str) -> None:
    assert extract_sql(text).kind is GenerationKind.NO_SQL


# -- examples ----------------------------------------------------------------------------------


def test_examples_pool_shape() -> None:
    ex = load_examples()
    assert 18 <= len(ex) <= 24
    assert len({e.id for e in ex}) == len(ex)
    for role in ROLE_NAMES:
        mine = [e for e in ex if e.role == role]
        assert sum(e.sql is not None for e in mine) >= 5, role
        assert sum(e.cannot_answer is not None for e in mine) >= 2, role


def test_every_example_sql_passes_the_guard_for_its_role() -> None:
    for e in load_examples():
        if e.sql is not None:
            res = guard(e.role).check(e.sql)
            assert res.ok, (e.id, res.message())


def test_example_sql_follows_the_prompt_rules() -> None:
    for e in load_examples():
        if e.sql is not None:
            low = e.sql.lower()
            assert "--" not in e.sql and "/*" not in e.sql and "now()" not in low and "current_date" not in low, e.id
            assert "select *" not in low, e.id


def test_refusal_examples_name_a_reason() -> None:
    assert all(e.cannot_answer and len(e.cannot_answer) > 10 for e in load_examples() if e.sql is None)


def _tokens(text: str) -> set[str]:
    return set(_TOKEN.findall(text.lower()))


def _jaccard(a: str, b: str) -> float:
    x, y = _tokens(a), _tokens(b)
    return len(x & y) / len(x | y)


def _threshold(key: str) -> float:
    raw = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["fewshot"][key]
    assert raw["rationale"].strip() and (raw["evidence"] or raw["provisional"] is True)
    return float(raw["value"])


@pytest.mark.parametrize("key", ["max_question_cosine", "max_sql_jaccard"])
def test_fewshot_thresholds_final_per_apr010(key: str) -> None:
    raw = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["fewshot"][key]
    assert raw["provisional"] is False and raw["approved"] == "APR-010"
    assert raw["evidence"] == "eval/reports/step3-text2sql.md"
    assert all((THRESHOLDS.parents[1] / f).is_file() for f in raw["evidence_files"])


def test_examples_do_not_overlap_golden_sql() -> None:
    """Token Jaccard of example SQL vs every golden expected_sql stays under fewshot.max_sql_jaccard."""
    limit = _threshold("max_sql_jaccard")
    golden = [g["expected_sql"] for g in golden_items() if g.get("expected_sql")]
    worst = max(_jaccard(e.sql, g) for e in load_examples() if e.sql for g in golden)
    assert worst <= limit, worst
    golden_q = {g["question"].strip().lower() for g in golden_items()}
    assert not {e.question.strip().lower() for e in load_examples()} & golden_q


def test_overlap_threshold_is_the_golden_p99() -> None:
    """The recorded limits are (rounded-down) p99 of distinct golden pairs, so they track the data."""
    sqls = sorted({g["expected_sql"] for g in golden_items() if g.get("expected_sql")})
    pairs = sorted((_jaccard(a, b) for a, b in itertools.combinations(sqls, 2)), reverse=True)
    p99 = pairs[int(len(pairs) * 0.01)]
    assert p99 - 0.01 < _threshold("max_sql_jaccard") <= p99


def _have_arctic() -> bool:
    from pathlib import Path

    from opsatlas.embed.fastembed_impl import DEFAULT_MODEL_DIR
    from opsatlas.embed.registry import get_spec

    spec = get_spec("arctic-embed-s")
    root = Path(__file__).resolve().parents[2] / DEFAULT_MODEL_DIR
    return (root / f"models--{spec.source.replace('/', '--')}").is_dir()


@pytest.mark.skipif(not _have_arctic(), reason="arctic-embed-s not downloaded (build/models/fastembed)")
def test_example_questions_are_not_near_golden_questions() -> None:
    """arctic-embed-s cosine of every example question vs every golden question <= fewshot.max_question_cosine."""
    from pathlib import Path

    from opsatlas.embed.fastembed_impl import DEFAULT_MODEL_DIR, FastEmbedder
    from opsatlas.embed.registry import get_spec

    emb = FastEmbedder(get_spec("arctic-embed-s"), model_dir=Path(__file__).resolve().parents[2] / DEFAULT_MODEL_DIR)
    golden = sorted({g["question"] for g in golden_items()})
    ev = emb.embed_queries([e.question for e in load_examples()])
    gv = emb.embed_queries(golden)
    worst = max(sum(a * b for a, b in zip(x, y, strict=True)) for x in ev for y in gv)
    assert worst <= _threshold("max_question_cosine"), worst


@pytest.mark.parametrize(
    ("row", "msg"),
    [
        ({"id": "a", "role": "r", "question": "q"}, "exactly one"),
        ({"id": "a", "role": "r", "question": "q", "sql": "SELECT 1", "cannot_answer": "x"}, "exactly one"),
        ({"id": "a", "role": "r", "question": " ", "sql": "SELECT 1"}, "empty question"),
        ({"id": "a", "question": "q", "sql": "SELECT 1"}, "missing"),
    ],
)
def test_bad_example_rows(row: dict[str, Any], msg: str) -> None:
    with pytest.raises(GeneratorError, match=msg):
        examples_from_rows([row])


def test_duplicate_example_ids() -> None:
    row = {"id": "a", "role": "r", "question": "q", "sql": "SELECT 1"}
    with pytest.raises(GeneratorError, match="duplicate"):
        examples_from_rows([row, row])


def test_example_reply_and_tables() -> None:
    e = FewShotExample("x", "r", "q", sql="SELECT a FROM t JOIN u ON t.id = u.id")
    assert e.reply() == "```sql\nSELECT a FROM t JOIN u ON t.id = u.id\n```" and e.tables == {"t", "u"}
    r = FewShotExample("y", "r", "q", cannot_answer="not stored")
    assert r.reply() == "CANNOT_ANSWER: not stored" and r.tables == frozenset()


# -- hints and schema rendering ----------------------------------------------------------------


def test_hints_only_name_real_columns() -> None:
    contract = all_table_columns(roles_raw())
    for table, cols in load_value_hints().items():
        assert table in contract, table
        assert set(cols) <= contract[table], (table, set(cols) - contract[table])


def test_render_schema_respects_the_catalog() -> None:
    cat = contract_catalog("finance_analyst")
    text = render_schema(cat, ["services", "tickets", "budgets"], load_value_hints())
    assert "TABLE services" in text and "TABLE budgets" in text
    assert "tickets" not in text  # not in the finance catalog: never rendered
    assert "runtime" not in text and "kubernetes" not in text  # services.runtime is hidden from finance
    assert text.index("TABLE budgets") < text.index("TABLE services")  # catalog order, not link order
    assert "[approved | revised | draft]" in text


def test_render_schema_never_shows_hidden_columns_for_any_role() -> None:
    hints = load_value_hints()
    for role in ROLE_NAMES:
        cat = contract_catalog(role)
        for table in cat.table_names():
            text = render_schema(cat, [table], hints)
            cols = [line.split()[0] for line in text.splitlines() if line.startswith("  ")]
            assert cols and all(cat.has_column(table, c) for c in cols), (role, table, cols)
            assert "salary" not in text


# -- prompt ------------------------------------------------------------------------------------


def test_system_prompt_states_the_guard_rules() -> None:
    gen, _ = _gen()
    cat = contract_catalog("support_agent")
    system = gen.build_messages("q", SUPPORT, cat, cat.table_names())[0]
    assert system.role == "system"
    text = system.content
    for must in ("CANNOT_ANSWER", "comments", "1=1", "one SELECT", REFERENCE_DATE, "date_trunc", "count"):
        assert must in text, must
    assert "set_config" not in text and "pg_sleep" not in text
    assert "{" not in text.replace("{employee", "")  # every template field was filled


def test_system_prompt_keeps_bake_off_refusal_wording() -> None:
    """test-step3-r2 F4: the two lines added in 98831e7 cost 5 answerable items (0 gained) and fixed none of
    the capped items, so the prompt is back to the bake-off wording; the extract_sql change stays."""
    gen, _ = _gen()
    cat = contract_catalog("support_agent")
    text = gen.build_messages("q", SUPPORT, cat, cat.table_names())[0].content
    assert "2. a single line: CANNOT_ANSWER: <short reason>\n" in text
    assert "at most 15 words" not in text
    assert "Write nothing after" not in text


def test_messages_layout_examples_and_persona() -> None:
    gen, _ = _gen()
    cat = contract_catalog("support_agent")
    msgs = gen.build_messages("How many tickets are open?", SUPPORT, cat, cat.table_names())
    roles = [m.role for m in msgs]
    assert roles[0] == "system" and roles[-1] == "user"
    assert roles[1:-1] == ["user", "assistant"] * ((len(msgs) - 2) // 2)
    ex_questions = {e.question for e in load_examples() if e.role == "support_agent"}
    shown = {m.content.split("Question: ", 1)[1] for m in msgs[1:-1] if m.role == "user"}
    assert shown == ex_questions
    assert "EMP-1001" in msgs[-1].content and "tm_sup_payments" in msgs[-1].content
    assert msgs[-1].content.endswith("Question: How many tickets are open?")
    assert all("EMP-1001" not in m.content for m in msgs[:-1])  # persona only in the last turn (prompt cache)
    assert any(EXAMPLE_ASKER in m.content for m in msgs[1:-1])


def test_examples_are_filtered_to_linked_tables() -> None:
    gen, _ = _gen()
    cat = contract_catalog("support_agent")
    chosen = gen.examples_for("support_agent", ["customers"])
    assert chosen and all(e.tables <= {"customers"} for e in chosen)
    assert any(e.sql is None for e in chosen)  # refusals are always kept
    msgs = gen.build_messages("q", SUPPORT, cat, ["customers"])
    assert "TABLE tickets" not in msgs[0].content


def test_linked_tables_outside_catalog_are_ignored() -> None:
    gen, _ = _gen()
    cat = contract_catalog("support_agent")
    msgs = gen.build_messages("q", SUPPORT, cat, ["incidents", "tickets"])
    assert "incidents" not in msgs[0].content.split("Tables available")[1]


def test_feedback_turns_are_appended() -> None:
    gen, _ = _gen()
    cat = contract_catalog("support_agent")
    fb = [Feedback("```sql\nSELECT 1 -- x\n```", "comment: comments are not allowed")]
    msgs = gen.build_messages("q", SUPPORT, cat, cat.table_names(), fb)
    assert msgs[-2] == Message("assistant", "```sql\nSELECT 1 -- x\n```")
    assert "comments are not allowed" in msgs[-1].content and "CANNOT_ANSWER" in msgs[-1].content


def test_prompt_is_deterministic() -> None:
    gen, _ = _gen()
    cat = contract_catalog("sre_engineer")
    sre = PersonaContext("sre_01", "EMP-2001", "sre_engineer", "tm_sre", "opsatlas_sre")
    assert gen.build_messages("q", sre, cat, cat.table_names()) == gen.build_messages(
        "q", sre, cat, list(reversed(cat.table_names()))
    )


def test_role_mismatch_is_rejected() -> None:
    gen, _ = _gen()
    with pytest.raises(GeneratorError, match="catalog is for"):
        gen.build_messages("q", FINANCE, contract_catalog("support_agent"), ["tickets"])


def test_template_and_functions_validation() -> None:
    fake = FakeProvider(["x"])
    with pytest.raises(GeneratorError, match="lacks"):
        SqlGenerator(fake, allowed_functions=["count"], system_template="no fields")
    with pytest.raises(GeneratorError, match="empty"):
        SqlGenerator(fake, allowed_functions=[])
    assert "{schema}" in DEFAULT_SYSTEM_PATH.read_text(encoding="utf-8")


def test_generate_returns_kind_and_completion() -> None:
    gen, fake = _gen(["```sql\nSELECT count(*) FROM tickets;\n```", "CANNOT_ANSWER: no NPS"])
    cat = contract_catalog("support_agent")
    g1 = gen.generate("q", SUPPORT, cat, cat.table_names())
    assert g1.kind is GenerationKind.SQL and g1.sql == "SELECT count(*) FROM tickets"
    assert g1.completion.completion_tokens > 0 and len(fake.calls) == 1
    g2 = gen.generate("q", SUPPORT, cat, cat.table_names())
    assert g2.kind is GenerationKind.CANNOT_ANSWER and g2.reason == "no NPS" and g2.sql is None


def test_guard_reasons_the_prompt_warns_about_exist() -> None:
    # The prompt promises rules the guard enforces; keep the reasons they map to in sync.
    assert {Reason.COMMENT, Reason.CONSTANT_PREDICATE, Reason.FUNCTION_NOT_ALLOWED, Reason.MULTIPLE_STATEMENTS} <= set(
        Reason
    )
