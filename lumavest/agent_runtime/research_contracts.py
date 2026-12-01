"""Research workflow intermediate data contracts.

These shapes sit between workflow nodes and the rules/LLM persona layer.
Numbers inside reports must already carry provenance from the rules/DB layer;
this module only normalizes structure — it never recalculates portfolio facts.
"""

from __future__ import annotations

from typing import Any


VALID_STANCES = frozenset({"BUY", "ADD", "HOLD", "TRIM", "SELL", "WAIT"})
BULLISH = frozenset({"BUY", "ADD"})
BEARISH = frozenset({"SELL", "TRIM"})
NEUTRAL = frozenset({"HOLD", "WAIT"})


def normalize_stance(value: Any, *, default: str = "HOLD") -> str:
    text = str(value or default).upper().strip()
    return text if text in VALID_STANCES else default


def empty_tally() -> dict[str, int]:
    return {"bull": 0, "bear": 0, "neutral": 0}


def stance_bucket(stance: str) -> str:
    stance = normalize_stance(stance)
    if stance in BULLISH:
        return "bull"
    if stance in BEARISH:
        return "bear"
    return "neutral"


def normalize_point(raw: Any) -> dict[str, str] | None:
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    evidence = str(raw.get("evidence") or "").strip()
    return {"text": text[:240], "evidence": evidence[:240]}


def normalize_report(raw: dict[str, Any] | None, *, agent: str = "") -> dict[str, Any]:
    data = dict(raw or {})
    agent_id = str(data.get("agent") or agent or "host")
    points = [p for item in (data.get("points") or []) if (p := normalize_point(item))]
    risks = [str(item).strip()[:160] for item in (data.get("risks") or []) if str(item).strip()]
    key_levels = data.get("keyLevels") if isinstance(data.get("keyLevels"), dict) else {}
    widgets = [w for w in (data.get("widgets") or []) if isinstance(w, dict)]
    return {
        "agent": agent_id,
        "stance": normalize_stance(data.get("stance")),
        "confidence": max(0, min(100, int(data.get("confidence") or 0))),
        "summary": str(data.get("summary") or "").strip()[:240],
        "points": points[:6],
        "risks": risks[:4],
        "keyLevels": {
            "support": key_levels.get("support"),
            "resistance": key_levels.get("resistance"),
        },
        "source": str(data.get("source") or "rules"),
        "widgets": widgets,
    }


def tally_from_reports(reports: list[dict[str, Any]]) -> dict[str, int]:
    tally = empty_tally()
    for report in reports:
        if str(report.get("agent") or "") in {"host", "evidence"}:
            continue
        tally[stance_bucket(str(report.get("stance") or "HOLD"))] += 1
    return tally


def divergence_from_reports(reports: list[dict[str, Any]], *, baseline: float = 10.0) -> float:
    """Heuristic disagreement score from persona stances (0-100)."""
    usable = [
        report for report in reports
        if str(report.get("agent") or "") not in {"host", "evidence"}
    ]
    if len(usable) < 2:
        return float(baseline)
    buckets: dict[str, list[int]] = {"bull": [], "bear": [], "neutral": []}
    for report in usable:
        buckets[stance_bucket(str(report.get("stance") or "HOLD"))].append(
            int(report.get("confidence") or 0)
        )
    if buckets["bull"] and buckets["bear"]:
        gap = abs(
            (sum(buckets["bull"]) / len(buckets["bull"]))
            - (sum(buckets["bear"]) / len(buckets["bear"]))
        )
        conflict = 25.0 + min(40.0, 12.0 * min(len(buckets["bull"]), len(buckets["bear"]))) + gap * 0.3
        return round(min(100.0, conflict), 1)
    if buckets["bull"] or buckets["bear"]:
        return round(min(100.0, max(baseline, 18.0)), 1)
    return float(baseline)


def normalize_analyst_results(raw: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(raw or {})
    reports = [
        normalize_report(item)
        for item in (data.get("reports") or [])
        if isinstance(item, dict)
    ]
    verdict = data.get("verdict")
    if not isinstance(verdict, dict):
        verdict = {
            "verdict": normalize_stance(data.get("stance") or data.get("verdict"), default="HOLD"),
            "confidence": int(data.get("confidence") or 0),
            "divergenceScore": float(data.get("divergenceScore") or 0),
            "tally": data.get("tally") or empty_tally(),
            "veto": data.get("veto"),
            "summary": str(data.get("summary") or ""),
            "actions": list(data.get("actions") or []),
        }
    else:
        verdict = {
            "verdict": normalize_stance(verdict.get("verdict"), default="HOLD"),
            "confidence": int(verdict.get("confidence") or 0),
            "divergenceScore": float(verdict.get("divergenceScore") or 0),
            "tally": dict(verdict.get("tally") or empty_tally()),
            "veto": verdict.get("veto"),
            "summary": str(verdict.get("summary") or ""),
            "actions": list(verdict.get("actions") or []),
        }
    if reports and not verdict.get("tally"):
        verdict["tally"] = tally_from_reports(reports)
    metrics = data.get("metrics") if isinstance(data.get("metrics"), dict) else {}
    widgets = [w for w in (data.get("widgets") or []) if isinstance(w, dict)]
    llm = data.get("llm", False)
    return {
        "llm": llm,
        "market": str(data.get("market") or ""),
        "query": str(data.get("query") or ""),
        "intent": str(data.get("intent") or ""),
        "userPreferences": list(data.get("userPreferences") or []),
        "metrics": metrics,
        "reports": reports,
        "verdict": verdict,
        "divergenceScore": float(
            data.get("divergenceScore")
            or verdict.get("divergenceScore")
            or divergence_from_reports(reports)
        ),
        "tally": dict(data.get("tally") or verdict.get("tally") or empty_tally()),
        "gridRecipe": str(data.get("gridRecipe") or "research-board"),
        "widgets": widgets,
        # Keep legacy top-level stance for older synthesizer tests.
        "stance": verdict.get("verdict"),
        "confidence": verdict.get("confidence"),
        "summary": verdict.get("summary"),
        "veto": verdict.get("veto"),
        "actions": list(verdict.get("actions") or []),
    }


__all__ = [
    "BULLISH", "BEARISH", "NEUTRAL", "VALID_STANCES",
    "divergence_from_reports", "empty_tally", "normalize_analyst_results",
    "normalize_report", "normalize_stance", "stance_bucket", "tally_from_reports",
]
