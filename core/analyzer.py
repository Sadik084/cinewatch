"""Seat-map intelligence: availability analysis, hall-aware seat scoring, near-miss prediction.

Scoring model (0-100) — every seat and every candidate block is judged against the real hall
geometry instead of per-row heuristics:

* Depth (row position): rows are ordered front-to-back exactly like the cinema's own seat map
  (the API returns them in screen-to-back order, row A nearest the screen). The sweet spot sits
  a little behind the middle (55-78% of the hall). Front rows are penalised heavily because the
  screen is uncomfortably close; the very back rows only slightly because they are far away.
* Centering: measured against the whole hall's centre column (the middle of the screen), NOT the
  centre of an individual row's span. Rows can be shifted or shorter than the hall (aisles,
  recliner rows), so row-local centres are wrong.
* Preferences: preferred rows floor the depth score (an explicit user preference beats the
  generic depth rule) and add a bonus; preferred categories add a bonus.
* Aisle access: a small bonus when a member of the block sits next to an aisle gap.
* Wheelchair spaces are never proposed as normal blocks.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

STATUS_CODE = {"Available": 0, "Locked": 1, "Booked": 2, "Blocked": 3}
STATUS_LABEL = {0: "Available", 1: "Locked", 2: "Booked", 3: "Blocked"}

# ---- scoring weights (sum of the un-preferred maxima = 80, +3 with aisle access) --------------
BASE_SCORE = 8
DEPTH_WEIGHT = 38
CENTER_WEIGHT = 34
PREF_ROW_BONUS = 10
PREF_CAT_BONUS = 8
AISLE_BONUS = 3

# ---- geometry thresholds ---------------------------------------------------------------------
# Row depth ratio d = row_index / (row_count - 1): 0 = front row (at the screen), 1 = back row.
SWEET_LOW = 0.55
SWEET_HIGH = 0.78
FRONT_LIMIT = 0.30      # first ~30% of rows are "too close to the screen"
NEAR_FRONT_LIMIT = 0.42  # the next band is "near the front of the hall"
BACK_LIMIT = 0.90       # last ~10% of rows are "far from the screen"
PREF_ROW_DEPTH_FLOOR = 0.85  # preferred rows skip the generic depth penalty

# Horizontal distance ratio r = |col - hall_center| / hall_half_width (0 = dead centre, 1 = edge).
CENTER_EXACT = 0.05     # "hall center" — essentially on the screen's centre line
CENTER_NEAR = 0.26      # "near hall center" — within about a quarter of the hall's half-width
CENTER_SIDE = 0.55      # "side seats"


def now_ms() -> int:
    return int(time.time() * 1000)


def parse_iso_ms(value: Any) -> Optional[int]:
    """Parse an ISO-8601 UTC timestamp (with 'Z' or offset) into epoch milliseconds."""
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return None


# ------------------------------------------------------------------------------ hall geometry
def _hall_frame(rows_all: Dict[str, List[dict]]) -> Tuple[float, float, float]:
    """Return (centre_col, half_width, min_col) of the whole hall's seating grid."""
    cols = [s["column"] for rseats in rows_all.values() for s in rseats
            if isinstance(s.get("column"), (int, float))]
    if not cols:
        return 0.0, 1.0, 0.0
    lo, hi = min(cols), max(cols)
    return (lo + hi) / 2.0, max(1.0, (hi - lo) / 2.0), lo


def _depth_ratio(row_index: int, row_count: int) -> float:
    if row_count <= 1:
        return 0.75
    return max(0.0, min(1.0, row_index / float(row_count - 1)))


def _depth_quality(d: float) -> float:
    """1.0 inside the sweet-spot band, falling off towards the screen and (mildly) the back."""
    if d < SWEET_LOW:
        return max(0.0, min(1.0, (d / SWEET_LOW) ** 1.6))
    if d > SWEET_HIGH:
        t = (d - SWEET_HIGH) / (1.0 - SWEET_HIGH)
        return max(0.0, min(1.0, 1.0 - 0.22 * (t ** 1.5)))
    return 1.0


