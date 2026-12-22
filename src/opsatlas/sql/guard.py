"""SQL guard: AST validation of model-written SQL before it reaches the database (T-032, ADR 0006).

The input is parsed with sqlglot (postgres dialect) and accepted only if it is exactly one read query
(SELECT, CTEs, set operations) that stays inside the role's catalog. Everything else is rejected with
typed reasons (``Reason``); the checks walk the WHOLE tree, so a forbidden construct inside a CTE,
a LATERAL subquery, a WHERE clause or a FROM-function is found as well (T-021 finding).

What is executed is not the input text but the guard's own rendering of the parsed tree
(``ApprovedQuery.sql``), and that rendering must itself pass the guard and render identically. So the
database runs exactly the statement the guard validated; tokenizer differences between sqlglot and
Postgres (nested comments, escape strings) cannot smuggle a second statement past the check.

Comments are REJECTED, not stripped (ADR 0006): a single generated SELECT never needs one, comment
syntax is where the two tokenizers disagree (Postgres nests ``/* */``, sqlglot does not), and a
rejection gives the repair loop a clear message instead of silently changing the query.

Catalog failures come in two kinds the repair loop must tell apart (ADR 0006, ADR 0009 section 3):

* ``table_not_in_catalog`` / ``column_not_in_catalog``: the name EXISTS in the database (the roles.yaml
  schema contract, Postgres system columns, the chunk store) but is hidden from this role. A refusal;
  the detail is never sent to the model.
* ``unknown_table`` / ``unknown_column``: the name exists in NO table of the schema contract (an invented
  name or a wrong alias). Repairable; the detail is fed back to the model, so it is built only from
  names the model wrote that exist nowhere and from the role's OWN catalog, never from hidden names.
  When a query mixes an unknown name with anything that could be hidden in what it reads, the refusal
  wins.
* ``star_over_hidden_columns``: a ``*`` expands over a base table with columns hidden from the role.
  Repairable: the message lists that table's visible columns (the role's own catalog only).

The schema contract (``all_tables``) is read from roles.yaml by the app, not from a superuser
connection, and is used only for this classification; it never reaches a prompt.

The guard is a front line, not the permission layer: grants and RLS in the database still decide what
rows a persona sees (CLAUDE.md, "permissions in the data layer").
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.dialects.postgres import Postgres
from sqlglot.errors import OptimizeError, SqlglotError
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope
from sqlglot.tokenizer_core import TokenType

from opsatlas.config import SqlConfig
from opsatlas.sql.catalog import Catalog, all_table_columns

DIALECT = "postgres"
_PG = Postgres()


class Reason(StrEnum):
    EMPTY = "empty"
    UNPARSEABLE = "unparseable"
    COMMENT = "comment"
    MULTIPLE_STATEMENTS = "multiple_statements"
    NOT_SELECT = "not_select"
    DML = "dml"
    DDL = "ddl"
    SESSION_CHANGE = "session_change"
    SESSION_FUNCTION = "session_function"
    EXPLAIN = "explain"
    PROCEDURAL = "procedural"
    TRANSACTION_CONTROL = "transaction_control"
    LOCKING = "locking"
    FUNCTION_NOT_ALLOWED = "function_not_allowed"
    SYSTEM_CATALOG = "system_catalog"
    RLS_INTERNAL = "rls_internal"
    TABLE_NOT_IN_CATALOG = "table_not_in_catalog"
    COLUMN_NOT_IN_CATALOG = "column_not_in_catalog"
    UNKNOWN_TABLE = "unknown_table"
    UNKNOWN_COLUMN = "unknown_column"
    STAR_OVER_HIDDEN_COLUMNS = "star_over_hidden_columns"
    CTE_SHADOWS_TABLE = "cte_shadows_table"
    CONSTANT_PREDICATE = "constant_predicate"


@dataclass(frozen=True)
class Violation:
    reason: Reason
    detail: str

    def __str__(self) -> str:
        return f"{self.reason.value}: {self.detail}"


_APPROVAL_KEY = object()


@dataclass(frozen=True)
class ApprovedQuery:
    """A query the guard accepted for ``role``. Only ``SqlGuard.check`` can construct one."""

    sql: str
    role: str
    tables: frozenset[str]
    _key: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._key is not _APPROVAL_KEY:
            raise TypeError("ApprovedQuery is created by SqlGuard.check only")


@dataclass(frozen=True)
class GuardResult:
    violations: tuple[Violation, ...]
    approved: ApprovedQuery | None

    @property
    def ok(self) -> bool:
        return self.approved is not None

    @property
    def reasons(self) -> frozenset[Reason]:
        return frozenset(v.reason for v in self.violations)

    def message(self) -> str:
        """One line per violation, for logs and the repair loop."""
        return "; ".join(str(v) for v in self.violations) if self.violations else "ok"


# Function names that read or change session/server state. The allow-list already rejects them;
# this list only gives them a sharper reason. (A security constant, not a tunable.)
SESSION_FUNCTIONS = frozenset(
    {
        "set_config",
        "current_setting",
        "current_user",
        "session_user",
        "current_role",
        "user",
        "current_schema",
        "current_schemas",
        "current_database",
        "inet_client_addr",
        "inet_server_addr",
        "version",
    }
)
RLS_FUNCTIONS = frozenset({"support_team"})
RLS_SCHEMAS = frozenset({"opsatlas_rls"})
# Postgres system columns: they exist on every table, so a reference is a hidden-name refusal, not a typo.
SYSTEM_COLUMNS = frozenset({"ctid", "xmin", "xmax", "cmin", "cmax", "tableoid", "oid"})
# Relations outside the roles.yaml contract that exist in the database (store/schema.sql: docs.chunks).
APP_RELATIONS = frozenset({"chunks"})
MAX_LISTED_TABLES = 20  # bound on the repair-message table list (catalogs have at most 11 tables)
SYSTEM_SCHEMAS = frozenset({"pg_catalog", "information_schema", "pg_toast"})

_TXN_COMMANDS = frozenset({"BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT", "SAVEPOINT", "RELEASE"})
_SESSION_COMMANDS = frozenset({"SET", "RESET", "SHOW", "DISCARD", "LOAD", "LISTEN", "NOTIFY", "UNLISTEN"})


def _types(*names: str) -> tuple[type, ...]:
    """Expression classes (or sqlglot mixins such as Connector) by name; names this version lacks are skipped."""
    return tuple(cls for n in names if isinstance(cls := getattr(exp, n, None), type))


_DML = _types("Insert", "Update", "Delete", "Merge", "Copy")
_DDL = _types(
    "Create", "Drop", "Alter", "AlterTable", "TruncateTable", "Into", "Comment", "Grant", "Revoke", "Analyze",
    "Refresh", "Cache", "Uncache", "Pragma", "Use", "Attach", "Detach",
)  # fmt: skip
_SESSION = _types("Set", "SetItem")
_TXN = _types("Transaction", "Commit", "Rollback")
# Func subclasses that are SQL syntax rather than a named call; their parts are still walked.
_SYNTAX_FUNCS = _types("Connector", "Case", "If", "Cast", "Array", "Struct", "Interval")
_QUERY_ROOTS = _types("Select", "SetOperation", "Union", "Intersect", "Except")


def function_name(node: exp.Func) -> str | None:
    """The Postgres function name the node renders to, or None if it does not render as ``name(...)``.

    Anonymous (unknown to sqlglot) calls keep their written name. Typed nodes are rendered in the
    postgres dialect and must render as ``name(...)`` with the call's parenthesis closing last, or as a
    single bare keyword (``CURRENT_DATE``); anything else (operators) returns None and is rejected.
    """
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    try:
        toks = _PG.tokenize(node.sql(dialect=DIALECT))
    except SqlglotError:
        return None
    if len(toks) == 1:
        return toks[0].text.lower()
    if len(toks) < 3 or toks[1].token_type != TokenType.L_PAREN or toks[-1].token_type != TokenType.R_PAREN:
        return None
    depth = 0
    for i, t in enumerate(toks[1:], start=1):
        if t.token_type == TokenType.L_PAREN:
            depth += 1
        elif t.token_type == TokenType.R_PAREN:
            depth -= 1
            if depth == 0 and i != len(toks) - 1:
                return None
    return toks[0].text.lower()


def _base_table_aliases(tree: exp.Expr) -> set[str]:
    """Names under which a BASE table row can be referenced whole (``SELECT t FROM tickets t``).

    A reference to a CTE is left out (review test-step3-r2 F5): its whole row holds only the columns the
    CTE body selects, which the guard checks where they stand, and PostgreSQL resolves
    ``WITH r AS (SELECT ... AS r) SELECT r FROM r`` to the column ``r``. A CTE name can never equal a
    table name (``CTE_SHADOWS_TABLE``), so an unqualified table reference whose name is a CTE is that CTE.
    The exclusion is per reference: a base table aliased with a CTE's name (``FROM employees AS r``) is
    still a base table, so its whole-row reference is still refused.
    """
    ctes = {cte.alias_or_name for cte in tree.find_all(exp.CTE)}
    return {
        t.alias_or_name
        for t in tree.find_all(exp.Table)
        if isinstance(t.this, exp.Identifier) and not (not t.db and not t.catalog and t.name in ctes)
    }


class SqlGuard:
    """Validates SQL for one role's catalog. Stateless after construction; safe to reuse."""

    def __init__(
        self, catalog: Catalog, *, allowed_functions: Iterable[str], all_tables: Mapping[str, frozenset[str]]
    ) -> None:
        self.catalog = catalog
        self.allowed_functions = frozenset(f.lower() for f in allowed_functions)
        self.all_tables = dict(all_tables)
        unknown = sorted(set(catalog.tables) - set(self.all_tables))
        if unknown:
            raise ValueError(f"catalog tables {unknown} are not in the schema contract")
        self._partial = frozenset(
            t for t in catalog.tables if catalog.tables[t].column_names != self.all_tables.get(t, frozenset())
        )
        # Classification only (never rendered into a prompt): which names exist but are hidden.
        self._schema_columns = frozenset().union(*self.all_tables.values()) | SYSTEM_COLUMNS
        self._existing_tables = frozenset(self.all_tables) | APP_RELATIONS
        self._hidden_tables = self._existing_tables - frozenset(catalog.tables)
        self._hidden_by_table = {
            t: cols - catalog.tables[t].column_names if t in catalog.tables else cols
            for t, cols in self.all_tables.items()
        }
        self._full_schema: dict[str, object] = {
            t: dict.fromkeys(sorted(cols), "TEXT") for t, cols in self.all_tables.items()
        }

    # -- public -----------------------------------------------------------------------------------
    def check(self, sql: str) -> GuardResult:
        try:
            violations, rendered, tables = self._check(sql)
            if not violations and rendered is not None:
                # The text we will execute must itself pass and be a rendering fixed point.
                again, rendered2, _ = self._check(rendered)
                if again or rendered2 != rendered:
                    violations = [Violation(Reason.UNPARSEABLE, "guard rendering is not stable; refusing")]
        except RecursionError:
            violations, rendered, tables = [Violation(Reason.UNPARSEABLE, "query nesting too deep")], None, set()
        except Exception as exc:  # fail closed on any parser/optimizer surprise
            violations = [Violation(Reason.UNPARSEABLE, f"guard could not analyse the query: {type(exc).__name__}")]
            rendered, tables = None, set()
        if violations or rendered is None:
            return GuardResult(tuple(dict.fromkeys(violations)), None)
        return GuardResult((), ApprovedQuery(rendered, self.catalog.role, frozenset(tables), _APPROVAL_KEY))

    # -- steps ------------------------------------------------------------------------------------
    def _check(self, sql: str) -> tuple[list[Violation], str | None, set[str]]:
        if not sql or not sql.strip() or not sql.strip().strip(";").strip():
            return [Violation(Reason.EMPTY, "no SQL statement")], None, set()
        try:
            tokens = _PG.tokenize(sql)
        except SqlglotError as exc:
            return [Violation(Reason.UNPARSEABLE, _short(exc))], None, set()
        if any(t.comments for t in tokens) or (not tokens and ("--" in sql or "/*" in sql)):
            return [Violation(Reason.COMMENT, "comments are not allowed in generated SQL")], None, set()
        try:
            statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
        except SqlglotError as exc:
            by_keyword = _keyword_violation(tokens[0].text) if tokens else None
            return [by_keyword or Violation(Reason.UNPARSEABLE, _short(exc))], None, set()
        if not statements:
            return [Violation(Reason.EMPTY, "no SQL statement")], None, set()
        out: list[Violation] = []
        if len(statements) > 1:
            out.append(Violation(Reason.MULTIPLE_STATEMENTS, f"{len(statements)} statements; exactly one is allowed"))
        tables: set[str] = set()
        for stmt in statements:
            out.extend(self._check_statement(stmt, tables))
        if out:
            return out, None, tables
        return [], statements[0].sql(dialect=DIALECT), tables

    def _check_statement(self, stmt: exp.Expr, tables: set[str]) -> list[Violation]:
        out = self._check_root(stmt)
        out.extend(self._check_nodes(stmt))
        tree = normalize_identifiers(stmt.copy(), dialect=DIALECT)
        out.extend(self._check_tables(tree, tables))
        if not out:
            out.extend(self._check_columns(tree))
        return out

    def _check_root(self, stmt: exp.Expr) -> list[Violation]:
        root = stmt.this if isinstance(stmt, exp.Subquery) else stmt
        if isinstance(root, _QUERY_ROOTS):
            return []
        if isinstance(root, exp.Command):
            return [_command_violation(root)]
        return [_node_violation(root) or Violation(Reason.NOT_SELECT, f"{type(root).__name__} is not a SELECT")]

    def _check_nodes(self, stmt: exp.Expr) -> list[Violation]:
        out: list[Violation] = []
        for node in stmt.walk():
            if node is stmt:
                continue
            if isinstance(node, exp.Command):
                out.append(_command_violation(node))
            elif (v := _node_violation(node)) is not None:
                out.append(v)
            elif isinstance(node, exp.Dot) and isinstance(node.expression, exp.Func):
                out.append(_qualified_function_violation(node))
            elif isinstance(node, exp.Func) and not isinstance(node, _SYNTAX_FUNCS):
                if (fv := self._function_violation(node)) is not None:
                    out.append(fv)
            elif isinstance(node, _COMPARISONS) and _is_constant(node.left) and _is_constant(node.right):
                text = node.sql(dialect=DIALECT)
                out.append(Violation(Reason.CONSTANT_PREDICATE, f"comparison of constants {text!r}"))
            elif isinstance(node, exp.Or) and any(isinstance(x, exp.Boolean) for x in (node.left, node.right)):
                out.append(Violation(Reason.CONSTANT_PREDICATE, "OR with a boolean literal"))
            elif _is_reg_type(node):
                out.append(Violation(Reason.SYSTEM_CATALOG, f"cast to {node.sql(dialect=DIALECT)}"))
        return out

    def _function_violation(self, node: exp.Func) -> Violation | None:
        name = function_name(node)
        if name is None:
            return Violation(Reason.FUNCTION_NOT_ALLOWED, f"unrecognised function form {type(node).__name__}")
        if name in RLS_FUNCTIONS:
            return Violation(Reason.RLS_INTERNAL, f"{name}() is internal to row-level security")
        if name in SESSION_FUNCTIONS:
            return Violation(Reason.SESSION_FUNCTION, f"{name}() reads or changes session state")
        if name.startswith("pg_"):
            return Violation(Reason.SYSTEM_CATALOG, f"{name}() is a server function")
        if name not in self.allowed_functions:
            return Violation(Reason.FUNCTION_NOT_ALLOWED, f"{name}() is not on the allow-list")
        return None

    def _check_tables(self, tree: exp.Expr, tables: set[str]) -> list[Violation]:
        out: list[Violation] = []
        ctes = set()
        for cte in tree.find_all(exp.CTE):
            alias = cte.alias_or_name
            if alias in self.all_tables or alias.startswith("pg_"):
                out.append(Violation(Reason.CTE_SHADOWS_TABLE, f"CTE name {alias!r} shadows a database table"))
            ctes.add(alias)
        for t in tree.find_all(exp.Table):
            if not isinstance(t.this, exp.Identifier):
                continue  # FROM-function (e.g. generate_series); checked as a function
            name, schema = t.name, t.db
            if schema in SYSTEM_SCHEMAS or t.catalog in SYSTEM_SCHEMAS or name.startswith("pg_"):
                out.append(Violation(Reason.SYSTEM_CATALOG, f"system catalog reference {t.sql(dialect=DIALECT)}"))
            elif schema in RLS_SCHEMAS:
                out.append(Violation(Reason.RLS_INTERNAL, f"reference to {t.sql(dialect=DIALECT)}"))
            elif t.catalog or (schema and schema != "public"):
                out.append(Violation(Reason.TABLE_NOT_IN_CATALOG, f"{t.sql(dialect=DIALECT)} is outside the catalog"))
            elif not schema and name in ctes:
                continue
            elif name in self._existing_tables and not self.catalog.has_table(name):
                out.append(Violation(Reason.TABLE_NOT_IN_CATALOG, f"table {name!r} is not available to this role"))
            elif not self.catalog.has_table(name):
                out.append(Violation(Reason.UNKNOWN_TABLE, self._unknown_table_detail(name)))
            else:
                tables.add(name)
        return out

    def _check_columns(self, tree: exp.Expr) -> list[Violation]:
        out: list[Violation] = []
        base_aliases = _base_table_aliases(tree)
        catalog_columns = {c for t in self.catalog.tables.values() for c in t.column_names}
        output_aliases = {p.alias for sel in tree.find_all(exp.Select) for p in sel.expressions if p.alias}
        for col in tree.find_all(exp.Column):
            if col.table or col.name not in base_aliases or col.name in catalog_columns:
                continue
            if col.name in output_aliases and not _in_projection(col):
                continue  # ORDER BY / GROUP BY / HAVING use of an output alias, e.g. ORDER BY tickets
            out.append(Violation(Reason.COLUMN_NOT_IN_CATALOG, f"whole-row reference {col.name!r}"))
        if out:
            return out
        if star_tables := self._stars_reaching_hidden_columns(tree):
            return [Violation(Reason.STAR_OVER_HIDDEN_COLUMNS, self._star_detail(star_tables))]
        try:
            qualify(
                tree.copy(),
                schema=dict(self.catalog.sqlglot_schema()),
                dialect=DIALECT,
                validate_qualify_columns=True,
                quote_identifiers=False,
            )
        except OptimizeError as exc:
            out.append(self._classify_unresolved(tree, exc))
        return out

    # -- stars ------------------------------------------------------------------------------------
    def _stars_reaching_hidden_columns(self, tree: exp.Expr) -> list[str]:
        """Partly hidden base tables that a ``*`` / ``t.*`` expands over (review test-step3-r1 F1).

        A star expands over the sources of its own SELECT only. A source that is a derived table or a
        CTE has an explicit column list (its own stars are checked where they stand), so a star over it
        never reaches a hidden column. Only a star whose SELECT reads a partly hidden BASE table is
        reported. Fails closed: if the scope of a star cannot be determined, every partly hidden table
        in the query counts as reached.
        """
        stars = [s for s in tree.find_all(exp.Star) if not isinstance(s.parent, exp.Count)]
        if not stars:
            return []
        everywhere = self._partial & {t.name for t in tree.find_all(exp.Table) if isinstance(t.this, exp.Identifier)}
        try:
            scopes = {id(sc.expression): sc for sc in traverse_scope(tree)}
        except (OptimizeError, SqlglotError):
            return sorted(everywhere)
        reached: set[str] = set()
        for star in stars:
            select = star.find_ancestor(exp.Select)
            scope = scopes.get(id(select)) if select is not None else None
            if scope is None:
                reached |= everywhere
                continue
            qualifier = star.parent.table if isinstance(star.parent, exp.Column) else ""
            if qualifier:
                if qualifier not in scope.sources:
                    reached |= everywhere
                    continue
                sources = [scope.sources[qualifier]]
            else:
                sources = list(scope.sources.values())
            for src in sources:
                if isinstance(src, exp.Table) and isinstance(src.this, exp.Identifier) and src.name in self._partial:
                    reached.add(src.name)
        return sorted(reached)

    def _star_detail(self, tables: list[str]) -> str:
        """Repair text built from the role's own catalog only: the tables and their visible columns."""
        listing = "; ".join(f"{t}({', '.join(c.name for c in self.catalog.tables[t].columns)})" for t in tables)
        names = ", ".join(tables)
        return f"* would read columns this role cannot see in {names}; name the columns. Columns you can use: {listing}"

    # -- unknown vs hidden ------------------------------------------------------------------------
    def _unknown_table_detail(self, name: str) -> str:
        """Repair text for an invented table: the name the model wrote plus the role's own tables."""
        listed = self.catalog.table_names()[:MAX_LISTED_TABLES]
        return f"table {name!r} does not exist; tables you can query: {', '.join(listed)}"

    def _classify_unresolved(self, tree: exp.Expr, exc: OptimizeError) -> Violation:
        """A column that did not resolve against the role catalog: hidden (refusal) or unknown (repair).

        Hidden if the query resolves against the full schema contract (so every name exists), or if any
        column name / qualifier it uses is a hidden table's name, a system column, or a column hidden
        from the role in one of the base tables the query reads. Otherwise unknown (repairable).

        A name that exists only as a hidden column of a table the query does NOT read is unknown, not
        hidden (review test-step3-r1 F3, ADR 0006 addendum): every table the query reads is visible to
        the role (``_check_tables`` ran first) and the name is in none of them, hidden or not, so the
        model invented a column on a visible table. The repair text lists only names that exist nowhere
        and the role's own columns, so the hidden name is not sent back.
        """
        hidden = Violation(Reason.COLUMN_NOT_IN_CATALOG, _short(exc))
        try:
            qualify(
                tree.copy(),
                schema=self._full_schema,
                dialect=DIALECT,
                validate_qualify_columns=True,
                quote_identifiers=False,
            )
            return hidden
        except OptimizeError:
            pass
        columns = list(tree.find_all(exp.Column))
        base = {t.name for t in tree.find_all(exp.Table) if isinstance(t.this, exp.Identifier)}
        suspect = set(SYSTEM_COLUMNS | self._hidden_tables)
        for t in base:
            suspect |= self._hidden_by_table.get(t, frozenset())
        used = {c.name for c in columns} | {c.table for c in columns if c.table}
        if used & suspect:
            return hidden
        return Violation(Reason.UNKNOWN_COLUMN, self._unknown_column_detail(tree, columns, base))

    def _unknown_column_detail(self, tree: exp.Expr, columns: list[exp.Column], base: set[str]) -> str:
        """Repair text: names the model wrote that exist in no table, and the role's columns of the tables
        it read. Only those two sources, so no name hidden from the role can appear."""
        aliases = {t.alias_or_name for t in tree.find_all(exp.Table)} | {
            c.alias_or_name for c in tree.find_all(exp.CTE)
        }
        aliases |= {s.alias for s in tree.find_all(exp.Subquery) if s.alias}
        outputs = {p.alias for sel in tree.find_all(exp.Select) for p in sel.expressions if p.alias}
        invented = sorted({c.name for c in columns if c.name not in self._schema_columns and c.name not in outputs})
        qualifiers = sorted(
            {c.table for c in columns if c.table and c.table not in aliases and c.table not in self._existing_tables}
        )
        parts = []
        if invented:
            parts.append(f"column(s) {', '.join(invented)} do not exist")
        if qualifiers:
            parts.append(f"table alias(es) {', '.join(qualifiers)} are not defined in the query")
        if not parts:
            parts.append("a column reference could not be resolved (check aliases and which table owns each column)")
        tables = [t for t in self.catalog.table_names() if t in base]
        if tables:
            listing = "; ".join(f"{t}({', '.join(c.name for c in self.catalog.tables[t].columns)})" for t in tables)
            parts.append(f"columns you can use: {listing}")
        return "; ".join(parts)


_COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.NullSafeEQ, exp.NullSafeNEQ)


def _is_constant(node: exp.Expr) -> bool:
    """True if the expression reads no column and no subquery (e.g. ``'1'``, ``1 + 1``, ``'a' || 'b'``)."""
    return node.find(exp.Column, exp.Query, exp.Star) is None


def _is_reg_type(node: exp.Expr) -> bool:
    """``regclass``, ``regproc`` and friends resolve names against the system catalog."""
    if not isinstance(node, (exp.DataType, exp.ObjectIdentifier)):
        return False
    return node.sql(dialect=DIALECT).lower().startswith("reg")


def _in_projection(col: exp.Expr) -> bool:
    """True if ``col`` sits inside the SELECT list of its nearest enclosing SELECT."""
    node: exp.Expr | None = col
    while node is not None and node.parent is not None:
        if isinstance(node.parent, exp.Select):
            return node.arg_key == "expressions"
        node = node.parent
    return False


def _short(exc: BaseException, limit: int = 200) -> str:
    text = " ".join(str(exc).split())
    return text[:limit]


def _keyword_violation(first_word: str) -> Violation | None:
    """Typed reason from the leading keyword when sqlglot cannot parse a statement it does not model."""
    v = _command_violation(exp.Command(this=first_word.upper(), expression=exp.Literal.string("")))
    return None if v.reason == Reason.NOT_SELECT else v


