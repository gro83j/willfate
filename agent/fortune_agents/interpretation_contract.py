from __future__ import annotations

import json
import re
import unicodedata
from .book_relevance import excluded_personal_book


CONTRACT_SECTIONS = ("结论", "依据", "行动")


class InterpretationContract:
    """Keep destiny readings traceable without turning normal chat into a form."""

    @staticmethod
    def visible_claim(text: str) -> str:
        """Ignore presentation whitespace/emphasis, never paraphrase meaning."""
        return re.sub(r'\s+', '', re.sub(r'\*\*|__|`', '', str(text or '')))

    @staticmethod
    def reading_output_schema() -> dict:
        def obj(properties, *, nullable=False):
            return {'type': ['object', 'null'] if nullable else 'object',
                    'properties': properties, 'required': list(properties), 'additionalProperties': False}
        text = {'type': 'string'}
        use = obj({key: text for key in ('evidence_id', 'claim', 'quote', 'chart_basis', 'application')})
        meaning = obj({
            'understanding': text,
            'direction': obj({'text': text, 'user_basis': text}, nullable=True),
            'agency': text, 'connection': text,
            'action': obj({'text': text, 'serves': text, 'why': text}, nullable=True),
            'prediction_correction': text,
        }, nullable=True)
        return obj({'reply': text, 'uses': {'type': 'array', 'items': use}, 'meaning_support': meaning})

    @staticmethod
    def evidence_mapping_schema() -> dict:
        schema = InterpretationContract.reading_output_schema()
        return {'type': 'object', 'properties': {'uses': schema['properties']['uses']},
                'required': ['uses'], 'additionalProperties': False}

    @staticmethod
    def decode_evidence_mapping_output(output: str, draft: str) -> str:
        """Only attach mappings to an immutable draft; never accept new prose."""
        def unique_keys(pairs):
            data = {}
            for key, value in pairs:
                if key in data:
                    raise ValueError('duplicate key')
                data[key] = value
            return data

        try:
            raw = str(output or '').strip()
            fence = re.fullmatch(r'```(?:json)?[ \t]*\r?\n(.*?)\r?\n```', raw, re.S)
            data = json.loads(fence.group(1) if fence else raw, object_pairs_hook=unique_keys)
            if not isinstance(data, dict) or set(data) != {'uses'} or not isinstance(data['uses'], list):
                raise ValueError('invalid mapping envelope')
            for item in data['uses']:
                if not isinstance(item, dict) or set(item) != {'evidence_id', 'claim', 'quote', 'chart_basis', 'application'}:
                    raise ValueError('invalid mapping fields')
                if not all(isinstance(value, str) for value in item.values()):
                    raise ValueError('invalid mapping types')
            body = InterpretationContract.strip_evidence_usage(draft)
            if not body or 'EVIDENCE_USAGE_JSON' in body:
                raise ValueError('draft is not unambiguous prose')
            existing = InterpretationContract._evidence_payload(draft)
            if existing and isinstance(existing[0].get('meaning_support'), dict):
                data['meaning_support'] = existing[0]['meaning_support']
        except (TypeError, ValueError, RecursionError) as exc:
            raise RuntimeError('generation_output_invalid: evidence mapping response could not be decoded') from exc
        return body + '\nEVIDENCE_USAGE_JSON: ' + json.dumps(data, ensure_ascii=False)

    @staticmethod
    def decode_reading_output(output: str) -> str:
        """Adapt the CLI envelope to the existing, provider-independent contract."""
        try:
            data = json.loads(output)
            if not isinstance(data, dict) or not isinstance(data.get('reply'), str) or not data['reply'].strip():
                raise ValueError('missing reply')
            uses = data.get('uses')
            if not isinstance(uses, list) or any(not isinstance(item, dict) or any(
                not isinstance(item.get(key), str)
                for key in ('evidence_id', 'claim', 'quote', 'chart_basis', 'application')
            ) for item in uses):
                raise ValueError('invalid uses')
            if 'EVIDENCE_USAGE_JSON' in data['reply']:
                raise ValueError('ambiguous embedded metadata')
            meaning = data.get('meaning_support')
            if meaning is not None and not isinstance(meaning, dict):
                raise ValueError('invalid meaning mapping')
        except (ValueError, TypeError) as exc:
            # Never return raw malformed JSON as a user-visible reading.
            raise RuntimeError('generation_output_invalid: structured reading response could not be decoded') from exc
        payload = {'uses': uses}
        if meaning is not None:
            payload['meaning_support'] = meaning
        return data['reply'].strip() + '\nEVIDENCE_USAGE_JSON: ' + json.dumps(payload, ensure_ascii=False)

    @staticmethod
    def normalize_evidence_output(reply: str, references: list[dict], chart_facts: str | None) -> tuple[str, list[str]]:
        """Repair presentation only; never infer, shorten, or discard evidence."""
        original = str(reply or '')
        text = original.strip()
        changes: list[str] = []

        def unique_keys(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError('ambiguous duplicate key')
                result[key] = value
            return result

        decoder = json.JSONDecoder(object_pairs_hook=unique_keys)
        envelope = re.fullmatch(r'```(?:json)?[ \t]*\r?\n(.*?)\r?\n```', text, re.S)
        raw = envelope.group(1) if envelope else text
        if raw.startswith('{'):
            try:
                data = decoder.decode(raw)
                text = InterpretationContract.decode_reading_output(json.dumps(data, ensure_ascii=False))
                changes.append('structured_envelope')
            except (ValueError, TypeError, RuntimeError):
                return original, []

        markers = list(re.finditer(
            r'(?m)^[ \t]*(?:\*\*)?EVIDENCE_USAGE_JSON(?:\*\*)?[ \t]*[:：](?:\*\*)?[ \t]*', text
        ))
        if len(markers) != 1:
            return original, []
        marker = markers[0]
        start, offset = marker.start(), marker.end()
        prefix = re.match(r'\s*(?:```(?:json)?[ \t]*\r?\n\s*)?', text[offset:])
        offset += prefix.end()
        try:
            payload, length = decoder.raw_decode(text[offset:])
        except (ValueError, TypeError):
            return original, []
        if not isinstance(payload, dict) or not isinstance(payload.get('uses'), list):
            return original, []
        end = offset + length
        opening = re.search(r'(?:^|\n)[ \t]*```(?:json)?[ \t]*\r?\n\Z', text[:start])
        if '```' in prefix.group() or opening:
            closing = re.match(r'[ \t]*\r?\n[ \t]*```[ \t]*(?:\r?\n|$)', text[end:])
            if not closing:
                return original, []
            end += closing.end()
            if opening:
                start = opening.start()
        tail = text[end:].strip()
        # Only ordinary prose may follow. Never choose one of competing JSON blocks.
        if tail and any(token in tail for token in ('{', '}', '[', ']', '```', 'EVIDENCE_USAGE_JSON')):
            return original, []
        body = text[:start].strip()
        if tail:
            body += '\n' + tail
            changes.append('metadata_moved_to_end')

        def canonical_id(value):
            if not isinstance(value, str):
                return value
            folded = unicodedata.normalize('NFKC', value).strip().upper()
            match = re.fullmatch(r'B([0-9]{1,6})', folded)
            return 'B' + str(int(match.group(1))) if match else value

        def citation(match):
            return '[' + canonical_id(match.group(1)) + ']'

        def normalize_citations(value):
            return re.sub(r'[\[［]([BbＢｂ][0-9０-９]{1,6})[\]］]', citation, value)

        normalized_body = normalize_citations(body)
        if normalized_body != body:
            changes.append('citation_id_format')
            body = normalized_body
        snippets = {ref.get('evidence_id'): str(ref.get('snippet') or '') for ref in references}
        for item in payload['uses']:
            if not isinstance(item, dict):
                continue
            evidence_id = canonical_id(item.get('evidence_id'))
            if not isinstance(evidence_id, str):
                continue
            if evidence_id != item.get('evidence_id'):
                item['evidence_id'] = evidence_id
                changes.append('mapping_id_format')
            claim = item.get('claim')
            if isinstance(claim, str) and normalize_citations(claim) != claim:
                item['claim'] = normalize_citations(claim)
                changes.append('claim_citation_format')
            for key, source in (('quote', snippets.get(evidence_id, '')), ('chart_basis', chart_facts or '')):
                value = item.get(key)
                if not isinstance(value, str):
                    continue
                cleaned = re.sub(r'\*\*|__|`', '', value)
                literal = re.sub(r'\s+', '', cleaned)
                if cleaned != value and len(literal) >= 4 and literal in re.sub(r'\s+', '', source):
                    item[key] = cleaned
                    changes.append(key + '_presentation')
        if not changes:
            return original, []
        return body + '\nEVIDENCE_USAGE_JSON: ' + json.dumps(payload, ensure_ascii=False), list(dict.fromkeys(changes))

    @staticmethod
    def is_formal_reading(
        response_mode: str,
        question: str = "",
        *,
        fact_only: bool = False,
    ) -> bool:
        if fact_only:
            return False
        if str(response_mode or "").strip().lower() == "reading":
            return True
        q = str(question or "")
        return any(k in q for k in ["正式解读", "正式解盘", "命理+心理", "综合解读"])

    @staticmethod
    def required(response_mode: str, question: str = "", fact_only: bool = False) -> bool:
        return InterpretationContract.is_formal_reading(
            response_mode,
            question,
            fact_only=fact_only,
        )

    @staticmethod
    def prompt_text(response_mode: str, question: str = "") -> str:
        if not InterpretationContract.required(response_mode, question):
            return ""
        return (
            "解释契约（正式解盘必须遵守）：\n"
            "- 主体围绕结论、依据、行动自然展开，可用同义小标题，不强制固定四段模板。\n"
            "- 事实：只写已确认的出生信息、排盘字段、OCR字段、书籍/记忆证据，不夹判断。\n"
            "- 推断：每条判断都要能回指到事实或证据，不使用绝对化断语。\n"
            "- 建议：给可执行观察或行动，不把命理结论包装成不可违抗的命令。\n"
            "- 只有确实影响本次结论的资料缺失、排盘冲突或工具失败才写判断边界；不例行重复泛泛免责声明。\n"
            "- 美好场景须有依据、带条件；现实阻碍要对应具体行动，不能承诺配偶身份或必然发生的日期。\n"
            "- 如果问题涉及心理状态，只能做反思和支持，不做医学诊断，不替代心理治疗或危机干预。"
        )

    @staticmethod
    def _has_section(text: str, section: str) -> bool:
        pattern = rf"(^|\n)\s*(#{{1,6}}\s*)?(\*\*)?{re.escape(section)}(\*\*)?\s*[:：]?"
        return bool(re.search(pattern, text))

    @staticmethod
    def validate(reply: str, response_mode: str, question: str = "", fact_only: bool = False) -> dict:
        is_required = InterpretationContract.required(response_mode, question, fact_only=fact_only)
        if not is_required:
            return {
                "required": False,
                "passed": True,
                "required_sections": [],
                "missing_sections": [],
                "notes": "当前不是正式解盘输出，不强制解释契约。",
            }

        text = str(reply or "")
        aliases = {"结论": ("结论", "推断", "判断", "核心判断"), "依据": ("依据", "事实", "书证", "判断依据"), "行动": ("行动", "建议", "下一步", "现实建议")}
        missing = [section for section in CONTRACT_SECTIONS if not any(InterpretationContract._has_section(text, alias) for alias in aliases[section])]
        passed = not missing
        return {
            "required": True,
            "passed": passed,
            "required_sections": list(CONTRACT_SECTIONS),
            "missing_sections": missing,
            "notes": "主结论、依据与可执行行动应清晰；判断边界只在影响本次结论时出现。",
        }

    @staticmethod
    def assign_book_candidate_ids(references: list[dict]) -> list[dict]:
        """Assign request-local IDs only to real, non-empty retrieved book chunks."""
        assigned: list[dict] = []
        next_id = 1
        for reference in references or []:
            item = dict(reference or {})
            is_book = str(item.get("type") or "").strip().lower() == "book"
            snippet = str(item.get("snippet") or "").strip()
            chunk_value = item.get("chunk_index")
            chunk_exists = chunk_value is not None and str(chunk_value).strip() != ""
            if is_book and snippet and chunk_exists:
                item["evidence_id"] = f"B{next_id}"
                next_id += 1
            else:
                item.pop("evidence_id", None)
            assigned.append(item)
        return assigned

    @staticmethod
    def validate_book_evidence(
        reply: str,
        response_mode: str,
        references: list[dict],
        *,
        question: str = "",
        fact_only: bool = False,
        chart_facts: str | None = None,
    ) -> dict:
        required = InterpretationContract.is_formal_reading(
            response_mode,
            question,
            fact_only=fact_only,
        )
        if not required:
            return {
                "required": False,
                "passed": True,
                "status": "not_required",
                "candidate_ids": [],
                "used_evidence_ids": [],
                "fabricated_ids": [],
                "claim_mappings": [],
                "passages": [],
            }

        candidates = {
            str(reference.get("evidence_id")): reference
            for reference in references or []
            if str(reference.get("evidence_id") or "").startswith("B")
            and str(reference.get("type") or "") == "book"
            and reference.get("chunk_index") is not None
            and str(reference.get("snippet") or "").strip()
            and not excluded_personal_book(reference.get('source', ''), reference.get('title', ''))
        }
        candidate_ids = list(candidates)
        cleaned_reply = InterpretationContract.strip_evidence_usage(reply)
        mentioned = list(dict.fromkeys(re.findall(r"\[(B[1-9][0-9]*)\]", cleaned_reply)))
        usage_mappings = InterpretationContract.parse_evidence_usage(reply)
        validation_errors = []
        if InterpretationContract._evidence_payload(reply) is None:
            validation_errors.append('usage_metadata_invalid' if 'EVIDENCE_USAGE_JSON' in str(reply) else 'usage_metadata_missing')
        elif not usage_mappings:
            validation_errors.append('usage_mappings_empty')
        mapped_ids = [str(mapping.get("evidence_id") or "") for mapping in usage_mappings]
        fabricated = list(
            dict.fromkeys(
                [evidence_id for evidence_id in [*mentioned, *mapped_ids] if evidence_id and evidence_id not in candidates]
            )
        )
        claim_mappings: list[dict[str, str]] = []
        used_ids: list[str] = []
        normalized_reply = InterpretationContract.visible_claim(cleaned_reply)
        application_errors = []
        fold = lambda text: re.sub(r'\s+', '', str(text or ''))
        for mapping in usage_mappings:
            evidence_id = str(mapping.get("evidence_id") or "")
            if evidence_id not in candidates:
                continue
            claim = re.sub(r"\s+", " ", str(mapping.get("claim") or "")).strip()
            visible_claim = InterpretationContract.visible_claim(claim)
            if len(visible_claim) < 4 or visible_claim not in normalized_reply:
                validation_errors.append(f'{evidence_id}:claim_not_in_reply')
                continue
            if chart_facts is not None:
                quote = str(mapping.get('quote') or '').strip()
                basis = str(mapping.get('chart_basis') or '').strip()
                application = str(mapping.get('application') or '').strip()
                if len(fold(quote)) < 4 or fold(quote) not in fold(candidates[evidence_id].get('snippet')):
                    application_errors.append(f'{evidence_id}:quote_not_in_passage')
                    continue
                if len(fold(basis)) < 4 or fold(basis) not in fold(chart_facts):
                    application_errors.append(f'{evidence_id}:basis_not_in_current_chart')
                    continue
                if len(application) < 8:
                    application_errors.append(f'{evidence_id}:application_missing')
                    continue
            if evidence_id not in used_ids:
                used_ids.append(evidence_id)
            claim_mappings.append({"evidence_id": evidence_id, "claim": claim, **{
                key: str(mapping.get(key) or '') for key in ('quote', 'chart_basis', 'application')
            }})

        passed = bool(candidate_ids and used_ids and not fabricated and not application_errors)
        if not candidate_ids:
            status = "formal_evidence_unavailable"
        elif passed:
            status = "used"
        else:
            status = "formal_generation_unverified"
        passages = []
        for evidence_id in used_ids:
            reference = candidates[evidence_id]
            passages.append(
                {
                    "id": evidence_id,
                    "title": str(reference.get("title") or ""),
                    "citation": str(reference.get("citation") or reference.get("title") or ""),
                    "snippet": str(reference.get("snippet") or ""),
                    "chunk_index": reference.get("chunk_index"),
                }
            )
        return {
            "required": True,
            "passed": passed,
            "status": status,
            "candidate_ids": candidate_ids,
            "used_evidence_ids": used_ids,
            "fabricated_ids": fabricated,
            "claim_mappings": claim_mappings,
            "passages": passages,
            "application_checked": chart_facts is not None,
            "application_errors": application_errors,
            "validation_errors": list(dict.fromkeys(validation_errors + application_errors +
                (['unknown_evidence_id'] if fabricated else []))),
        }

    @staticmethod
    def _evidence_payload(reply: str) -> tuple[dict, int, int] | None:
        text = str(reply or "")
        markers = list(re.finditer(
            r'(?m)^[ \t]*(?:\*\*)?EVIDENCE_USAGE_JSON(?:\*\*)?[ \t]*[:：](?:\*\*)?[ \t]*', text
        ))
        if len(markers) != 1:
            return None
        marker = markers[0]
        start, offset = marker.start(), marker.end()
        tail = text[offset:]
        prefix = re.match(r'\s*(?:```(?:json)?[ \t]*\r?\n\s*)?', tail)
        offset += prefix.end()
        try:
            payload, length = json.JSONDecoder().raw_decode(text[offset:])
        except (TypeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        end = offset + length
        # Strip a closing fence only when this metadata was fenced.
        opening_before = re.search(r'(?:^|\n)[ \t]*```(?:json)?[ \t]*\r?\n\Z', text[:start])
        if '```' in prefix.group() or opening_before:
            closing = re.match(r'[ \t]*\r?\n[ \t]*```[ \t]*(?:\r?\n|$)', text[end:])
            if not closing:
                return None
            end += closing.end()
            if opening_before:
                start = opening_before.start()
        # This is a terminal metadata block, not an arbitrary first JSON object.
        # Reject ambiguous trailing objects/content rather than silently ignoring
        # a second mapping (which might contain fabricated IDs).
        if text[end:].strip():
            return None
        return payload, start, end

    @staticmethod
    def parse_evidence_usage(reply: str) -> list[dict[str, str]]:
        parsed = InterpretationContract._evidence_payload(reply)
        if parsed is None:
            return []
        payload = parsed[0]
        uses = payload.get("uses") if isinstance(payload, dict) else None
        if not isinstance(uses, list):
            return []
        mappings: list[dict[str, str]] = []
        for item in uses:
            if not isinstance(item, dict):
                continue
            evidence_id = str(item.get("evidence_id") or "").strip()
            claim = str(item.get("claim") or "").strip()
            if evidence_id and claim:
                mappings.append({"evidence_id": evidence_id, "claim": claim, **{
                    key: str(item.get(key) or '').strip() for key in ('quote', 'chart_basis', 'application')
                }})
        return mappings

    @staticmethod
    def strip_evidence_usage(reply: str) -> str:
        text = str(reply or '')
        parsed = InterpretationContract._evidence_payload(text)
        if parsed is None:
            return text.strip()
        _, start, end = parsed
        return (text[:start] + text[end:]).strip()

    @staticmethod
    def render_backend_attributions(reply: str, book_evidence: dict) -> str:
        passages = book_evidence.get("passages") if isinstance(book_evidence, dict) else None
        if not isinstance(passages, list) or not passages:
            return str(reply or "").strip()
        lines = [str(reply or "").strip(), "", "书本参照："]
        for passage in passages:
            if not isinstance(passage, dict):
                continue
            evidence_id = str(passage.get("id") or "")
            title = str(passage.get("title") or "未命名书籍")
            citation = str(passage.get("citation") or title)
            lines.append(f"- [{evidence_id}] {title}｜{citation}")
        return "\n".join(lines).strip()

    @staticmethod
    def build_judgment_boundary(
        *,
        response_mode: str,
        book_evidence: dict | None,
        verification: dict | None,
        safety_codes: tuple[str, ...] | list[str] = (),
        timing_guard: dict | None = None,
    ) -> dict | None:
        items: list[dict[str, object]] = []
        evidence = book_evidence if isinstance(book_evidence, dict) else {}
        if (timing_guard or {}).get('withheld_claims'):
            items.append({
                'kind': 'timing_precision', 'severity': 'advisory',
                'impact': '具体到日的预测未通过本次证据与日期范围校验，已保留阶段判断。',
                'resolvable': True,
                'action': '有新的动态依据时再核对具体日期；当前先看现实行动与反馈。',
            })
        if evidence.get("required") and not evidence.get("passed"):
            status = str(evidence.get("status") or "formal_evidence_unavailable")
            items.append(
                {
                    "kind": status,
                    "severity": "blocking",
                    "impact": "本次书证关联仍未通过校验，未核实的解盘结论没有发布。" if status == 'formal_generation_unverified' else "本次未取得适用于问题的有效书本片段。",
                    "resolvable": True,
                    "action": "后台已完成有界自动修复，本次问题和命盘已保留，无需你寻找书证或重填命盘。" if evidence.get('repair', {}).get('attempted') else "由后台检查本次召回与引用映射，无需你寻找书证或重填命盘。",
                }
            )
        if isinstance(verification, dict):
            verification_status = str(verification.get("status") or "").strip().lower()
            verified_statuses = {
                "verified",
                "ok",
                "passed",
                "confirmed",
                "cached_confirmed_profile",
                "local_verified",
                "local_and_mcp_verified",
            }
            if verification.get('ok') is False or verification.get('conflicts') or (verification_status and verification_status not in verified_statuses):
                items.append(
                    {
                        "kind": "chart_verification_incomplete",
                        "severity": "advisory",
                        "impact": "排盘校验状态可能影响精确时间或细节判断。",
                        "resolvable": True,
                        "action": "核对出生时间、地点、时区及历法边界。",
                    }
                )
        for code in dict.fromkeys(str(value).strip() for value in safety_codes if str(value).strip()):
            items.append(
                {
                    "kind": code[:80],
                    "severity": "safety",
                    "impact": "该主题存在高风险边界，不能把命理解读当作专业操作建议。",
                    "resolvable": False,
                    "action": "需要时咨询相应持证专业人士或紧急支持渠道。",
                }
            )
        if not items:
            return None
        material_items = [
            {"id": f"J{index}", **item}
            for index, item in enumerate(items, start=1)
        ]
        severities = {str(item["severity"]) for item in material_items}
        confidence = "blocked" if "blocking" in severities else "guarded" if "safety" in severities else "medium"
        return {
            "confidence": confidence,
            "default_collapsed": True,
            "material_count": len(material_items),
            "items": material_items,
            "response_mode": str(response_mode or "chat"),
        }
