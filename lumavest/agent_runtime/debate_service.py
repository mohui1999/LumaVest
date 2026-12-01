"""Bull/bear debate rounds for the research workflow.

LLM rounds are optional. Over-budget or failed calls fall back to the
persona report points already produced by fanout. Early-stop / extend use
``config.debate`` thresholds; fabricated numbers are left to evidence_guard.
"""

from __future__ import annotations

import json
from typing import Any

from lumavest import config as cfg_mod
from lumavest.orchestrator.prompts import debate_prompt, judge_prompt

from .llm_persona import gateway_usable
from .research_contracts import normalize_point, normalize_stance


def _format_reports(reports: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for report in reports:
        agent = report.get("agent") or "?"
        stance = report.get("stance") or "HOLD"
        summary = report.get("summary") or ""
        lines.append(f"- {agent}: {stance} · {summary}")
        for point in report.get("points") or []:
            evidence = point.get("evidence") or ""
            lines.append(f"  · {point.get('text')}" + (f"（{evidence}）" if evidence else ""))
    return "\n".join(lines) if lines else "（暂无分析师报告）"


def _format_speech(points: list[dict[str, Any]], rebuttals: list[str] | None = None) -> str:
    chunks = [str(p.get("text") or "") for p in points if p.get("text")]
    for item in rebuttals or []:
        if str(item).strip():
            chunks.append(f"反驳：{item}")
    return "\n".join(chunks) if chunks else "（无陈述）"


def _points_from_report(report: dict[str, Any] | None, *, fallback: str) -> list[dict[str, str]]:
    points = [
        p for item in ((report or {}).get("points") or [])
        if (p := normalize_point(item))
    ]
    if points:
        return points
    summary = str((report or {}).get("summary") or fallback).strip()
    return [{"text": summary[:240], "evidence": ""}] if summary else []


def _speech_from_llm(
    gateway: Any,
    *,
    side: str,
    query: str,
    reports_text: str,
    opponent: str,
    round_no: int,
    lang: str,
) -> dict[str, Any] | None:
    if not gateway_usable(gateway):
        return None
    try:
        prompt = debate_prompt(side, query, reports_text, opponent, round_no, lang)
        raw = gateway.chat_json([{"role": "user", "content": prompt}], deep=False)
        if not isinstance(raw, dict):
            return None
        points = [
            p for item in (raw.get("points") or [])
            if (p := normalize_point(item))
        ]
        rebuttals = [str(item).strip()[:160] for item in (raw.get("rebuttals") or []) if str(item).strip()]
        if not points and not rebuttals:
            return None
        return {
            "points": points[:4],
            "rebuttals": rebuttals[:4],
            "stance": normalize_stance(raw.get("stance")),
            "source": "llm",
        }
    except Exception:  # noqa: BLE001
        return None


def _judge_divergence(
    gateway: Any,
    *,
    query: str,
    history: str,
    lang: str,
    baseline: float,
) -> tuple[float, str]:
    if not gateway_usable(gateway):
        return baseline, ""
    try:
        raw = gateway.chat_json(
            [{"role": "user", "content": judge_prompt(query, history, lang)}],
            deep=False,
        )
        if not isinstance(raw, dict):
            return baseline, ""
        score = float(raw.get("divergenceScore") or baseline)
        note = str(raw.get("rationale") or "").strip()[:160]
        return max(0.0, min(100.0, score)), note
    except Exception:  # noqa: BLE001
        return baseline, ""


def run_debate(
    *,
    gateway: Any = None,
    query: str = "",
    reports: list[dict[str, Any]] | None = None,
    baseline_divergence: float = 40.0,
    lang: str | None = None,
    max_rounds: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], float, str]:
    """Run 1..N debate rounds.

    Returns ``(round_payloads, event_payloads, final_divergence, source)``.
    """
    cfg = cfg_mod.load()
    language = lang or cfg.output_language
    rounds_cap = max(1, min(3, int(max_rounds or cfg.debate.max_rounds)))
    early_stop = float(cfg.debate.early_stop_score)
    extend_at = float(cfg.debate.extend_threshold)

    report_list = [r for r in (reports or []) if isinstance(r, dict)]
    bull_report = next((r for r in report_list if r.get("agent") == "bull"), None)
    bear_report = next((r for r in report_list if r.get("agent") == "bear"), None)
    reports_text = _format_reports(report_list)

    use_llm = gateway_usable(gateway)
    source = "llm" if use_llm else "rules"
    divergence = float(baseline_divergence)
    host_note = ""
    history_chunks: list[str] = []
    round_payloads: list[dict[str, Any]] = []

    bull_last = ""
    bear_last = ""

    for round_no in range(1, rounds_cap + 1):
        bull_speech = _speech_from_llm(
            gateway,
            side="bull",
            query=query,
            reports_text=reports_text,
            opponent=bear_last,
            round_no=round_no,
            lang=language,
        )
        if bull_speech is None:
            bull_points = _points_from_report(bull_report, fallback="多头陈述")
            bull_speech = {
                "points": bull_points,
                "rebuttals": [],
                "stance": normalize_stance((bull_report or {}).get("stance"), default="ADD"),
                "source": "rules",
            }
        bull_last = _format_speech(bull_speech["points"], bull_speech.get("rebuttals"))

        bear_speech = _speech_from_llm(
            gateway,
            side="bear",
            query=query,
            reports_text=reports_text,
            opponent=bull_last,
            round_no=round_no,
            lang=language,
        )
        if bear_speech is None:
            bear_points = _points_from_report(bear_report, fallback="空头陈述")
            bear_speech = {
                "points": bear_points,
                "rebuttals": [],
                "stance": normalize_stance((bear_report or {}).get("stance"), default="TRIM"),
                "source": "rules",
            }
        bear_last = _format_speech(bear_speech["points"], bear_speech.get("rebuttals"))

        if bull_speech.get("source") == "rules" or bear_speech.get("source") == "rules":
            if source == "llm":
                source = "partial"
            elif not use_llm:
                source = "rules"

        history_chunks.append(
            f"第{round_no}轮\n多头({bull_speech.get('stance')}): {bull_last}\n"
            f"空头({bear_speech.get('stance')}): {bear_last}"
        )
        judged_score, judged_note = _judge_divergence(
            gateway,
            query=query,
            history="\n\n".join(history_chunks),
            lang=language,
            baseline=divergence,
        )
        if judged_note:
            host_note = judged_note
            divergence = judged_score
        else:
            host_note = (
                f"分歧度 {divergence}，多头 {bull_speech.get('stance')} / "
                f"空头 {bear_speech.get('stance')}。"
            )

        payload = {
            "round": round_no,
            "reason": "analyst divergence exceeded gate",
            "bull": bull_speech.get("points") or [],
            "bear": bear_speech.get("points") or [],
            "bullRebuttals": bull_speech.get("rebuttals") or [],
            "bearRebuttals": bear_speech.get("rebuttals") or [],
            "bullStance": bull_speech.get("stance"),
            "bearStance": bear_speech.get("stance"),
            "hostNote": host_note,
            "divergenceScore": divergence,
            "source": source if bull_speech.get("source") == bear_speech.get("source") == "llm" else (
                "partial" if use_llm else "rules"
            ),
        }
        round_payloads.append(payload)

        # Only one rules-backed round unless LLM is alive to actually argue further.
        if not use_llm:
            break
        if divergence < early_stop:
            break
        if round_no < rounds_cap and divergence < extend_at:
            break

    return round_payloads, list(round_payloads), divergence, source


def debate_history_json(rounds: list[dict[str, Any]]) -> str:
    """Compact history blob for optional downstream synthesizer prompts."""
    try:
        return json.dumps(rounds, ensure_ascii=False)[:4000]
    except (TypeError, ValueError):
        return ""


__all__ = ["debate_history_json", "run_debate"]