def _center_ratio(col: float, center: float, half: float) -> float:
    """Distance from the hall's centre column, as a fraction of the hall half-width.

    A half-seat tolerance keeps the exact middle seats/columns at ratio 0 even when the hall's
    centre falls between two column numbers (e.g. 12.5 in a 24-column hall).
    """
    return max(0.0, abs(col - center) - 0.5) / max(0.75, half)


def _center_quality(r: float) -> float:
    return max(0.0, 1.0 - min(1.0, r)) ** 1.35


def _depth_notes(d: float, row: str, preferred: bool) -> Tuple[List[str], List[str]]:
    good: List[str] = []
    warn: List[str] = []
    if preferred:
        # An explicit preferred row overrides the generic depth judgement.
        if d >= SWEET_LOW and d <= SWEET_HIGH:
            good.append(f"sweet-spot row {row}")
        return good, warn
    if d <= FRONT_LIMIT + 1e-9:
        warn.append(f"row {row} is too close to the screen")
    elif d < NEAR_FRONT_LIMIT - 1e-9:
        warn.append(f"row {row} is near the front of the hall")
    elif d >= BACK_LIMIT - 1e-9:
        warn.append(f"row {row} is far from the screen")
    elif SWEET_LOW <= d <= SWEET_HIGH:
        good.append(f"sweet-spot row {row}")
    else:
        good.append(f"good viewing row {row}")
    return good, warn


def _center_notes(r: float) -> Tuple[List[str], List[str]]:
    if r <= CENTER_EXACT:
        return ["hall center"], []
    if r <= CENTER_NEAR:
        return ["near hall center"], []
    if r >= CENTER_SIDE:
        return [], ["side seats — away from center"]
    return [], []


def _row_cols(rows_all: Dict[str, List[dict]]) -> Dict[str, set]:
    return {row: {s.get("column") for s in rseats if isinstance(s.get("column"), (int, float))}
            for row, rseats in rows_all.items()}


def _is_aisle_seat(col: Any, row_cols: set, hall_min: float, hall_max: float) -> bool:
    """True when the seat touches an aisle/gap inside the hall's seating grid."""
    if not isinstance(col, (int, float)):
        return False
    left_gap = (col - 1) >= hall_min and (col - 1) not in row_cols
    right_gap = (col + 1) <= hall_max and (col + 1) not in row_cols
    return left_gap or right_gap


def _row_band_map(av: dict) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for band in av.get("sectionBands") or []:
        if not isinstance(band, dict):
            continue
        name = str(band.get("name") or "").strip()
        for r in band.get("rows") or []:
            r = str(r)
            if name and r not in out:
                out[r] = name
    return out


