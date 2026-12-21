"""Answer-matching rules for OpsAtlas evals (decided in T-008; rationale in tests/data/README.md).

Two levels:
  * match_result(expected, predicted, ...) compares a predicted SQL result set to a golden
    `expected_result` ({"columns", "rows", "row_count", "ordered"} or {"error": {...}}).
  * text_covers_result(expected, text) checks that a natural-language answer states the expected values
    (for small results only; long lists are graded count-plus-sample, see README).

Rules, in short:
  R1 column names are ignored; each expected column maps to a distinct predicted column with the same
     values (extra predicted columns are allowed, at most MAX_EXTRA_COLUMNS);
  R2 numbers match within rounding of the coarser value (half a unit in its last decimal place), or
     relative 1e-6 (float noise); a whole column may differ by a x100 / x0.01 percent-vs-fraction scale;
  R3 strings compare case-, whitespace- and trailing-punctuation-insensitively; ISO dates/timestamps
     compare as instants (a date equals a midnight-UTC timestamp); NULL equals only NULL;
  R4 if expected `ordered` is true, row order matters; otherwise rows are a multiset;
  R5 row counts must match, except in the per-item modes of eval/answer_overrides.yaml
     (label_ranking, subset_columns + alternatives, count_and_sample).
"""

from __future__ import annotations

import datetime as dt
import itertools
import math
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Sequence

MAX_EXTRA_COLUMNS = 3
REL_TOL = 1e-6  # float noise only; legitimate rounding is covered by the half-unit rule
SCALES = (1.0, 100.0, 0.01)
SAMPLE_SIZE = 5


@dataclass(frozen=True)
class Match:
    ok: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.ok


# --------------------------------------------------------------------------- scalars


def _decimals(x: float | int) -> int:
    if isinstance(x, int):
        return 0
    s = repr(float(x))
    if "e" in s or "E" in s:
        return 10
    return len(s.split(".")[1].rstrip("0")) if "." in s else 0


def num_eq(a: float | int, b: float | int, scale: float = 1.0) -> bool:
    a, b = float(a) * scale, float(b)
    if math.isclose(a, b, rel_tol=REL_TOL, abs_tol=1e-9):
        return True
    coarse = min(_decimals(round(a, 10) if scale != 1.0 else a), _decimals(b))
    return abs(a - b) <= 0.5 * 10 ** (-coarse) + 1e-9


def _as_number(v: Any) -> float | int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.strip()):
        return float(v) if "." in v else int(v)
    return None


def _as_instant(v: Any) -> dt.datetime | None:
    if isinstance(v, dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=dt.timezone.utc)
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day, tzinfo=dt.timezone.utc)
    if isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}", v.strip()):
        s = v.strip().replace("Z", "+00:00").replace(" ", "T", 1)
        try:
            d = dt.datetime.fromisoformat(s)
        except ValueError:
            return None
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    return None


def _norm_str(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v)).strip().rstrip(".").casefold()


def value_eq(expected: Any, predicted: Any, scale: float = 1.0) -> bool:
    if expected is None or predicted is None:
        return expected is None and predicted is None
    if isinstance(expected, bool) or isinstance(predicted, bool):
        truthy = {"true", "t", "yes", "1"}
        e = expected if isinstance(expected, bool) else _norm_str(expected) in truthy
        p = predicted if isinstance(predicted, bool) else _norm_str(predicted) in truthy
        return e == p
    ne, np_ = _as_number(expected), _as_number(predicted)
    if ne is not None and np_ is not None:
        return num_eq(np_, ne, scale)
    ie, ip = _as_instant(expected), _as_instant(predicted)
    if ie is not None and ip is not None:
        return ie == ip
    return _norm_str(expected) == _norm_str(predicted)


# --------------------------------------------------------------------------- result sets


def _rows_equal(exp_rows: Sequence[Sequence[Any]], pred_rows: Sequence[Sequence[Any]],
                mapping: Sequence[int], scales: Sequence[float], ordered: bool) -> bool:
    proj = [[r[j] for j in mapping] for r in pred_rows]
    if ordered:
        return all(all(value_eq(e, p, s) for e, p, s in zip(er, pr, scales)) for er, pr in zip(exp_rows, proj))
    remaining = list(proj)
    for er in exp_rows:
        for k, pr in enumerate(remaining):
            if all(value_eq(e, p, s) for e, p, s in zip(er, pr, scales)):
                del remaining[k]
                break
        else:
            return False
    return True


def _column_candidates(exp_rows, pred_rows, i: int, n_pred: int) -> list[tuple[int, float]]:
    out = []
    ecol = [r[i] for r in exp_rows]
    for j in range(n_pred):
        pcol = [r[j] for r in pred_rows]
        for s in SCALES:
            if s != 1.0 and not all(_as_number(x) is not None or x is None for x in ecol):
                continue
            # multiset check on the column alone (cheap filter before the joint row check)
            rem = list(pcol)
            ok = True
            for e in ecol:
                for k, p in enumerate(rem):
                    if value_eq(e, p, s):
                        del rem[k]
                        break
                else:
                    ok = False
                    break
            if ok:
                out.append((j, s))
    return out