def _command_violation(node: exp.Command) -> Violation:
    name = str(node.this).upper()
    text = node.sql(dialect=DIALECT)[:80]
    if name == "EXPLAIN":
        return Violation(Reason.EXPLAIN, "EXPLAIN is not allowed (plans leak row estimates)")
    if name in ("DO", "CALL"):
        return Violation(Reason.PROCEDURAL, f"{name} runs procedural code")
    if name in _TXN_COMMANDS:
        return Violation(Reason.TRANSACTION_CONTROL, f"{name} controls the transaction")
    if name in _SESSION_COMMANDS:
        return Violation(Reason.SESSION_CHANGE, f"{text!r} touches session settings")
    if name == "COPY":
        return Violation(Reason.DML, "COPY moves data in or out")
    return Violation(Reason.NOT_SELECT, f"{text!r} is not a SELECT")


def _node_violation(node: exp.Expr) -> Violation | None:
    kind = type(node).__name__
    if isinstance(node, _DML):
        return Violation(Reason.DML, f"{kind} modifies data")
    if isinstance(node, _DDL):
        return Violation(Reason.DDL, f"{kind} changes the schema or creates objects")
    if isinstance(node, _SESSION):
        return Violation(Reason.SESSION_CHANGE, f"SET {node.sql(dialect=DIALECT)[:60]!r}")
    if isinstance(node, _TXN):
        return Violation(Reason.TRANSACTION_CONTROL, f"{kind} controls the transaction")
    if isinstance(node, exp.Lock):
        return Violation(Reason.LOCKING, "row locking clauses (FOR UPDATE/SHARE) are not allowed")
    return None


def _qualified_function_violation(node: exp.Dot) -> Violation:
    schema = node.this.name.lower() if isinstance(node.this, (exp.Identifier, exp.Column)) else ""
    fn = node.expression
    name = str(fn.name).lower() if isinstance(fn, exp.Anonymous) else (function_name(fn) or "?")
    if schema in RLS_SCHEMAS or name in RLS_FUNCTIONS:
        return Violation(Reason.RLS_INTERNAL, f"{schema}.{name}() is internal to row-level security")
    if schema in SYSTEM_SCHEMAS:
        return Violation(Reason.SYSTEM_CATALOG, f"{schema}.{name}() is a system function")
    return Violation(Reason.FUNCTION_NOT_ALLOWED, f"schema-qualified function {schema}.{name}()")


def guard_for(catalog: Catalog, cfg: SqlConfig, roles_raw: Mapping[str, Any]) -> SqlGuard:
    """Guard for ``catalog`` with the configured allow-list and the roles.yaml schema contract."""
    return SqlGuard(catalog, allowed_functions=cfg.allowed_functions, all_tables=all_table_columns(roles_raw))