# ------------------------------------------------------------------------------ scoring units
def _eval_block(seats: List[dict], row: str, row_index: int, row_count: int,
                pref_rows: set, pref_cats: set, ctx: dict, adjacent: bool = True) -> dict:
    """Score a concrete group of seats (same row, or mixed rows for non-adjacent mode)."""
    cols = [s["column"] for s in seats]
    avg_col = sum(cols) / len(cols)
    rows = {str(s.get("row") or row) for s in seats}
    # Depth: for mixed-row groups use the average depth ratio of the chosen seats.
    if len(rows) == 1:
        d = _depth_ratio(row_index, row_count)
    else:
        idxs = [ctx["row_index"].get(str(s.get("row")), 0) for s in seats]
        d = sum(_depth_ratio(i, row_count) for i in idxs) / max(1, len(idxs))
    ratio = _center_ratio(avg_col, ctx["center"], ctx["half"])
    is_pref_row = bool(pref_rows and rows and all(r.upper() in pref_rows for r in rows))
    depth_q = _depth_quality(d)
    if is_pref_row:
        depth_q = max(depth_q, PREF_ROW_DEPTH_FLOOR)
    center_q = _center_quality(ratio)

    score = BASE_SCORE + DEPTH_WEIGHT * depth_q + CENTER_WEIGHT * center_q
    reasons: List[str] = []
    warnings: List[str] = []

    if pref_rows and any(r.upper() in pref_rows for r in rows):
        score += PREF_ROW_BONUS
        reasons.append(f"preferred row {', '.join(sorted(rows))}" if is_pref_row else "preferred row")

    cats = {str(s.get("category", "")).lower() for s in seats}
    cats.discard("")
    matched_cats = sorted(cats & pref_cats) if pref_cats else []
    if matched_cats:
        score += PREF_CAT_BONUS
        reasons.append(f"preferred category ({', '.join(matched_cats)})")

    good, warn = _depth_notes(d, row if len(rows) == 1 else "/".join(sorted(rows)), is_pref_row)
    reasons += good
    warnings += warn
    good, warn = _center_notes(ratio)
    reasons += good
    warnings += warn

    aisle = False
    for s in seats:
        r = str(s.get("row") or row)
        if _is_aisle_seat(s.get("column"), ctx["row_cols"].get(r, set()), ctx["hall_min"], ctx["hall_max"]):
            aisle = True
            break
    if aisle:
        score += AISLE_BONUS
        reasons.append("aisle access")

    if any(s.get("wheelchair") for s in seats):
        warnings.append("wheelchair space")

    if not adjacent:
        reasons.append("not necessarily adjacent")

    score = max(0, min(100, int(round(score))))
    ids = [s["seatId"] for s in seats]
    return {
        "row": row,
        "rowIndex": row_index,
        "seatIds": ids,
        "seats": [{"id": s["seatId"], "row": s.get("row"), "col": s.get("column"),
                   "category": s.get("category", "")} for s in seats],
        "score": score,
        "reasons": reasons,
        "warnings": warnings,
        "signature": ",".join(ids),
    }


def _eval_seat(s: dict, ctx: dict, pref_rows: set, pref_cats: set) -> dict:
    """Per-seat quality (used for tooltips, the open-seat list and non-adjacent selection)."""
    row = str(s.get("row") or "?")
    row_index = ctx["row_index"].get(row, 0)
    row_count = ctx["row_count"]
    col = s.get("column")
    d = _depth_ratio(row_index, row_count)
    ratio = _center_ratio(col, ctx["center"], ctx["half"]) if isinstance(col, (int, float)) else 0.5
    is_pref_row = bool(pref_rows and row.upper() in pref_rows)
    depth_q = _depth_quality(d)
    if is_pref_row:
        depth_q = max(depth_q, PREF_ROW_DEPTH_FLOOR)
    score = BASE_SCORE + DEPTH_WEIGHT * depth_q + CENTER_WEIGHT * _center_quality(ratio)
    reasons: List[str] = []
    warnings: List[str] = []
    if is_pref_row:
        score += PREF_ROW_BONUS
        reasons.append(f"preferred row {row}")
        if SWEET_LOW <= d <= SWEET_HIGH:
            reasons.append(f"sweet-spot row {row}")
    else:
        good, warn = _depth_notes(d, row, False)
        reasons += good
        warnings += warn
    good, warn = _center_notes(ratio)
    reasons += good
    warnings += warn
    cat = str(s.get("category", "")).lower()
    if pref_cats and cat and cat in pref_cats:
        score += PREF_CAT_BONUS
        reasons.append(f"preferred category ({cat})")
    if _is_aisle_seat(col, ctx["row_cols"].get(row, set()), ctx["hall_min"], ctx["hall_max"]):
        score += AISLE_BONUS
        reasons.append("aisle seat")
    if s.get("wheelchair"):
        warnings.append("wheelchair space")
    return {
        "score": max(0, min(100, int(round(score)))),
        "reasons": reasons,
        "warnings": warnings,
    }


def _make_block(seats: List[dict], row: str, pref_rows: set, pref_cats: set,
                ctx: dict, adjacent: bool = True) -> dict:
    return _eval_block(seats, row, ctx["row_index"].get(row, 0), ctx["row_count"],
                       pref_rows, pref_cats, ctx, adjacent=adjacent)


