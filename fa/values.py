"""Value normalisation and matching, shared by the gate (Tier 1) and the scorer."""
from __future__ import annotations

import math
import re
from typing import Any

_NUM_RE = re.compile(r"^[\s$€£]*([-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?)\s*%?\s*$")


def to_number(x: Any) -> float | None:
    """Return x as a float if it is (or cleanly parses as) a number, else None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return None if (isinstance(x, float) and math.isnan(x)) else float(x)
    if isinstance(x, str):
        m = _NUM_RE.match(x)
        if m:
            try:
                return float(m.group(1).replace(",", ""))
            except ValueError:
                return None
    return None


def values_match(submitted: Any, reference: Any, rel_tol: float = 0.01, abs_tol: float = 0.01) -> bool:
    """Numbers match within 1% relative or 0.01 absolute error; strings match case-insensitively."""
    if submitted is None or reference is None:
        return False
    a, b = to_number(submitted), to_number(reference)
    if a is not None and b is not None:
        return math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol)
    return str(submitted).strip().strip("'\"").casefold() == str(reference).strip().casefold()


def jsonable(v: Any) -> Any:
    """Make a SQLite cell JSON-serialisable and compact."""
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, bytes):
        return v.hex()
    return v
