"""SQL generator (T-035, ADR 0009): question + persona + linked schema -> one SELECT or CANNOT_ANSWER.

The prompt is built from three files next to this module:

* ``prompts/system.txt``: the output contract and the rules the guard enforces (one SELECT, no
  comments, no constant predicates, the function allow-list from ``sql.allowed_functions``), the data
  window and how persona words ("our", "my") map to RLS and the employee id;
* ``prompts/value_hints.yaml``: column value domains from the schema's CHECK constraints, shown only for
  columns in the role's catalog;
* ``examples.jsonl``: ~20 hand-written few-shot examples over the same schema, written independently of
  ``data/sql/golden_sql.jsonl`` (a unit test bounds their similarity to every golden item).

Message layout (system, few-shot turns, question) keeps the role-specific prefix identical across
questions so the runtime can reuse its prompt cache. The schema lists the linked tables in catalog
order, not rank order, for the same reason.

``extract_sql`` turns a model reply into SQL, a refusal, or "no SQL". Precedence (review test-step3-r1 F4):

1. ``<think>...</think>`` blocks are removed; an unterminated ``<think>`` drops everything after it
   (reasoning cut off by the token cap is not an answer);
2. the LAST complete (closed) code fence holding a query (WITH/SELECT) wins, even after a leading
   ``CANNOT_ANSWER``: a model that refuses, reconsiders and then writes a finished query has answered
   with the query (qwen3.5:4b did this on 5 of its 16 false refusals in the bake-off). The guard and
   the database still decide whether it may run, so this never widens access;
3. a leading ``CANNOT_ANSWER`` (a refusal beats a non-query fence such as DELETE and a fence cut off by
   the token cap);
4. the last closed fence tagged as SQL (or untagged) with other content, e.g. a DELETE, for the guard
   to reject with a reason; then a query in an unterminated fence; then a ``CANNOT_ANSWER`` anywhere;
   then an unfenced query up to the first blank line.

It never edits the SQL beyond trimming fences and a trailing semicolon: comments and other rule breaks
are left for the guard to reject, so the repair loop sees them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from opsatlas.llm.client import Completion, LlmProvider, Message
from opsatlas.sql.catalog import Catalog
from opsatlas.sql.linker import tables_in_sql
from opsatlas.store.session import PersonaContext

HERE = Path(__file__).resolve().parent
DEFAULT_EXAMPLES_PATH = HERE / "examples.jsonl"
DEFAULT_SYSTEM_PATH = HERE / "prompts" / "system.txt"
DEFAULT_HINTS_PATH = HERE / "prompts" / "value_hints.yaml"
# Data snapshot end (data/sql/schema.sql "Time model"): the generator treats it as "today".
REFERENCE_DATE = "2026-11-30"
CANNOT_ANSWER = "CANNOT_ANSWER"
EXAMPLE_ASKER = "EMP-0000"


class GeneratorError(ValueError):
    """Malformed examples, hints or prompt template."""


class GenerationKind(StrEnum):
    SQL = "sql"
    CANNOT_ANSWER = "cannot_answer"
    NO_SQL = "no_sql"


@dataclass(frozen=True)
class Extracted:
    kind: GenerationKind
    sql: str | None = None
    reason: str | None = None


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+-]*)[ \t]*\r?\n?(.*?)```", re.DOTALL)
_OPEN_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+-]*)[ \t]*\r?\n(.*)$", re.DOTALL)
_LEADING_REFUSAL = re.compile(r"^[\s*_`#>\"']*CANNOT_ANSWER\b[\s*_`\"':-]*(.*)", re.DOTALL)
_ANY_REFUSAL = re.compile(r"CANNOT_ANSWER\b[\s*_`\"':-]*([^\n]*)")
_BARE_QUERY = re.compile(r"(?ims)^[ \t`]*(?:sql[ \t]*:[ \t]*)?((?:with|select)\b.*)")
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_QUERY_START = re.compile(r"^\s*\(?\s*(?:with|select)\b", re.IGNORECASE)
_SQL_LANGS = frozenset({"", "sql", "postgresql", "postgres", "psql", "pgsql"})


def _clean_sql(sql: str) -> str:
    out = sql.strip().rstrip("`").rstrip()
    while out.endswith(";"):
        out = out[:-1].rstrip()
    return out


def _clean_reason(reason: str) -> str:
    line = reason.strip().splitlines()[0] if reason.strip() else ""
    return line.strip(" *_`\"'.") or "no reason given"


def _strip_thinking(text: str) -> str:
    body = _THINK.sub("", text)
    low = body.lower()
    if "</think>" in low:  # closing tag without its opening tag: keep only what follows it
        body = body[low.rfind("</think>") + len("</think>") :]
        low = body.lower()
    if "<think>" in low:  # opening tag never closed: the rest is unfinished reasoning
        body = body[: low.find("<think>")]
    return body


def extract_sql(text: str) -> Extracted:
    """Parse a model reply; see the module docstring for the precedence rules."""
    body = _strip_thinking(text)
    fences = [(lang.lower(), code) for lang, code in _FENCE.findall(body)]
    queries = [code for _, code in fences if _QUERY_START.match(code)]
    if queries:
        return Extracted(GenerationKind.SQL, sql=_clean_sql(queries[-1]))
    if m := _LEADING_REFUSAL.match(body):
        return Extracted(GenerationKind.CANNOT_ANSWER, reason=_clean_reason(m.group(1)))
    other = [code for lang, code in fences if lang in _SQL_LANGS and code.strip() and CANNOT_ANSWER not in code]
    if other:
        return Extracted(GenerationKind.SQL, sql=_clean_sql(other[-1]))  # e.g. a DELETE: the guard decides
    tail = body[body.rfind("```") :] if fences else body  # text after the last closed fence
    if (m2 := _OPEN_FENCE.search(tail)) and _QUERY_START.match(m2.group(2)):
        return Extracted(GenerationKind.SQL, sql=_clean_sql(m2.group(2)))  # reply cut off before the closing fence
    if m3 := _ANY_REFUSAL.search(body):
        return Extracted(GenerationKind.CANNOT_ANSWER, reason=_clean_reason(m3.group(1)))
    if m4 := _BARE_QUERY.search(body):
        # an unfenced query ends at the first blank line (models put prose after it)
        return Extracted(GenerationKind.SQL, sql=_clean_sql(_BLANK_LINE.split(m4.group(1), maxsplit=1)[0]))
    return Extracted(GenerationKind.NO_SQL)


@dataclass(frozen=True)
class FewShotExample:
    id: str
    role: str
    question: str
    sql: str | None = None
    cannot_answer: str | None = None

    def __post_init__(self) -> None:
        if (self.sql is None) == (self.cannot_answer is None):
            raise GeneratorError(f"{self.id}: exactly one of 'sql' and 'cannot_answer' is required")
        if not self.question.strip():
            raise GeneratorError(f"{self.id}: empty question")

    @property
    def tables(self) -> frozenset[str]:
        return tables_in_sql(self.sql) if self.sql else frozenset()

    def reply(self) -> str:
        return f"```sql\n{self.sql}\n```" if self.sql else f"{CANNOT_ANSWER}: {self.cannot_answer}"


def examples_from_rows(rows: Iterable[Mapping[str, Any]]) -> list[FewShotExample]:
    out: list[FewShotExample] = []
    seen: set[str] = set()
    for r in rows:
        try:
            ex = FewShotExample(
                str(r["id"]),
                str(r["role"]),
                str(r["question"]),
                None if r.get("sql") is None else str(r["sql"]),
                None if r.get("cannot_answer") is None else str(r["cannot_answer"]),
            )
        except KeyError as exc:
            raise GeneratorError(f"example is missing {exc}: {r!r}") from exc
        if ex.id in seen:
            raise GeneratorError(f"duplicate example id {ex.id}")
        seen.add(ex.id)
        out.append(ex)
    return out


def load_examples(path: Path = DEFAULT_EXAMPLES_PATH) -> list[FewShotExample]:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return examples_from_rows(json.loads(ln) for ln in lines)


def load_value_hints(path: Path = DEFAULT_HINTS_PATH) -> dict[str, dict[str, str]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise GeneratorError(f"{path} is not a mapping")
    out: dict[str, dict[str, str]] = {}
    for table, cols in raw.items():
        if not isinstance(cols, Mapping):
            raise GeneratorError(f"{path}: {table} must map column -> hint")
        out[str(table)] = {str(c): str(h) for c, h in cols.items()}
    return out


def render_schema(catalog: Catalog, tables: Iterable[str], hints: Mapping[str, Mapping[str, str]]) -> str:
    """Linked tables in catalog order; tables outside the catalog are dropped (never rendered)."""
    wanted = set(tables)
    blocks: list[str] = []
    for name in catalog.table_names():
        if name not in wanted:
            continue
        t = catalog.tables[name]
        head = f"TABLE {name}" + (f": {t.comment}" if t.comment else "")
        lines = [head]
        for c in t.columns:
            hint = hints.get(name, {}).get(c.name)
            lines.append(f"  {c.name} {c.data_type}" + (f"  [{hint}]" if hint else ""))
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def ask_line(question: str, employee_id: str, team_id: str) -> str:
    return f"Asked by employee_id {employee_id} of team_id {team_id}.\nQuestion: {question.strip()}"


REPAIR_TEMPLATE = (
    "That reply could not be used: {error}\n"
    "Write a corrected query that follows every rule, in a ```sql code block, "
    "or reply CANNOT_ANSWER: <reason> if the tables cannot answer the question."
)


@dataclass(frozen=True)
class Feedback:
    """A previous attempt and why it failed, sent back to the model by the repair loop."""

    reply: str
    error: str


@dataclass(frozen=True)
class Generation:
    kind: GenerationKind
    sql: str | None
    reason: str | None
    raw_text: str
    completion: Completion


class SqlGenerator:
    """Builds the prompt and calls the provider. Deterministic given the provider's settings."""

    def __init__(
        self,
        provider: LlmProvider,
        *,
        allowed_functions: Iterable[str],
        examples: Sequence[FewShotExample] | None = None,
        hints: Mapping[str, Mapping[str, str]] | None = None,
        system_template: str | None = None,
        reference_date: str = REFERENCE_DATE,
    ) -> None:
        self.provider = provider
        self.functions = ", ".join(sorted({f.lower() for f in allowed_functions}))
        if not self.functions:
            raise GeneratorError("allowed_functions is empty")
        self.examples = list(load_examples() if examples is None else examples)
        self.hints = load_value_hints() if hints is None else hints
        self.template = DEFAULT_SYSTEM_PATH.read_text(encoding="utf-8") if system_template is None else system_template
        for field in ("{schema}", "{functions}", "{reference_date}", "{role}"):
            if field not in self.template:
                raise GeneratorError(f"system template lacks {field}")
        self.reference_date = reference_date

    def examples_for(self, role: str, tables: Iterable[str]) -> list[FewShotExample]:
        """The role's examples whose tables are all in the linked set (refusal examples always)."""
        allowed = set(tables)
        return [e for e in self.examples if e.role == role and e.tables <= allowed]

    def build_messages(
        self,
        question: str,
        persona: PersonaContext,
        catalog: Catalog,
        tables: Sequence[str],
        feedback: Sequence[Feedback] = (),
    ) -> list[Message]:
        if catalog.role != persona.role:
            raise GeneratorError(f"catalog is for {catalog.role}, persona {persona.persona_id} is {persona.role}")
        linked = [t for t in tables if catalog.has_table(t)]
        system = self.template.format(
            schema=render_schema(catalog, linked, self.hints),
            functions=self.functions,
            reference_date=self.reference_date,
            role=persona.role,
        )
        msgs = [Message("system", system)]
        for ex in self.examples_for(persona.role, linked):
            msgs.append(Message("user", ask_line(ex.question, EXAMPLE_ASKER, "tm_example")))
            msgs.append(Message("assistant", ex.reply()))
        msgs.append(Message("user", ask_line(question, persona.employee_id, persona.team_id)))
        for fb in feedback:
            msgs.append(Message("assistant", fb.reply))
            msgs.append(Message("user", REPAIR_TEMPLATE.format(error=fb.error)))
        return msgs

    def generate(
        self,
        question: str,
        persona: PersonaContext,
        catalog: Catalog,
        tables: Sequence[str],
        feedback: Sequence[Feedback] = (),
    ) -> Generation:
        completion = self.provider.chat(self.build_messages(question, persona, catalog, tables, feedback))
        ex = extract_sql(completion.text)
        return Generation(ex.kind, ex.sql, ex.reason, completion.text, completion)