def match_result(expected: dict[str, Any], predicted: dict[str, Any], *,
                 columns: Sequence[str] | None = None, ordered: bool | None = None,
                 check_row_count: bool = True) -> Match:
    """R1-R5. `columns` restricts the comparison to these expected columns (subset_columns mode)."""
    if "error" in expected:
        if "error" in predicted and predicted["error"].get("sqlstate") == expected["error"].get("sqlstate"):
            return Match(True)
        return Match(False, "expected a permission error / refusal")
    if "error" in predicted:
        return Match(False, f"predicted error {predicted['error']}")
    ecols = list(expected["columns"])
    idx = [ecols.index(c) for c in columns] if columns else list(range(len(ecols)))
    exp_rows = [[r[i] for i in idx] for r in expected["rows"]]
    pred_rows = predicted["rows"]
    want_ordered = expected.get("ordered", False) if ordered is None else ordered
    if check_row_count and len(exp_rows) != len(pred_rows):
        return Match(False, f"row count {len(pred_rows)} != {len(exp_rows)}")
    if not exp_rows:
        return Match(True) if not pred_rows else Match(False, "expected no rows")
    n_pred = len(predicted["columns"]) if predicted.get("columns") else len(pred_rows[0])
    if n_pred < len(idx):
        return Match(False, f"{n_pred} columns, need {len(idx)}")
    if columns is None and n_pred - len(idx) > MAX_EXTRA_COLUMNS:
        return Match(False, f"{n_pred - len(idx)} extra columns (max {MAX_EXTRA_COLUMNS})")
    cands = [_column_candidates(exp_rows, pred_rows, i, n_pred) for i in range(len(idx))]
    if any(not c for c in cands):
        missing = [ecols[idx[i]] for i, c in enumerate(cands) if not c]
        return Match(False, f"no predicted column matches {missing}")
    for combo in itertools.islice(itertools.product(*cands), 5000):
        mapping = [j for j, _ in combo]
        if len(set(mapping)) != len(mapping):
            continue
        if _rows_equal(exp_rows, pred_rows, mapping, [s for _, s in combo], want_ordered):
            return Match(True)
    return Match(False, "values match per column but not row-wise" + (" in order" if want_ordered else ""))


def label_columns(expected: dict[str, Any]) -> list[str]:
    """Columns whose values are not numbers (the 'labels' of a ranking)."""
    cols = expected["columns"]
    return [c for k, c in enumerate(cols)
            if not all(_as_number(r[k]) is not None or r[k] is None for r in expected["rows"])]


def match_with_override(expected: dict[str, Any], predicted: dict[str, Any], override: dict[str, Any] | None) -> Match:
    """Apply the per-item mode from eval/answer_overrides.yaml (None -> plain match_result)."""
    if not override:
        return match_result(expected, predicted)
    mode = override["mode"]
    if mode == "label_ranking":
        return match_result(expected, predicted, columns=label_columns(expected), ordered=True)
    if mode == "subset_columns":
        cols = override["columns"]
        if match_result(expected, predicted, columns=cols):
            return Match(True)
        for alt in override.get("alternatives", []):
            alt_res = {"columns": cols, "rows": alt, "row_count": len(alt), "ordered": expected.get("ordered", False)}
            if match_result(alt_res, predicted):
                return Match(True, "accepted alternative")
        return Match(False, "matches neither the label nor an accepted alternative")
    if mode == "count_and_sample":
        if len(predicted["rows"]) != expected["row_count"]:
            return Match(False, f"row count {len(predicted['rows'])} != {expected['row_count']}")
        key = override.get("key_column", expected["columns"][0])
        k = expected["columns"].index(key)
        want = {_norm_str(r[k]) for r in expected["rows"]}
        pk = _best_key_column(predicted, want)
        sample = [r[pk] for r in predicted["rows"][:SAMPLE_SIZE]] if pk is not None else []
        if pk is None or not all(_norm_str(v) in want for v in sample):
            return Match(False, "sampled keys not all in the expected set")
        return Match(True)
    raise ValueError(f"unknown override mode {mode}")


def _best_key_column(predicted: dict[str, Any], want: set[str]) -> int | None:
    if not predicted["rows"]:
        return None
    best, score = None, 0
    for j in range(len(predicted["rows"][0])):
        s = sum(_norm_str(r[j]) in want for r in predicted["rows"])
        if s > score:
            best, score = j, s
    return best


# --------------------------------------------------------------------------- text answers

NUM_IN_TEXT = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![\w.])-?\d+(?:\.\d+)?")
MAX_TEXT_CELLS = 12


def numbers_in_text(text: str) -> list[float]:
    return [float(m.group(0).replace(",", "")) for m in NUM_IN_TEXT.finditer(text)]


def text_covers_result(expected: dict[str, Any], text: str) -> Match:
    """Every cell of a small expected result appears in the answer text (numbers by R2, strings by R3).
    Larger results must be graded with count_and_sample on the structured result instead."""
    if "error" in expected:
        return Match(False, "expected result is an error; grade the refusal instead")
    cells = [c for r in expected["rows"] for c in r if c is not None]
    if len(cells) > MAX_TEXT_CELLS:
        raise ValueError("result too large for text matching; use count_and_sample")
    nums = numbers_in_text(text)
    low = _norm_str(text)
    for c in cells:
        n = _as_number(c)
        if n is not None and not isinstance(c, bool):
            if not any(num_eq(x, n) for x in nums):
                return Match(False, f"value {c} not stated")
        elif isinstance(c, str) and _as_instant(c) is None and _norm_str(c) not in low:
            return Match(False, f"'{c}' not stated")
    return Match(True)