def _select_any_block(avail: List[dict], k: int, pref_rows: set, pref_cats: set,
                      rows_all: Dict[str, List[dict]], ctx: dict) -> Optional[dict]:
    """Non-adjacent mode: pick the k best-scored available seats across all rows."""
    if len(avail) < k:
        return None

    def seat_score(s: dict) -> int:
        return _eval_seat(s, ctx, pref_rows, pref_cats)["score"]

    chosen = sorted(avail, key=lambda s: (-seat_score(s), ctx["row_index"].get(str(s.get("row")), 0),
                                          s.get("column", 0)))[:k]
    chosen.sort(key=lambda s: (ctx["row_index"].get(str(s.get("row")), 0), s.get("column", 0)))
    rows = {str(s.get("row") or "?") for s in chosen}
    if len(rows) == 1:
        row = chosen[0].get("row", "?")
        return _eval_block(chosen, row, ctx["row_index"].get(row, 0), ctx["row_count"],
                           pref_rows, pref_cats, ctx, adjacent=False)
    # Mixed rows: score as the average of the individual seat scores.
    evals = [_eval_seat(s, ctx, pref_rows, pref_cats) for s in chosen]
    score = int(round(sum(e["score"] for e in evals) / len(evals)))
    reasons: List[str] = []
    warnings: List[str] = []
    for e in evals:
        for r in e["reasons"]:
            if r not in reasons:
                reasons.append(r)
        for w in e["warnings"]:
            if w not in warnings:
                warnings.append(w)
    reasons.append("not necessarily adjacent")
    ids = [s["seatId"] for s in chosen]
    return {
        "row": "mixed",
        "rowIndex": None,
        "seatIds": ids,
        "seats": [{"id": s["seatId"], "row": s.get("row"), "col": s.get("column"),
                   "category": s.get("category", "")} for s in chosen],
        "score": max(0, min(100, score)),
        "reasons": reasons,
        "warnings": warnings,
        "signature": ",".join(ids),
    }


