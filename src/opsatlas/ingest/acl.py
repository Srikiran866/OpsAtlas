"""Compute a document's ``allowed_roles`` from data/common/roles.yaml.

Semantics (roles.yaml, ``documents`` comment), deny by default:

    visible(persona, doc) = (any grant of persona.role or of all_roles matches doc)
                            and not (any forbidden entry of persona.role matches doc)
    allowed_roles(doc)    = { R : some persona P with P.role == R has visible(P, doc) }

A matcher matches when every key present matches; a list value means "any of".
``owner_team_kind`` is looked up from ``teams``; ``same_team`` compares the persona's
team with the doc's ``owner_team``. ``id`` and ``why`` are annotations.

This is the ingest-time source of the ACL that T-016 stores with every chunk and that
the vector-store pre-filter and Postgres RLS enforce. It never trusts the front matter:
``check_document`` raises if the front matter disagrees.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_ROLES_PATH = Path("data/common/roles.yaml")
ALL_ROLES_KEY = "all_roles"
_ANNOTATION_KEYS = frozenset({"id", "why"})
_LIST_KEYS = frozenset({"doc_type", "sensitivity", "owner_team", "owner_team_kind"})
_BOOL_KEYS = frozenset({"same_team"})


class AclError(ValueError):
    """Raised for an invalid roles file or a matcher key this module does not know."""


class AclMismatchError(AclError):
    """Raised when front matter ``allowed_roles`` differs from the computed value."""


@dataclass(frozen=True)
class Persona:
    persona_id: str
    role: str
    team_id: str


@dataclass(frozen=True)
class DocAttrs:
    """The document attributes the rules look at."""

    doc_id: str
    doc_type: str
    sensitivity: str
    owner_team: str


@dataclass(frozen=True)
class AccessRules:
    team_kinds: Mapping[str, str]
    personas: tuple[Persona, ...]
    roles: tuple[str, ...]
    grants: Mapping[str, tuple[Mapping[str, Any], ...]]
    forbidden: Mapping[str, tuple[Mapping[str, Any], ...]]


def _validate_matcher(matcher: Mapping[str, Any], where: str) -> None:
    for key, value in matcher.items():
        if key in _ANNOTATION_KEYS:
            continue
        if key in _LIST_KEYS:
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise AclError(f"{where}: '{key}' must be a list of strings")
        elif key in _BOOL_KEYS:
            if not isinstance(value, bool):
                raise AclError(f"{where}: '{key}' must be true or false")
        else:
            raise AclError(f"{where}: unknown matcher key '{key}'")


def rules_from_mapping(raw: Mapping[str, Any]) -> AccessRules:
    """Build AccessRules from the parsed roles.yaml mapping, validating every matcher."""
    try:
        team_kinds = {str(t["team_id"]): str(t["kind"]) for t in raw["teams"]}
        personas = tuple(Persona(str(p["persona_id"]), str(p["role"]), str(p["team_id"])) for p in raw["personas"])
        roles = tuple(sorted(str(r) for r in raw["roles"]))
        rule_map: Mapping[str, Any] = raw["documents"]["rules"]
    except (KeyError, TypeError) as exc:
        raise AclError(f"roles file is missing a required key: {exc}") from exc
    grants: dict[str, tuple[Mapping[str, Any], ...]] = {}
    forbidden: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for role_key, block in rule_map.items():
        if role_key != ALL_ROLES_KEY and role_key not in roles:
            raise AclError(f"documents.rules has unknown role '{role_key}'")
        if not isinstance(block, Mapping):
            raise AclError(f"documents.rules.{role_key} must be a mapping")
        for kind, target in (("grants", grants), ("forbidden", forbidden)):
            entries = block.get(kind, []) or []
            for i, m in enumerate(entries):
                if not isinstance(m, Mapping):
                    raise AclError(f"documents.rules.{role_key}.{kind}[{i}] must be a mapping")
                _validate_matcher(m, f"documents.rules.{role_key}.{kind}[{i}]")
            target[role_key] = tuple(entries)
    if forbidden.get(ALL_ROLES_KEY):
        raise AclError("all_roles may only have grants")
    for p in personas:
        if p.role not in roles:
            raise AclError(f"persona {p.persona_id} has unknown role {p.role}")
        if p.team_id not in team_kinds:
            raise AclError(f"persona {p.persona_id} has unknown team {p.team_id}")
    return AccessRules(team_kinds, personas, roles, grants, forbidden)


def load_rules(path: Path = DEFAULT_ROLES_PATH) -> AccessRules:
    """Load and validate data/common/roles.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise AclError(f"{path} is not a mapping")
    return rules_from_mapping(raw)


def matches(matcher: Mapping[str, Any], doc: DocAttrs, persona: Persona, rules: AccessRules) -> bool:
    """True when every non-annotation key of ``matcher`` matches ``doc`` for ``persona``."""
    for key, value in matcher.items():
        if key in _ANNOTATION_KEYS:
            continue
        if key == "doc_type":
            ok = doc.doc_type in value
        elif key == "sensitivity":
            ok = doc.sensitivity in value
        elif key == "owner_team":
            ok = doc.owner_team in value
        elif key == "owner_team_kind":
            kind = rules.team_kinds.get(doc.owner_team)
            if kind is None:
                raise AclError(f"{doc.doc_id}: owner_team {doc.owner_team!r} is not in roles.yaml teams")
            ok = kind in value
        elif key == "same_team":
            ok = (persona.team_id == doc.owner_team) == value
        else:  # pragma: no cover - rejected by _validate_matcher
            raise AclError(f"unknown matcher key '{key}'")
        if not ok:
            return False
    return True


def visible(persona: Persona, doc: DocAttrs, rules: AccessRules) -> bool:
    """Deny by default; a matching forbidden entry always wins over a grant."""
    grant_list = (*rules.grants.get(ALL_ROLES_KEY, ()), *rules.grants.get(persona.role, ()))
    if not any(matches(g, doc, persona, rules) for g in grant_list):
        return False
    return not any(matches(f, doc, persona, rules) for f in rules.forbidden.get(persona.role, ()))


def compute_allowed_roles(doc: DocAttrs, rules: AccessRules) -> tuple[str, ...]:
    """Sorted roles for which at least one persona can see ``doc``."""
    if doc.owner_team not in rules.team_kinds:
        raise AclError(f"{doc.doc_id}: owner_team {doc.owner_team!r} is not in roles.yaml teams")
    return tuple(sorted({p.role for p in rules.personas if visible(p, doc, rules)}))


def check_document(doc: DocAttrs, declared: Iterable[str], rules: AccessRules) -> tuple[str, ...]:
    """Return computed allowed_roles; raise AclMismatchError if ``declared`` differs."""
    computed = compute_allowed_roles(doc, rules)
    declared_sorted = tuple(sorted(declared))
    if computed != declared_sorted:
        raise AclMismatchError(
            f"{doc.doc_id}: front matter allowed_roles {list(declared_sorted)} != "
            f"computed from roles.yaml {list(computed)}"
        )
    return computed
