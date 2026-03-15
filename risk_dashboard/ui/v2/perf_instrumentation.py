"""
V2 rerun instrumentation + query trace (call counts, elapsed ms per path).

V2_PERF_INSTRUMENT=0 — disable marks/blocks.
V2_PERF_DIAGNOSIS=1 — log query_trace_summary + optional expander (default expander unchanged).

Query trace: call record_query(name, ms, rows) from storage/journal without importing streamlit.
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import defaultdict
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

logger = logging.getLogger(__name__)

_ENABLED = os.environ.get("V2_PERF_INSTRUMENT", "1") not in ("0", "false", "no")
_DIAGNOSIS = os.environ.get("V2_PERF_DIAGNOSIS", "1") not in ("0", "false", "no")
_SCRIPT_START: float = 0.0
_MARKERS: List[Dict[str, Any]] = []
_TRACE_CALLS: List[Dict[str, Any]] = []


def script_start() -> None:
    global _SCRIPT_START, _MARKERS, _TRACE_CALLS
    _SCRIPT_START = time.perf_counter()
    _MARKERS = []
    _TRACE_CALLS = []


def record_query(name: str, elapsed_ms: float, row_count: Optional[int] = None) -> None:
    if not _ENABLED and not _DIAGNOSIS:
        return
    _TRACE_CALLS.append({"name": name, "ms": round(elapsed_ms, 3), "rows": row_count})
    logger.info("V2_QUERY %s %.2fms rows=%s", name, elapsed_ms, row_count)


def finalize_query_trace(st_session: Optional[Any] = None) -> Dict[str, Any]:
    """Aggregate by name: calls, total_ms, max_ms."""
    by: Dict[str, Dict[str, Any]] = defaultdict(
        lambda: {"calls": 0, "total_ms": 0.0, "max_ms": 0.0, "rows_last": None}
    )
    for e in _TRACE_CALLS:
        n = e["name"]
        ms = float(e["ms"])
        by[n]["calls"] += 1
        by[n]["total_ms"] += ms
        by[n]["max_ms"] = max(by[n]["max_ms"], ms)
        if e.get("rows") is not None:
            by[n]["rows_last"] = e["rows"]
    out = dict(by)
    if st_session is not None:
        st_session.session_state.setdefault("v2_perf_report", {})["query_trace_summary"] = out
        # Top slowest single calls this rerun
        slow = sorted(_TRACE_CALLS, key=lambda x: -x["ms"])[:15]
        st_session.session_state["v2_perf_report"]["query_trace_slowest_15"] = slow
    logger.info("V2_QUERY_TRACE_SUMMARY\n%s", json.dumps(out, indent=2))
    return out


def mark(label: str, st_session: Optional[Any] = None) -> None:
    if not _ENABLED:
        return
    elapsed = time.perf_counter() - _SCRIPT_START
    row = {"at_s": round(elapsed, 4), "label": label}
    _MARKERS.append(row)
    logger.info("V2_INSTRUMENT %6.3fs  %s", elapsed, label)
    if st_session is not None:
        r = st_session.session_state.setdefault("v2_perf_report", {})
        r[f"instr_{len(_MARKERS)}_{label[:48]}"] = round(elapsed, 4)


def mark_duration(label: str, seconds: float, st_session: Optional[Any] = None) -> None:
    if not _ENABLED:
        return
    logger.info("V2_INSTRUMENT_BLOCK %6.3fs  %s", seconds, label)
    if st_session is not None:
        st_session.session_state.setdefault("v2_perf_report", {})[
            f"block_{label[:40]}"
        ] = round(seconds, 4)


@contextmanager
def timed_block(label: str, st_session: Optional[Any] = None) -> Iterator[None]:
    t0 = time.perf_counter()
    try:
        yield
    finally:
        mark_duration(label, time.perf_counter() - t0, st_session)


def total_rerun_s() -> float:
    return time.perf_counter() - _SCRIPT_START if _SCRIPT_START else 0.0
