"""Auditable reading input facts and a final date-specificity guard."""
from __future__ import annotations

import json
import re
from datetime import date
from .interpretation_contract import InterpretationContract


_DATE = re.compile(r'(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]|(\d{4})[-/](\d{1,2})[-/](\d{1,2})')


def _dates(text: str, year: int) -> list[date]:
    values = []
    for match in _DATE.finditer(text):
        y, m, d, iy, im, iday = match.groups()
        try:
            values.append(date(int(iy or y or year), int(im or m), int(iday or d)))
        except ValueError:
            return []
    for match in re.finditer(r'(?:(\d{4})年)?(\d{1,2})月\d{1,2}[日号]?\s*(?:至|到|[-—~～])\s*(?:(\d{1,2})月)?(\d{1,2})[日号]', text):
        y, month, end_month, day = match.groups()
        try:
            start_month = int(month)
            final_month = int(end_month or month)
            final_year = int(y or year) + (1 if final_month < start_month else 0)
            values.append(date(final_year, final_month, int(day)))
        except ValueError:
            return []
    return values


def chart_fact_text(chart: dict | None, snapshot: dict | None) -> str:
    """Only successful calculation outputs, never the user's hypothetical text."""
    sections = []
    if isinstance(chart, dict) and chart.get('ok') and chart.get('preview'):
        sections.append('八字计算结果：\n' + str(chart['preview']))
        analysis = chart.get('reasoning') or {}
        if analysis.get('facts'):
            sections.append('八字通根透藏与目标岁运计算：\n' + json.dumps({
                'facts': analysis['facts'], 'timing': analysis.get('timing', {})
            }, ensure_ascii=False))
    for name, result in ((snapshot or {}).get('tools') or {}).items():
        if not isinstance(result, dict) or not result.get('ok'):
            continue
        summary = result.get('summary')
        if summary:
            sections.append(f'{name}计算结果：\n' + json.dumps(summary, ensure_ascii=False))
    return '\n\n'.join(sections)


def snapshot_context_text(snapshot: dict) -> str:
    from .divination_snapshot import format_snapshot_for_prompt
    context = json.loads(format_snapshot_for_prompt(snapshot))
    # Computed data is supplied once in chart_facts; keep coverage, failures,
    # target dates and baseline conflicts here without duplicating daily charts.
    for result in context.get('tools', {}).values():
        result.pop('summary', None)
    return json.dumps(context, ensure_ascii=False)


def enforce_timing_boundary(reply: str, snapshot: dict | None, book_evidence: dict) -> tuple[str, dict]:
    """Data completeness permits inspection, not automatic proof of an event date.

    Date-specific forecasts need at least an auditable current-chart application;
    weekly/incomplete scans cannot be promoted by a well-formed citation alone.
    Preserve factual dates and explicit statements that reject exact predictions.
    """
    complete = bool((((snapshot or {}).get('coverage') or {}).get('timing') or {}).get('precise_window_supported'))
    application = bool(book_evidence.get('passed') and book_evidence.get('application_checked'))
    scope = ((snapshot or {}).get('temporal_scope') or {}).get('forecast') or {}
    try:
        start, end = date.fromisoformat(scope['start_date']), date.fromisoformat(scope['end_date'])
    except (KeyError, TypeError, ValueError):
        start = end = None
    year = start.year if start else date.today().year
    mappings = book_evidence.get('claim_mappings') or []
    unsupported = []
    kept = []
    for sentence in re.split(r'(?<=[。！？!?\n])', reply):
        dated = bool(_DATE.search(sentence))
        dates = _dates(sentence, year)
        forecast = bool(re.search(r'窗口|将会|有望|可能|必遇|必定|会遇|相遇|脱单|升职|结婚|适合', sentence))
        rejection = bool(re.search(r'不能|无法|不代表|不等于|没有证据|不应|不保证|尚不能', sentence))
        historical = bool(re.search(r'已确认|已经|曾经|出生|历史记录|当时|那年|回顾|你提到|你说过', sentence) or (dates and all(day < date.today() for day in dates))) and not re.search(r'将会|预计|有望|可能|窗口', sentence)
        related = [mapping for mapping in mappings if mapping.get('claim') and
                   InterpretationContract.visible_claim(mapping['claim']) in InterpretationContract.visible_claim(sentence)]
        own_application = any(
            re.search(r'应期|流日|行运|窗口|日期|相位', str(mapping.get('application') or ''))
            and dates and all(day in _dates(str(mapping.get('chart_basis') or ''), year) for day in dates)
            for mapping in related
        )
        allowed = bool(complete and application and start and end and dates and all(start <= day <= end for day in dates) and own_application)
        if dated and forecast and not rejection and not historical and not allowed:
            unsupported.append('unsupported_day_window')
            continue
        kept.append(sentence)
    if unsupported:
        remaining = ''.join(kept)
        surviving = [mapping for mapping in mappings if mapping.get('claim') and
                     InterpretationContract.visible_claim(mapping['claim']) in InterpretationContract.visible_claim(remaining)]
        if not surviving and application:
            # Preserve a truthful use of the retrieved passage, not a stale
            # attribution to a date claim we just withheld.
            for mapping in mappings:
                quote, basis = str(mapping.get('quote') or ''), str(mapping.get('chart_basis') or '')
                if not quote or not basis:
                    continue
                explanation = str(mapping.get('application') or '')
                if _DATE.search(explanation) or re.search(r'必然|必定|一定', explanation):
                    explanation = '仅作条件参照，不能据此确认具体事件日期。'
                note = f'书证适用范围（非应期结论）：[{mapping.get("evidence_id", "")}] 原文“{quote[:120]}”；当前盘面“{basis[:120]}”。{explanation} 盘面日期仅标识计算资料，不能据此确认事件发生日期。'
                kept.append('\n' + note)
                surviving.append({**mapping, 'claim': note, 'source': 'backend_scope_note'})
                break
        book_evidence['claim_mappings'] = surviving
        ids = list(dict.fromkeys(item['evidence_id'] for item in surviving if item.get('evidence_id')))
        book_evidence['used_evidence_ids'] = ids
        book_evidence['passages'] = [item for item in book_evidence.get('passages', []) if item.get('id') in ids]
        book_evidence['passed'] = bool(ids)
        if not ids:
            book_evidence['status'] = 'formal_generation_unverified'
    return ''.join(kept).strip(), {'daily_data_complete': complete, 'application_checked': application, 'withheld_claims': len(unsupported), 'warning_codes': sorted(set(unsupported))}