# ------------------------------------------------------------------------------ main analysis
def analyze_availability(av: dict, watch, at_ms: Optional[int] = None) -> dict:
    """Analyze a /availability payload against the watch rules.

    Returns a JSON-serialisable dict with counts, grid, candidate blocks, best block,
    near-misses (locks about to expire next to an almost-complete block) and expiring seats.
    """
    at_ms = at_ms if at_ms is not None else now_ms()
    seats = av.get("seats") or []
    k = max(1, int(watch.seats_needed))
    avoid = {r.upper() for r in (watch.avoid_rows or [])}
    pref_rows = {r.upper() for r in (watch.preferred_rows or [])}
    pref_cats = {c.lower() for c in (watch.preferred_categories or [])}
    lookahead_ms = int(watch.expiry_lookahead_seconds) * 1000

    counts = {"available": 0, "locked": 0, "booked": 0, "blocked": 0}
    expiring_soon: set = set()
    rows_all: Dict[str, List[dict]] = {}

    for s in seats:
        st = s.get("status")
        key = {"Available": "available", "Locked": "locked",
               "Booked": "booked", "Blocked": "blocked"}.get(st)
        if key:
            counts[key] += 1
        row = str(s.get("row") or "?")
        rows_all.setdefault(row, []).append(s)
        if st == "Locked":
            until = parse_iso_ms(s.get("lockedUntil"))
            if until is not None and 0 <= until - at_ms <= lookahead_ms:
                expiring_soon.add(s["seatId"])

    # Row order comes from the API's own seat order: the cinema renders rows in this order with
    # row A at the screen. Bands (e.g. a Semi Recliner row between Premium rows) are metadata
    # only and do not reorder the rows.
    row_order: List[str] = list(rows_all.keys())
    for band in av.get("sectionBands") or []:
        if not isinstance(band, dict):
            continue
        for r in band.get("rows") or []:
            r = str(r)
            if r in rows_all and r not in row_order:
                row_order.append(r)
    row_index = {r: i for i, r in enumerate(row_order)}
    center, half, hall_min = _hall_frame(rows_all)
    all_cols = [s["column"] for s in seats if isinstance(s.get("column"), (int, float))]
    hall_max = max(all_cols) if all_cols else hall_min
    ctx = {
        "row_index": row_index,
        "row_count": len(row_order),
        "center": center,
        "half": half,
        "hall_min": hall_min,
        "hall_max": hall_max,
        "row_cols": _row_cols(rows_all),
    }

    # ----- candidate blocks -----------------------------------------------------
    blocks: List[dict] = []
    for row in row_order:
        if row.upper() in avoid:
            continue
        rseats = rows_all[row]
        avail = sorted((s for s in rseats if s.get("status") == "Available"
                        and isinstance(s.get("column"), (int, float))),
                       key=lambda s: s["column"])
        if not avail:
            continue
        if watch.require_adjacent:
            max_gap = max(0, int(watch.max_gap or 0))
            n = len(avail)
            for i in range(0, n - k + 1):
                window = avail[i:i + k]
                if any(s.get("wheelchair") for s in window):
                    continue
                missing = window[-1]["column"] - window[0]["column"] + 1 - k
                if missing <= max_gap:
                    blocks.append(_make_block(window, row, pref_rows, pref_cats, ctx))

    if not watch.require_adjacent:
        all_avail = [s for s in seats if s.get("status") == "Available"
                     and isinstance(s.get("column"), (int, float))
                     and str(s.get("row") or "?").upper() not in avoid
                     and not s.get("wheelchair")]
        blk = _select_any_block(all_avail, k, pref_rows, pref_cats, rows_all, ctx)
        if blk:
            blocks = [blk]

    blocks.sort(key=lambda b: (-b["score"],
                               row_index.get(b["row"], 999) if b["row"] != "mixed" else 999,
                               b["seats"][0]["col"] if b.get("seats") else 0))
    # De-duplicate identical seat sets (can happen when runs overlap windows).
    seen = set()
    uniq_blocks = []
    for b in blocks:
        if b["signature"] in seen:
            continue
        seen.add(b["signature"])
        uniq_blocks.append(b)
    blocks = uniq_blocks[:40]

    # ----- near misses: a lock next to an available run is about to expire -----
    near: List[dict] = []
    if watch.near_miss_enabled and watch.require_adjacent and k >= 2:
        seen_near = set()
        for row in row_order:
            if row.upper() in avoid:
                continue
            rseats = rows_all[row]
            by_col = {s["column"]: s for s in rseats if isinstance(s.get("column"), (int, float))}
            avail = sorted((s for s in rseats if s.get("status") == "Available"
                            and isinstance(s.get("column"), (int, float))
                            and not s.get("wheelchair")),
                           key=lambda s: s["column"])
            span = k - 1
            for i in range(0, len(avail) - span + 1):
                win = avail[i:i + span]
                if win[-1]["column"] - win[0]["column"] + 1 != span:
                    continue
                for side_col in (win[0]["column"] - 1, win[-1]["column"] + 1):
                    nb = by_col.get(side_col)
                    if not nb or nb.get("status") != "Locked" or nb.get("wheelchair"):
                        continue
                    until = parse_iso_ms(nb.get("lockedUntil"))
                    if until is None:
                        continue
                    left = until - at_ms
                    if left < 0 or left > lookahead_ms:
                        continue
                    ids = [s["seatId"] for s in win]
                    sig = ",".join(ids + [nb["seatId"]])
                    if sig in seen_near:
                        continue
                    seen_near.add(sig)
                    # Score the complete block as if the locked seat were already free.
                    candidate = sorted(win + [nb], key=lambda s: s["column"])
                    ev = _make_block(candidate, row, pref_rows, pref_cats, ctx)
                    near.append({
                        "kind": "lock_expiring",
                        "row": row,
                        "seatIds": ids,
                        "lockedSeat": nb["seatId"],
                        "lockedUntil": nb.get("lockedUntil"),
                        "secondsLeft": max(0, int(round(left / 1000.0))),
                        "signature": sig,
                        "score": ev["score"],
                        "reasons": ev["reasons"],
                        "warnings": ev["warnings"],
                    })
        near.sort(key=lambda n: (-n["score"], n["secondsLeft"],
                                 row_index.get(n["row"], 999)))
        near = near[:10]

    # ----- seat grid for the dashboard -----------------------------------------
    band_of = _row_band_map(av)
    grid_rows = []
    for r in row_order:
        rseats = sorted(rows_all[r], key=lambda s: s["column"] if isinstance(s.get("column"), (int, float)) else 0)
        cells = []
        for s in rseats:
            ev = _eval_seat(s, ctx, pref_rows, pref_cats)
            note = ", ".join(ev["reasons"] + [f"⚠ {w}" for w in ev["warnings"]])
            cells.append({
                "id": s.get("seatId") or s.get("label") or "",
                "c": s.get("column"),
                "cat": s.get("category", ""),
                "s": STATUS_CODE.get(s.get("status"), 3),
                "soon": s.get("seatId") in expiring_soon,
                "q": ev["score"],
                "note": note,
            })
        cats = sorted({str(s.get("category", "")) for s in rseats if s.get("category")})
        grid_rows.append({"label": r, "category": "/".join(cats), "band": band_of.get(r, ""), "seats": cells})

    # ----- compact available list, best seats first ------------------------------
    available = []
    for s in seats:
        if s.get("status") != "Available":
            continue
        ev = _eval_seat(s, ctx, pref_rows, pref_cats)
        available.append({
            "id": s.get("seatId"), "row": s.get("row"), "col": s.get("column"),
            "cat": s.get("category", ""), "q": ev["score"],
            "note": ", ".join(ev["reasons"] + [f"⚠ {w}" for w in ev["warnings"]]),
        })
    available.sort(key=lambda x: (-x["q"], row_index.get(str(x["row"]), 999),
                                  x["col"] if isinstance(x["col"], (int, float)) else 0))

    eligible_availability = [s for s in seats if s.get("status") == "Available"
                             and str(s.get("row") or "?").upper() not in avoid]

    best = blocks[0] if blocks else None
    return {
        "updatedAtMs": at_ms,
        "showId": av.get("showId"),
        "totalSeats": av.get("totalSeats", len(seats)),
        "counts": counts,
        "available": available,
        "eligibleAvailable": len(eligible_availability),
        "seatsNeeded": k,
        "blocks": blocks,
        "best": best,
        "qualifying": bool(blocks),
        "nearMisses": near,
        "expiringSoon": sorted(expiring_soon),
        "grid": {
            "minCol": min(all_cols) if all_cols else 0,
            "maxCol": hall_max,
            "cols": (hall_max - min(all_cols) + 1) if all_cols else 0,
            "rows": grid_rows,
            # Rows are already returned in screen-to-back order (row A nearest the screen), so the
            # dashboard must not reverse them. Column order still follows the API orientation flag.
            "reverseRowOrder": False,
            "reverseColumnOrder": bool((av.get("orientation") or {}).get("reverseColumnOrder")),
            "rowOrder": row_order,
        },
        "hall": {
            "centerCol": center,
            "halfWidth": half,
            "minCol": hall_min,
            "maxCol": hall_max,
            "rowCount": len(row_order),
            "sweetRows": [r for r in row_order if SWEET_LOW <= _depth_ratio(row_index[r], len(row_order)) <= SWEET_HIGH],
        },
        "salesWindowOpen": av.get("salesWindowOpen"),
        "onlineSalesOpen": av.get("onlineSalesOpen"),
        "scatteredNote": (bool(eligible_availability and len(eligible_availability) >= k and not blocks)),
    }
