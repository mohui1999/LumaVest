"""Evidence gate helpers: provenance check + fabricated-number scrubbing.

Portfolio facts must come from metrics/DB fields. LLM prose that invents
precise market_value / pnl / weight figures is marked unverified and scrubbed.
"""

from __future__ import annotations

import re
from typing import Any

from .research_contracts import normalize_report

_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_/])"
    r"(-?\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:\s*%|%)?"
)

# Field / source tokens that count as provenance even without an exact number match.
_TRUSTED_MARKERS = (
    "sqlite:holdings",
    "source=",
    "totalmarketvalue",
    "totalpnl",
    "top3pct",
    "top1pct",
    "weightpct",
    "marketvalue",
    "avgcost",
    "currentprice",
    "pnlpct",
    "positions",
    "market.chart",
    "unavailable",
    "数据不足",
    "待核验",
)


def _num(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        if isinstance(value, str) and value.endswith("%"):
            return float(value.rstrip("%").replace(",", "").strip())
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _add_allowed(allowed: set[str], value: Any) -> None:
    number = _num(value)
    if number is None:
        return
    # Multiple string forms so "1000", "1000.0", "1,000" can match.
    allowed.add(f"{number:.4f}".rstrip("0").rstrip(".") or "0")
    allowed.add(str(int(number)) if float(number).is_integer() else str(number))
    allowed.add(f"{number:.2f}")
    if abs(number) <= 1000:
        allowed.add(f"{number:.1f}")


def allowed_numbers_from_metrics(metrics: dict[str, Any] | None) -> set[str]:
    """Collect numeric literals that are safe to quote from local metrics."""
    allowed: set[str] = {"0", "0.0", "100"}
    data = metrics or {}
    for key in (
        "totalMarketValue", "totalPnl", "positions", "top1Pct", "top3Pct",
        "winners", "losers",
    ):
        _add_allowed(allowed, data.get(key))
    for row in data.get("rows") or []:
        if not isinstance(row, dict):
            continue
        for key in (
            "qty", "avgCost", "currentPrice", "marketValue", "pnl", "pnlPct", "weightPct",
            "avg_cost", "price", "market_value", "pnl_pct",
        ):
            _add_allowed(allowed, row.get(key))
    return allowed


def _extract_numbers(text: str) -> list[str]:
    found: list[str] = []
    for match in _NUMBER_RE.finditer(text or ""):
        token = match.group(1).replace(",", "")
        found.append(token)
    return found


def _is_allowed_number(token: str, allowed: set[str]) -> bool:
    number = _num(token)
    if number is None:
        return True
    forms = {
        f"{number:.4f}".rstrip("0").rstrip(".") or "0",
        str(int(number)) if float(number).is_integer() else str(number),
        f"{number:.2f}",
        f"{number:.1f}",
        token,
    }
    if forms & allowed:
        return True
    # Near-match only for non-integers (rounding noise). Integers must match exactly.
    if float(number).is_integer():
        return False
    for item in allowed:
        other = _num(item)
        if other is None:
            continue
        if abs(other - number) <= max(0.05, abs(other) * 0.001):
            return True
    return False


def _has_trusted_marker(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _TRUSTED_MARKERS)


def scrub_text_numbers(text: str, allowed: set[str]) -> tuple[str, list[str]]:
    """Replace disallowed numeric literals with a unavailable marker."""
    removed: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        token = match.group(1).replace(",", "")
        suffix = match.group(0)[len(match.group(1)):]
        if _is_allowed_number(token, allowed):
            return match.group(0)
        removed.append(token + suffix.strip())
        return "[数据不可用]"

    cleaned = _NUMBER_RE.sub(_replace, text or "")
    return cleaned, removed


def audit_point(
    point: dict[str, Any],
    allowed: set[str],
) -> dict[str, Any]:
    """Classify one argument point and scrub fabricated numbers."""
    text = str(point.get("text") or "")
    evidence = str(point.get("evidence") or "")
    blob = f"{text} {evidence}"
    numbers = _extract_numbers(blob)
    trusted = _has_trusted_marker(blob) or not numbers
    bad = [n for n in numbers if not _is_allowed_number(n, allowed)]
    verified = trusted and not bad
    if not evidence.strip():
        verified = False
    clean_text, removed_text = scrub_text_numbers(text, allowed)
    clean_evidence, removed_ev = scrub_text_numbers(evidence, allowed)
    status = "verified" if verified and not (removed_text or removed_ev) else (
        "scrubbed" if (removed_text or removed_ev) else "unverified"
    )
    return {
        "text": clean_text[:240],
        "evidence": clean_evidence[:240],
        "status": status,
        "removedNumbers": [*removed_text, *removed_ev][:8],
    }


def guard_reports(
    reports: list[dict[str, Any]] | None,
    metrics: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Audit all persona points; return cleaned reports, evidence items, summary."""
    allowed = allowed_numbers_from_metrics(metrics)
    cleaned_reports: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    verified = 0
    unverified = 0
    scrubbed = 0

    source = "sqlite:holdings"
    fetched = ""
    metrics = metrics or {}
    if metrics:
        items.append({
            "label": "组合总市值",
            "value": metrics.get("totalMarketValue"),
            "source": source,
            "fetchedAt": fetched,
            "status": "verified",
        })
        items.append({
            "label": "前三集中度",
            "value": f"{metrics.get('top3Pct', 0)}%",
            "source": source,
            "fetchedAt": fetched,
            "status": "verified",
        })

    for raw in reports or []:
        report = normalize_report(raw if isinstance(raw, dict) else {})
        points_out: list[dict[str, Any]] = []
        for point in report.get("points") or []:
            audited = audit_point(point, allowed)
            points_out.append({
                "text": audited["text"],
                "evidence": audited["evidence"],
                "status": audited["status"],
            })
            if audited["status"] == "verified":
                verified += 1
            elif audited["status"] == "scrubbed":
                scrubbed += 1
            else:
                unverified += 1
            items.append({
                "label": audited["text"],
                "value": None,
                "source": audited["evidence"] or "missing-evidence",
                "fetchedAt": fetched,
                "agent": report.get("agent"),
                "status": audited["status"],
                "removedNumbers": audited.get("removedNumbers") or [],
            })
        # Soft-penalize confidence when arguments were scrubbed/unverified.
        penalty = sum(1 for p in points_out if p.get("status") != "verified") * 5
        confidence = max(0, int(report.get("confidence") or 0) - penalty)
        cleaned_reports.append({
            **report,
            "points": points_out,
            "confidence": confidence,
            "evidenceStatus": {
                "verified": sum(1 for p in points_out if p["status"] == "verified"),
                "unverified": sum(1 for p in points_out if p["status"] == "unverified"),
                "scrubbed": sum(1 for p in points_out if p["status"] == "scrubbed"),
            },
        })

    summary = {
        "verified": verified,
        "unverified": unverified,
        "scrubbed": scrubbed,
        "allowedCount": len(allowed),
    }
    return cleaned_reports, items[:60], summary


__all__ = [
    "allowed_numbers_from_metrics",
    "audit_point",
    "guard_reports",
    "scrub_text_numbers",
]
