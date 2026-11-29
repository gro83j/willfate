from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import heapq
import hashlib
import json
import os
import re
import math

from .book_ingest import BookIngestor
from .config import Settings
from .memory_db import MemoryDB
from .vector_index import build_sparse_tfidf, cosine_sparse, encode_query
from .book_reranker import semantic_scores
from .book_relevance import (
    formal_book_domain, formal_question, query_terms, requested_domains,
    relevant_excerpt, relevance_score, term_variants, normalize, matched_topics,
    topic_passage_supported,
)


WORD_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
STOPWORDS = {
    "请",
    "给我",
    "一个",
    "一下",
    "分析",
    "步骤",
    "如何",
    "怎么",
    "并",
    "和",
    "与",
    "依据",
    "关键",
    "这个",
    "那个",
    "开始",
    "解盘",
    "当前",
    "简短",
    "一句",
    "确认",
    "事实",
    "命盘",
    "盘面",
    "不要",
    "不展开",
    "展开",
    "判断",
    "状态",
    "先说",
    "先看",
}


@dataclass
class SearchResult:
    item_type: str
    item_id: int
    source: str
    title: str
    content: str
    score: float
    vector_score: float
    lexical_score: float
    chunk_index: int | None = None
    citation: str = ""
    domain: str = ""
    vector_scope: str = ""
    retrieval_channel: str = ""
    matched_terms: tuple[str, ...] = ()


class HybridRetriever:
    def __init__(self, settings: Settings, memory_db: MemoryDB, book_db: MemoryDB | None = None) -> None:
        self.settings = settings
        self.memory_db = memory_db
        self.book_db = book_db or memory_db
        self.db = self.memory_db
        self.last_retrieval_debug: dict = {}

    def retrieval_debug(self) -> dict:
        return dict(self.last_retrieval_debug)

    def search_formal_books(self, query: str, top_k: int = 8) -> list[SearchResult]:
        """Search matching passages within recognized divination sources only.

        The trigram FTS cannot find two-character Chinese terms such as 桃花.
        Scan the indexed source_path ranges of the small formal corpus instead;
        this never loads full-corpus vectors or private memories.
        """
        text = formal_question(query)
        terms, exact, topics = query_terms(text)
        domains = requested_domains(text)
        rows = list(self.book_db.conn.execute(
            "SELECT source_path, title, extraction_method, ocr_status FROM source_documents WHERE chunk_count > 0 AND status = 'indexed'"
        ))
        if not rows:
            rows = list(self.book_db.conn.execute(
                "SELECT source_path, title FROM chunks GROUP BY source_path"
            ))
        eligible = {
            str(row['source_path']): formal_book_domain(str(row['source_path']), str(row['title']))
            for row in rows
        }
        source_info = {str(row['source_path']): dict(row) for row in rows}
        eligible = {source: domain for source, domain in eligible.items()
                    if domain and (not domains or domain in domains)}
        variants = term_variants(terms)
        scored: list[SearchResult] = []
        candidates = 0
        if variants:
            match_sql = ' OR '.join('instr(lower(content), ?) > 0' for _ in variants)
            sql = (
                'SELECT id, source_path, title, chunk_index, content FROM chunks '
                f'WHERE source_path = ? AND ({match_sql})'
            )
            for source in sorted(eligible):
                for row in self.book_db.conn.execute(sql, (source, *variants)):
                    # Validate chunk metadata too, including explicit exclusions.
                    domain = formal_book_domain(str(row['source_path']), str(row['title']))
                    if not domain or (domains and domain not in domains):
                        continue
                    excerpt = relevant_excerpt(str(row['content']), terms, exact)
                    if not topic_passage_supported(excerpt, topics):
                        continue
                    score, matched = relevance_score(excerpt, terms, exact)
                    if score <= 0:
                        continue
                    candidates += 1
                    citation = f"{row['title']}#{row['chunk_index']}"
                    if 'ocr' in str(source_info.get(source, {}).get('extraction_method', '')).lower():
                        page = re.search(r'【扫描页 (\d+)】', str(row['content']))
                        citation += f"（扫描页{page.group(1)}，OCR待核对）" if page else '（OCR待核对）'
                    scored.append(SearchResult(
                        item_type='book', item_id=int(row['id']), source=source,
                        title=str(row['title']), content=excerpt, score=score,
                        vector_score=0.0, lexical_score=score,
                        chunk_index=int(row['chunk_index']),
                        citation=citation,
                        domain=domain, retrieval_channel='formal_topic', matched_terms=matched,
                    ))
        if scored:
            # BM25-style reranking of the actual passages: common jargon and a
            # long book no longer win solely by containing more query tokens.
            texts = [normalize(hit.content) for hit in scored]
            average_length = sum(len(value) for value in texts) / len(texts)
            idf = {term: math.log(1 + (len(texts) - sum(term in value for value in texts) + 0.5)
                                  / (sum(term in value for value in texts) + 0.5)) for term in terms}
            for hit, value in zip(scored, texts):
                length_factor = 1.2 * (0.25 + 0.75 * len(value) / max(1, average_length))
                direct_coverage = sum(term in value for term in exact)
                hit.score = 10 * direct_coverage + sum(
                    (4 if term in exact else 1) * idf[term] * min(4, value.count(term)) * 2.2
                    / (min(4, value.count(term)) + length_factor)
                    for term in hit.matched_terms
                )
                hit.lexical_score = hit.score
        scored.sort(key=lambda hit: (-hit.score, hit.source, hit.chunk_index or 0))
        pool = scored[:24]
        if len(domains) > 1:
            # Expanded English aliases and Chinese terms have different counts;
            # compare methods within their own candidate lists before reranking.
            # This is candidate coverage, not a minimum number of cited books.
            buckets = {domain: [hit for hit in scored if hit.domain == domain]
                       for domain in dict.fromkeys(hit.domain for hit in scored)}
            pool = []
            for index in range(max((len(bucket) for bucket in buckets.values()), default=0)):
                for bucket in buckets.values():
                    if index < len(bucket):
                        pool.append(bucket[index])
                    if len(pool) >= 24:
                        break
                if len(pool) >= 24:
                    break
        semantic, rerank_status = semantic_scores(text, [hit.content for hit in pool])
        if semantic is not None and len(semantic) == len(pool):
            # Semantic ranking decides among already eligible, topic-matched
            # passages; it cannot reintroduce a personal book or invent content.
            ranked = sorted(zip(pool, semantic), key=lambda pair: (-pair[1], -pair[0].score))
            pool_ids = {(hit.source, hit.chunk_index) for hit in pool}
            scored = [hit for hit, _ in ranked] + [hit for hit in scored if (hit.source, hit.chunk_index) not in pool_ids]
        ordered = list(scored)
        if scored and len(topics) > 1:
            covered = matched_topics(scored[0].matched_terms)
            preferred = [scored[0]]
            for topic in topics:
                if topic in covered:
                    continue
                candidate = next((hit for hit in scored if topic in matched_topics(hit.matched_terms)), None)
                if candidate is not None:
                    preferred.append(candidate)
                    covered.update(matched_topics(candidate.matched_terms))
            ordered = preferred + [hit for hit in scored if hit not in preferred]
        if len(domains) > 1:
            best_by_domain = {}
            anchor_texts = set()
            for hit in ordered:
                content_key = re.sub(r'\s+', '', hit.content)
                if hit.domain not in best_by_domain and content_key not in anchor_texts:
                    best_by_domain[hit.domain] = hit
                    anchor_texts.add(content_key)
            anchors = list(best_by_domain.values())
            ordered = anchors + [hit for hit in ordered if hit not in anchors]
        # Deduplicate equivalent passages, not entire books; a book can contribute
        # different chapters when they genuinely answer different parts.
        selected: list[SearchResult] = []
        seen: set[str] = set()
        for hit in ordered:
            key = re.sub(r'\s+', '', hit.content)
            if key in seen:
                continue
            seen.add(key)
            selected.append(hit)
            if len(selected) >= max(1, int(top_k)):
                break
        self.last_retrieval_debug = {
            'mode': 'formal_topic', 'query': text, 'topics': topics,
            'terms': terms, 'requested_domains': sorted(domains),
            'eligible_source_count': len(eligible), 'candidate_count': candidates,
            'selected_book_count': len(selected),
            'selected_domains': sorted({hit.domain for hit in selected}),
            'semantic_reranking': rerank_status,
        }
        return selected

    def search_personal_memories(self, query: str, top_k: int = 2) -> list[SearchResult]:
        """Preserve primary memory support without searching personal books."""
        candidates: dict[int, SearchResult] = {}
        for channel, search in (('lexical', self._lexical_candidates_memories),
                                ('vector', self._vector_candidates_memories)):
            for item_id, score, meta in search(formal_question(query), max(4, top_k * 4)):
                old = candidates.get(item_id)
                if old is None or score > old.score:
                    candidates[item_id] = SearchResult(
                        'memory', item_id, meta['source'], meta['title'], meta['content'],
                        score, score if channel == 'vector' else 0.0,
                        score if channel == 'lexical' else 0.0,
                    )
        return sorted(candidates.values(), key=lambda h: (-h.score, h.item_id))[:top_k]

    @staticmethod
    def _book_vector_scope_from_env() -> str:
        return os.getenv("DESTINY_BOOK_VECTOR_SCOPE", "selected").strip().lower() or "selected"

    @staticmethod
    def classify_source_domain(source: str, title: str = "") -> str:
        text = f"{source}\n{title}".lower()
        rules = [
            ("bazi", ["八字", "四柱", "子平", "三命", "滴天", "穷通", "渊海", "命稿", "神峰", "命理"]),
            ("ziwei", ["紫微", "斗数"]),
            ("liuyao", ["六爻", "增删卜易", "卜易", "易断"]),
            ("qimen", ["奇门", "遁甲"]),
            ("daozang", ["道藏", "云笈", "上清", "抱朴", "海琼", "道德", "阴符", "庄子", "南华"]),
            ("psychology", ["心理", "关系", "亲密", "荣格", "弗洛伊德", "拉康"]),
            ("philosophy", ["哲学", "沉思录", "苏格拉底", "柏拉图", "尼采", "康德"]),
            ("politics", ["毛泽东", "毛选", "邓小平", "政治"]),
            ("literature", ["尤利西斯", "小说", "文学"]),
        ]
        for domain, keywords in rules:
            if any(keyword.lower() in text for keyword in keywords):
                return domain
        return "general"

    @staticmethod
    def retrieval_domain_policy(query: str) -> dict:
        text = str(query or "")
        if any(marker in text for marker in ["八字", "四柱", "命盘", "格局", "用神", "大运", "流年"]):
            return {
                "intent": "bazi_reading",
                "preferred_domains": ["bazi"],
                "allowed_domains": ["bazi", "ziwei", "liuyao", "qimen", "daozang", "philosophy", "general"],
                "downrank_domains": ["literature", "politics", "psychology"],
            }
        if any(marker in text for marker in ["紫微", "斗数", "十二宫", "命宫"]):
            return {
                "intent": "ziwei_reading",
                "preferred_domains": ["ziwei"],
                "allowed_domains": ["ziwei", "bazi", "daozang", "philosophy", "general"],
                "downrank_domains": ["literature", "politics", "psychology"],
            }
        if any(marker in text for marker in ["情绪", "关系", "亲密", "心理", "投射", "人格"]):
            return {
                "intent": "psychology_or_relationship",
                "preferred_domains": ["psychology", "philosophy"],
                "allowed_domains": ["psychology", "philosophy", "daozang", "general"],
                "downrank_domains": ["politics", "literature"],
            }
        return {
            "intent": "general",
            "preferred_domains": [],
            "allowed_domains": [],
            "downrank_domains": [],
        }

    @classmethod
    def _source_domain_weight(cls, query: str, source: str, title: str) -> tuple[str, float]:
        domain = cls.classify_source_domain(source, title)
        policy = cls.retrieval_domain_policy(query)
        if domain in set(policy.get("preferred_domains") or []):
            return domain, 0.12
        if domain in set(policy.get("downrank_domains") or []):
            return domain, -0.08
        return domain, 0.0

    @staticmethod
    def safe_read_text(path: Path) -> str:
        encodings = ["utf-8", "utf-8-sig", "gb18030", "gbk", "big5"]
        for enc in encodings:
            try:
                return path.read_text(encoding=enc)
            except UnicodeDecodeError:
                continue
        return path.read_text(encoding="utf-8", errors="ignore")

    @staticmethod
    def chunk_text(text: str, chunk_size: int, overlap: int) -> list[str]:
        cleaned = text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not cleaned:
            return []
        if chunk_size <= overlap:
            overlap = max(0, chunk_size // 4)

        chunks: list[str] = []
        step = chunk_size - overlap
        start = 0
        while start < len(cleaned):
            end = min(start + chunk_size, len(cleaned))
            chunk = cleaned[start:end].strip()
            if chunk:
                chunks.append(chunk)
            if end >= len(cleaned):
                break
            start += step
        return chunks

    @staticmethod
    def _doc_uid(path: Path | str) -> str:
        raw = str(path).strip().lower().replace("\\", "/")
        return hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]

    @staticmethod
    def _modified_at(path: Path) -> str:
        try:
            return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat()
        except OSError:
            return ""

    def discover_target_library_files(self) -> dict:
        root = self.settings.books_dir
        subdir = root / "书籍"
        root_txt = sorted([p for p in root.glob("*.txt") if p.is_file() and not BookIngestor._skip_file(p)])
        sub_txt = (
            sorted([p for p in subdir.rglob("*.txt") if p.is_file() and not BookIngestor._skip_file(p)])
            if subdir.exists()
            else []
        )
        sub_pdf = (
            sorted([p for p in subdir.rglob("*.pdf") if p.is_file() and not BookIngestor._skip_file(p)])
            if subdir.exists()
            else []
        )
        target_files = list(root_txt) + list(sub_txt) + list(sub_pdf)
        return {
            "root": root,
            "subdir": subdir,
            "root_txt": root_txt,
            "sub_txt": sub_txt,
            "sub_pdf": sub_pdf,
            "target_files": target_files,
        }

    @staticmethod
    def _extract_lexical_tokens(text: str) -> list[str]:
        clean = text.strip()
        if not clean:
            return []

        raw_parts = [t for t in WORD_RE.split(clean) if t]
        tokens: list[str] = []
        for part in raw_parts:
            if re.search(r"[\u4e00-\u9fff]", part):
                if len(part) <= 2:
                    tokens.append(part)
                else:
                    for n in (2, 3, 4):
                        if len(part) >= n:
                            for i in range(0, len(part) - n + 1):
                                tokens.append(part[i : i + n])
            else:
                lower = part.lower()
                if len(lower) >= 2:
                    tokens.append(lower)

        dedup: list[str] = []
        seen = set()
        for token in tokens:
            t = token.strip()
            if not t or t in STOPWORDS:
                continue
            if t in seen:
                continue
            seen.add(t)
            dedup.append(t)
            if len(dedup) >= 36:
                break
        return dedup

    @staticmethod
    def _fts_query_from_tokens(tokens: list[str], limit: int = 12) -> str:
        terms: list[str] = []
        seen: set[str] = set()
        for token in tokens:
            cleaned = str(token or "").replace('"', " ").strip()
            if len(cleaned) < 2:
                continue
            if cleaned in seen:
                continue
            seen.add(cleaned)
            terms.append(f'"{cleaned}"')
            if len(terms) >= limit:
                break
        return " OR ".join(terms)

    @staticmethod
    def _lexical_match_score(content: str, title: str, source: str, tokens: list[str]) -> float:
        if not tokens:
            return 0.0
        haystack = content.lower()
        title_l = title.lower()
        source_l = source.lower()
        score = 0.0
        for token in tokens:
            tok = token.lower()
            if len(tok) < 2:
                continue
            c = haystack.count(tok)
            if c:
                token_weight = 1.4 if len(tok) >= 3 else 1.0
                score += token_weight * min(c, 4)
            if tok in title_l:
                score += 1.4
            if tok in source_l:
                score += 0.8
        return score

    def _lexical_candidates_books(self, query: str, limit: int) -> list[tuple[int, float, dict]]:
        tokens = self._extract_lexical_tokens(query)
        if not tokens:
            return []
        fts_query = self._fts_query_from_tokens(tokens)
        if not fts_query:
            return []
        try:
            rows = self.book_db.search_chunk_fts(fts_query, limit=max(limit * 8, 80))
        except Exception:
            rows = []
        enable_slow_like = os.getenv("DESTINY_ENABLE_SLOW_LIKE_FALLBACK", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "y",
            "on",
        }
        if len(rows) < limit and enable_slow_like:
            try:
                rows = list(rows) + self.book_db.search_chunk_like(tokens, limit=max(limit * 4, 40))
            except Exception:
                rows = list(rows)
        scored: list[tuple[int, float, dict]] = []
        seen_rows: set[int] = set()
        for row in rows:
            row_id = int(row["chunk_id"])
            if row_id in seen_rows:
                continue
            seen_rows.add(row_id)
            content = str(row["content"])
            title = str(row["title"])
            source = str(row["source_path"])
            score = self._lexical_match_score(content, title, source, tokens)
            if score <= 0:
                continue
            scored.append(
                (
                    row_id,
                    score,
                    {
                        "source": source,
                        "title": title,
                        "content": content,
                        "chunk_index": int(row["chunk_index"]),
                        "citation": f"{title}#{int(row['chunk_index'])}",
                    },
                )
            )
        scored.sort(key=lambda x: x[1], reverse=True)
        if not scored:
            return []
        top = scored[0][1]
        normalized: list[tuple[int, float, dict]] = []
        for cid, raw_score, meta in scored[:limit]:
            normalized.append((cid, raw_score / top if top > 0 else 0.0, meta))
        return normalized

    def _lexical_candidates_memories(self, query: str, limit: int) -> list[tuple[int, float, dict]]:
        tokens = self._extract_lexical_tokens(query)
        if not tokens:
            return []
        fts_query = self._fts_query_from_tokens(tokens)
        if not fts_query:
            return []
        try:
            rows = self.memory_db.search_memory_fts(fts_query, limit=max(limit * 4, 40))
        except Exception:
            rows = []
        scored: list[tuple[int, float, dict]] = []
        for row in rows:
            content = str(row["content"])
            title = str(row["tags"] or "memory")
            source = str(row["source"])
            kind = str(row["kind"] or "") if "kind" in row.keys() else ""
            if self._is_internal_memory(kind=kind, title=title, content=content):
                continue
            score = self._lexical_match_score(content, title, source, tokens)
            if score <= 0:
                continue
            scored.append(
                (
                    int(row["memory_id"]),
                    score,
                    {"source": source, "title": title, "content": content},
                )
            )
        scored.sort(key=lambda x: x[1], reverse=True)
        if not scored:
            return []
        top = scored[0][1]
        normalized: list[tuple[int, float, dict]] = []
        for mid, raw_score, meta in scored[:limit]:
            normalized.append((mid, raw_score / top if top > 0 else 0.0, meta))
        return normalized

    @staticmethod
    def _is_internal_memory(kind: str, title: str, content: str) -> bool:
        kind_text = str(kind or "").strip().lower()
        title_text = str(title or "").strip().lower()
        content_text = str(content or "").strip()
        combined = f"{title_text}\n{content_text}"

        if kind_text.startswith("session_"):
            return True
        if "summary" in title_text or "fallback" in title_text:
            return True
        internal_markers = [
            "系统摘要:",
            "会话摘要",
            "能力更新",
            "画像访谈",
            "写入测命 agent 档案",
            "用户问题聚焦",
            "本次判断为",
            "助手回复: 我先按自然对话方式回复你。",
        ]
        return any(marker in combined for marker in internal_markers)

    def rebuild_book_knowledge(self) -> dict:
        ingestor = BookIngestor(self.settings)
        source_files, unsupported_files = ingestor.discover_source_files()
        append_mode = str(os.getenv("DESTINY_INGEST_APPEND", "")).strip().lower() in {"1", "true", "yes", "y", "on"}
        file_offset = max(0, int(os.getenv("DESTINY_INGEST_FILE_OFFSET", "0")))
        file_limit = int(os.getenv("DESTINY_INGEST_FILE_LIMIT", "0"))
        if file_offset > 0:
            source_files = source_files[file_offset:]
        if file_limit > 0:
            source_files = source_files[:file_limit]
        if not append_mode:
            self.book_db.reset_books()

        started_at = datetime.now(timezone.utc).isoformat()
        progress_path = self.settings.memory_dir / "ingest_progress.json"

        def _write_progress(status: str, current_index: int, current_file: str = "", extra: dict | None = None) -> None:
            payload = {
                "status": status,
                "started_at": started_at,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "books_dir": str(self.settings.books_dir),
                "total_files": len(source_files),
                "current_index": current_index,
                "current_file": current_file,
            }
            if extra:
                payload.update(extra)
            try:
                progress_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

        book_count = 0  # files with at least one valid chunk
        chunk_count = 0
        failed_count = 0
        skipped_empty = 0
        ocr_pages_total = 0
        methods: dict[str, int] = {}
        extension_counts: dict[str, int] = {}
        failures: list[dict] = []
        warnings_count = 0
        warning_samples: list[dict] = []

        daozang_root = self.settings.books_dir / "道藏大全"
        daozang_exists = daozang_root.exists()
        daozang_discovered = 0
        daozang_indexed = 0
        daozang_chunks = 0
        daozang_failed = 0
        daozang_skipped_empty = 0
        daozang_extension_counts: dict[str, int] = {}

        _write_progress("running", 0, "")

        for idx, file_path in enumerate(source_files, start=1):
            _write_progress(
                "running",
                idx,
                str(file_path),
                {
                    "files_indexed_so_far": book_count,
                    "files_failed_so_far": failed_count,
                    "files_skipped_empty_so_far": skipped_empty,
                    "chunks_so_far": chunk_count,
                },
            )
            ext = file_path.suffix.lower() or "<none>"
            extension_counts[ext] = extension_counts.get(ext, 0) + 1

            in_daozang = daozang_exists and file_path.is_relative_to(daozang_root)
            if in_daozang:
                daozang_discovered += 1
                daozang_extension_counts[ext] = daozang_extension_counts.get(ext, 0) + 1

            extracted = ingestor.extract_safely(file_path)
            methods[extracted.method or "unknown"] = methods.get(extracted.method or "unknown", 0) + 1
            ocr_pages_total += int(extracted.ocr_pages)
            if extracted.warnings:
                warnings_count += len(extracted.warnings)
                warning_samples.append({"file": str(file_path), "warnings": extracted.warnings[:8]})

            if extracted.error:
                failed_count += 1
                if in_daozang:
                    daozang_failed += 1
                failures.append(
                    {
                        "file": str(file_path),
                        "error": extracted.error,
                    }
                )
                continue

            raw = extracted.text
            if not raw.strip():
                skipped_empty += 1
                if in_daozang:
                    daozang_skipped_empty += 1
                failures.append(
                    {
                        "file": str(file_path),
                        "error": "empty_text_after_extraction",
                    }
                )
                continue

            chunks = self.chunk_text(raw, self.settings.chunk_size, self.settings.chunk_overlap)
            for idx, chunk in enumerate(chunks):
                self.book_db.upsert_chunk(
                    source_path=extracted.source_path,
                    title=extracted.title,
                    chunk_index=idx,
                    content=chunk,
                )
            if chunks:
                book_count += 1
                chunk_count += len(chunks)
                if in_daozang:
                    daozang_indexed += 1
                    daozang_chunks += len(chunks)
            else:
                skipped_empty += 1
                if in_daozang:
                    daozang_skipped_empty += 1
                failures.append(
                    {
                        "file": str(file_path),
                        "error": "empty_chunks_after_chunking",
                    }
                )
            self.book_db.commit()

        skip_vector_rebuild = str(os.getenv("DESTINY_SKIP_VECTOR_REBUILD", "")).strip().lower() in {
            "1",
            "true",
            "yes",
            "y",
            "on",
        }
        rows = self.book_db.all_chunks()
        if skip_vector_rebuild:
            vector_features = len(self.book_db.load_idf())
        elif rows:
            texts = [str(r["content"]) for r in rows]
            vectors, norms, idf = build_sparse_tfidf(texts, dim=self.settings.vector_dim)
            records = [
                (int(rows[i]["id"]), self.book_db.serialize_vector(vectors[i]), float(norms[i]))
                for i in range(len(rows))
            ]
            self.book_db.replace_chunk_vectors(records)
            self.book_db.replace_idf(idf)
            vector_features = len(idf)
        else:
            self.book_db.replace_chunk_vectors([])
            self.book_db.replace_idf({})
            vector_features = 0

        unsupported_ext_counts: dict[str, int] = {}
        daozang_unsupported_ext_counts: dict[str, int] = {}
        for p in unsupported_files:
            ext = p.suffix.lower() or "<none>"
            unsupported_ext_counts[ext] = unsupported_ext_counts.get(ext, 0) + 1
            if daozang_exists and p.is_relative_to(daozang_root):
                daozang_unsupported_ext_counts[ext] = daozang_unsupported_ext_counts.get(ext, 0) + 1

        media_exts = {".mp3", ".mp4", ".wav", ".m4a", ".aac", ".flac", ".avi", ".mkv", ".mov", ".wmv"}
        media_skipped_counts = {k: v for k, v in unsupported_ext_counts.items() if k in media_exts}
        media_skipped_total = int(sum(media_skipped_counts.values()))

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "books_dir": str(self.settings.books_dir),
            "ingest_append_mode": append_mode,
            "ingest_file_offset": file_offset,
            "ingest_file_limit": file_limit,
            "skip_vector_rebuild": skip_vector_rebuild,
            "book_files_discovered": len(source_files),
            "book_files_indexed": book_count,
            "chunks_indexed": chunk_count,
            "vector_features": vector_features,
            "files_failed": failed_count,
            "files_skipped_empty": skipped_empty,
            "unsupported_files": len(unsupported_files),
            "ocr_pages_total": ocr_pages_total,
            "extensions_supported_counts": extension_counts,
            "extensions_unsupported_counts": unsupported_ext_counts,
            "skipped_media_files_total": media_skipped_total,
            "skipped_media_ext_counts": media_skipped_counts,
            "extraction_methods": methods,
            "warnings_count": warnings_count,
            "warning_samples": warning_samples[:120],
            "failure_samples": failures[:120],
        }
        if daozang_exists:
            report["daozang"] = {
                "path": str(daozang_root),
                "files_discovered_supported": daozang_discovered,
                "files_indexed": daozang_indexed,
                "chunks_indexed": daozang_chunks,
                "files_failed": daozang_failed,
                "files_skipped_empty": daozang_skipped_empty,
                "extensions_supported_counts": daozang_extension_counts,
                "extensions_unsupported_counts": daozang_unsupported_ext_counts,
            }
        report_path = self.settings.memory_dir / "last_ingest_report.json"
        try:
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            report["report_path"] = str(report_path)
        except Exception:
            pass
        _write_progress(
            "completed",
            len(source_files),
            "",
            {
                "files_indexed": book_count,
                "files_failed": failed_count,
                "files_skipped_empty": skipped_empty,
                "chunks_indexed": chunk_count,
                "report_path": str(report_path),
            },
        )
        return report

    def ingest_target_library(self, skip_vector_rebuild: bool = False) -> dict:
        target = self.discover_target_library_files()
        target_files: list[Path] = target["target_files"]
        ingestor = BookIngestor(self.settings)
        started_at = datetime.now(timezone.utc).isoformat()
        progress_path = self.settings.memory_dir / "target_library_progress.json"

        indexed = 0
        skipped_existing = 0
        failed = 0
        empty = 0
        warnings_count = 0
        chunks_indexed = 0
        methods: dict[str, int] = {}
        items: list[dict] = []

        def write_progress(status: str, current_file: str = "", current_index: int = 0) -> None:
            payload = {
                "status": status,
                "started_at": started_at,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "books_dir": str(self.settings.books_dir),
                "current_file": current_file,
                "current_index": current_index,
                "total_files": len(target_files),
                "indexed": indexed,
                "skipped_existing": skipped_existing,
                "failed": failed,
                "empty": empty,
                "chunks_indexed": chunks_indexed,
            }
            progress_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        write_progress("running")
        for current_index, file_path in enumerate(target_files, start=1):
            stat = file_path.stat()
            doc_uid = self._doc_uid(file_path)
            modified_at = self._modified_at(file_path)
            existing = self.book_db.get_source_document(str(file_path))
            if (
                existing is not None
                and str(existing["status"] or "") == "indexed"
                and str(existing["modified_at"] or "") == modified_at
                and int(existing["chunk_count"] or 0) > 0
            ):
                skipped_existing += 1
                items.append(
                    {
                        "doc_uid": str(existing["doc_uid"]),
                        "source_path": str(existing["source_path"]),
                        "extension": str(existing["extension"]),
                        "status": "indexed",
                        "extraction_method": str(existing["extraction_method"] or ""),
                        "ocr_status": str(existing["ocr_status"] or ""),
                        "ocr_pages": int(existing["ocr_pages"] or 0),
                        "chunk_count": int(existing["chunk_count"] or 0),
                        "warnings": json.loads(str(existing["warnings_json"] or "[]")),
                        "error": str(existing["error_text"] or ""),
                        "modified_at": modified_at,
                    }
                )
                write_progress("running", str(file_path), current_index)
                continue

            extracted = ingestor.extract_safely(file_path)
            methods[extracted.method or "unknown"] = methods.get(extracted.method or "unknown", 0) + 1
            warnings_count += len(extracted.warnings)

            ocr_status = "not_needed"
            if extracted.ocr_pages > 0:
                ocr_status = "used"
            elif "ocr" in (extracted.method or ""):
                ocr_status = "attempted"

            status = "indexed"
            chunk_total = 0
            error_text = extracted.error
            if extracted.error:
                status = "failed"
                failed += 1
            elif not extracted.text.strip():
                status = "empty"
                empty += 1
                error_text = "empty_text_after_extraction"
            else:
                chunks = self.chunk_text(extracted.text, self.settings.chunk_size, self.settings.chunk_overlap)
                for chunk_index, chunk in enumerate(chunks):
                    self.book_db.upsert_chunk(
                        source_path=extracted.source_path,
                        title=extracted.title,
                        chunk_index=chunk_index,
                        content=chunk,
                    )
                chunk_total = len(chunks)
                if chunk_total > 0:
                    indexed += 1
                    chunks_indexed += chunk_total
                else:
                    status = "empty"
                    empty += 1
                    error_text = "empty_chunks_after_chunking"

            self.book_db.upsert_source_document(
                doc_uid=doc_uid,
                source_path=str(file_path),
                title=extracted.title or file_path.stem,
                extension=file_path.suffix.lower(),
                size_bytes=stat.st_size,
                modified_at=modified_at,
                status=status,
                extraction_method=extracted.method or "",
                ocr_status=ocr_status,
                ocr_pages=extracted.ocr_pages,
                chunk_count=chunk_total,
                warnings=extracted.warnings,
                error_text=error_text,
                last_indexed_at=datetime.now(timezone.utc).isoformat() if status == "indexed" else "",
            )
            items.append(
                {
                    "doc_uid": doc_uid,
                    "source_path": str(file_path),
                    "extension": file_path.suffix.lower(),
                    "status": status,
                    "extraction_method": extracted.method or "",
                    "ocr_status": ocr_status,
                    "ocr_pages": int(extracted.ocr_pages),
                    "chunk_count": chunk_total,
                    "warnings": extracted.warnings,
                    "error": error_text,
                    "modified_at": modified_at,
                }
            )
            self.book_db.commit()
            write_progress("running", str(file_path), current_index)

        if not skip_vector_rebuild:
            self.rebuild_book_vectors()

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "started_at": started_at,
            "books_dir": str(self.settings.books_dir),
            "target_scope": {
                "root_txt_expected": len(target["root_txt"]),
                "sub_txt_expected": len(target["sub_txt"]),
                "sub_pdf_expected": len(target["sub_pdf"]),
                "target_files_expected": len(target_files),
            },
            "indexed": indexed,
            "skipped_existing": skipped_existing,
            "failed": failed,
            "empty": empty,
            "warnings_count": warnings_count,
            "chunks_indexed": chunks_indexed,
            "extraction_methods": methods,
            "all_indexed": (indexed + skipped_existing) == len(target_files) and failed == 0 and empty == 0,
            "items": items,
        }
        report_path = self.settings.memory_dir / "target_library_audit.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report["report_path"] = str(report_path)
        write_progress("completed", "", len(target_files))
        return report

    def target_library_waiver_path(self) -> Path:
        return self.settings.memory_dir / "target_library_waivers.json"

    def _load_target_library_waivers(self) -> dict:
        path = self.target_library_waiver_path()
        result = {
            "path": str(path),
            "exists": path.exists(),
            "accepted_count": 0,
            "entries": [],
            "error": "",
        }
        if not path.exists():
            return result
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
            return result

        raw_entries = payload.get("entries", []) if isinstance(payload, dict) else payload
        if not isinstance(raw_entries, list):
            result["error"] = "waiver file must contain a list or an entries list"
            return result

        accepted = []
        for entry in raw_entries:
            if not isinstance(entry, dict):
                continue
            if str(entry.get("status") or "").strip().lower() != "accepted":
                continue
            accepted.append(dict(entry))
        result["entries"] = accepted
        result["accepted_count"] = len(accepted)
        return result

    @staticmethod
    def _target_waiver_sample(entry: dict) -> dict:
        return {
            key: str(entry.get(key) or "")
            for key in ["doc_uid", "filename", "reason", "accepted_at", "review_after", "recommended_action"]
            if str(entry.get(key) or "")
        }

    @staticmethod
    def _normalized_path_key(value: str) -> str:
        return str(value or "").replace("/", "\\").strip().casefold()

    @classmethod
    def _target_waiver_matches(cls, item: dict, waiver: dict) -> bool:
        item_uid = str(item.get("doc_uid") or "").strip()
        waiver_uid = str(waiver.get("doc_uid") or "").strip()
        if item_uid and waiver_uid and item_uid == waiver_uid:
            return True

        item_path = cls._normalized_path_key(str(item.get("source_path") or ""))
        waiver_path = cls._normalized_path_key(str(waiver.get("source_path") or ""))
        if item_path and waiver_path and item_path == waiver_path:
            return True

        filename = cls._normalized_path_key(str(waiver.get("filename") or ""))
        if not filename or not item_path:
            return False
        return item_path.endswith("\\" + filename) or item_path == filename

    def _apply_target_library_waivers(self, items: list[dict]) -> dict:
        waiver_config = self._load_target_library_waivers()
        entries = list(waiver_config.get("entries") or [])
        matched = 0
        problem_statuses = {"failed", "empty", "missing"}

        for item in items:
            status = str(item.get("status") or "")
            if status not in problem_statuses:
                item["waived"] = False
                item["status_effective"] = status
                continue

            waiver = next((entry for entry in entries if self._target_waiver_matches(item, entry)), None)
            if waiver:
                matched += 1
                item["waived"] = True
                item["status_effective"] = f"{status}_waived"
                item["waiver"] = self._target_waiver_sample(waiver)
            else:
                item["waived"] = False
                item["status_effective"] = status

        return {
            "path": waiver_config.get("path"),
            "exists": waiver_config.get("exists"),
            "accepted_count": waiver_config.get("accepted_count", 0),
            "matched_problem_count": matched,
            "error": waiver_config.get("error", ""),
        }

    def audit_target_library(self, no_write: bool = False) -> dict:
        target = self.discover_target_library_files()
        docs = {str(row["source_path"]): row for row in self.book_db.list_source_documents()}
        items: list[dict] = []
        indexed = failed = empty = missing = 0

        for file_path in target["target_files"]:
            row = docs.get(str(file_path))
            if row is None:
                missing += 1
                items.append(
                    {
                        "doc_uid": self._doc_uid(file_path),
                        "source_path": str(file_path),
                        "extension": file_path.suffix.lower(),
                        "status": "missing",
                        "chunk_count": 0,
                        "ocr_status": "unknown",
                        "extraction_method": "",
                        "last_indexed_at": "",
                    }
                )
                continue

            status = str(row["status"] or "")
            if status == "indexed":
                indexed += 1
            elif status == "failed":
                failed += 1
            elif status == "empty":
                empty += 1

            items.append(
                {
                    "doc_uid": str(row["doc_uid"]),
                    "source_path": str(row["source_path"]),
                    "extension": str(row["extension"]),
                    "status": status,
                    "chunk_count": int(row["chunk_count"] or 0),
                    "ocr_status": str(row["ocr_status"] or ""),
                    "extraction_method": str(row["extraction_method"] or ""),
                    "last_indexed_at": str(row["last_indexed_at"] or ""),
                    "error": str(row["error_text"] or ""),
                    "warnings": json.loads(str(row["warnings_json"] or "[]")),
                }
            )

        waiver_config = self._apply_target_library_waivers(items)
        summary = self._target_audit_summary(
            items=items,
            target_total=len(target["target_files"]),
        )
        all_indexed = indexed == len(target["target_files"]) and failed == 0 and empty == 0 and missing == 0
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "write_report": not no_write,
            "target_scope": {
                "root_txt_expected": len(target["root_txt"]),
                "sub_txt_expected": len(target["sub_txt"]),
                "sub_pdf_expected": len(target["sub_pdf"]),
                "target_files_expected": len(target["target_files"]),
            },
            "indexed": indexed,
            "failed": failed,
            "empty": empty,
            "missing": missing,
            "all_indexed": all_indexed,
            "all_indexed_or_waived": all_indexed or int(summary.get("unwaived_problem_count", 0)) == 0,
            "summary": summary,
            "waiver_config": waiver_config,
            "stale_progress": self._target_progress_status(),
            "items": items,
        }
        report_path = self.settings.memory_dir / "target_library_audit.json"
        report["report_path"] = str(report_path)
        report["report_path_written"] = not no_write
        if not no_write:
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report

    @staticmethod
    def _target_audit_summary(items: list[dict], target_total: int) -> dict:
        failures = [
            item
            for item in items
            if str(item.get("status") or "") in {"failed", "empty", "missing"}
        ]
        timeout_items = [
            item
            for item in items
            if "timeout" in (
                f"{item.get('error') or ''} {item.get('extraction_method') or ''} "
                f"{json.dumps(item.get('warnings') or [], ensure_ascii=False)}"
            ).lower()
        ]
        waived_failures = [item for item in failures if bool(item.get("waived"))]
        unwaived_failures = [item for item in failures if not bool(item.get("waived"))]
        failed_by_status: dict[str, int] = {}
        waived_by_status: dict[str, int] = {}
        unwaived_by_status: dict[str, int] = {}
        timeout_by_method: dict[str, int] = {}
        for item in failures:
            status = str(item.get("status") or "unknown")
            failed_by_status[status] = failed_by_status.get(status, 0) + 1
            target = waived_by_status if bool(item.get("waived")) else unwaived_by_status
            target[status] = target.get(status, 0) + 1
        for item in timeout_items:
            method = str(item.get("extraction_method") or "unknown")
            timeout_by_method[method] = timeout_by_method.get(method, 0) + 1

        return {
            "target_total": int(target_total),
            "problem_count": len(failures),
            "waived_problem_count": len(waived_failures),
            "unwaived_problem_count": len(unwaived_failures),
            "timeout_count": len(timeout_items),
            "failed_by_status": failed_by_status,
            "waived_by_status": waived_by_status,
            "unwaived_by_status": unwaived_by_status,
            "timeout_by_method": timeout_by_method,
            "problem_samples": [
                {
                    "source_path": str(item.get("source_path") or ""),
                    "status": str(item.get("status") or ""),
                    "status_effective": str(item.get("status_effective") or item.get("status") or ""),
                    "extraction_method": str(item.get("extraction_method") or ""),
                    "error": str(item.get("error") or ""),
                    "warnings": list(item.get("warnings") or [])[:3],
                    "waived": bool(item.get("waived")),
                }
                for item in failures[:12]
            ],
            "unwaived_problem_samples": [
                {
                    "source_path": str(item.get("source_path") or ""),
                    "status": str(item.get("status") or ""),
                    "extraction_method": str(item.get("extraction_method") or ""),
                    "error": str(item.get("error") or ""),
                    "warnings": list(item.get("warnings") or [])[:3],
                }
                for item in unwaived_failures[:12]
            ],
            "waived_samples": [
                {
                    "source_path": str(item.get("source_path") or ""),
                    "status": str(item.get("status") or ""),
                    "status_effective": str(item.get("status_effective") or ""),
                    "extraction_method": str(item.get("extraction_method") or ""),
                    "error": str(item.get("error") or ""),
                    "waiver": dict(item.get("waiver") or {}),
                }
                for item in waived_failures[:12]
            ],
            "timeout_samples": [
                {
                    "source_path": str(item.get("source_path") or ""),
                    "status": str(item.get("status") or ""),
                    "status_effective": str(item.get("status_effective") or item.get("status") or ""),
                    "extraction_method": str(item.get("extraction_method") or ""),
                    "error": str(item.get("error") or ""),
                    "warnings": list(item.get("warnings") or [])[:3],
                    "waived": bool(item.get("waived")),
                }
                for item in timeout_items[:12]
            ],
        }

    def _target_progress_status(self) -> dict:
        progress_path = self.settings.memory_dir / "target_library_progress.json"
        if not progress_path.exists():
            return {"path": str(progress_path), "exists": False, "stale_running": False}
        try:
            payload = json.loads(progress_path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {
                "path": str(progress_path),
                "exists": True,
                "readable": False,
                "stale_running": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        status = str(payload.get("status") or "")
        updated_at = str(payload.get("updated_at") or payload.get("started_at") or "")
        stale_running = False
        age_seconds = None
        if status == "running" and updated_at:
            try:
                updated = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
                if updated.tzinfo is None:
                    updated = updated.replace(tzinfo=timezone.utc)
                age_seconds = int((datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds())
                stale_running = age_seconds > 6 * 60 * 60
            except ValueError:
                pass
        return {
            "path": str(progress_path),
            "exists": True,
            "readable": True,
            "status": status,
            "updated_at": updated_at,
            "age_seconds": age_seconds,
            "stale_running": stale_running,
        }

    def corpus_extraction_health(self) -> dict:
        rows = self.book_db.list_source_documents()
        total = len(rows)
        by_status: dict[str, int] = {}
        by_extension: dict[str, int] = {}
        by_method: dict[str, int] = {}
        warning_count = 0
        timeout_count = 0
        partial_count = 0
        ocr_empty_count = 0
        samples: dict[str, list[dict]] = {
            "failed": [],
            "empty": [],
            "timeout": [],
            "partial": [],
            "ocr_empty": [],
        }

        def add_sample(bucket: str, item: dict) -> None:
            if len(samples[bucket]) < 8:
                samples[bucket].append(item)

        for row in rows:
            status = str(row["status"] or "unknown")
            ext = str(row["extension"] or "<none>").lower()
            method = str(row["extraction_method"] or "unknown")
            try:
                warnings = json.loads(str(row["warnings_json"] or "[]"))
            except json.JSONDecodeError:
                warnings = []
            error = str(row["error_text"] or "")
            haystack = f"{error} {method} {json.dumps(warnings, ensure_ascii=False)}".lower()
            item = {
                "source_path": str(row["source_path"] or ""),
                "status": status,
                "extension": ext,
                "extraction_method": method,
                "chunk_count": int(row["chunk_count"] or 0),
                "ocr_status": str(row["ocr_status"] or ""),
                "error": error,
                "warnings": list(warnings)[:3],
            }
            by_status[status] = by_status.get(status, 0) + 1
            by_extension[ext] = by_extension.get(ext, 0) + 1
            by_method[method] = by_method.get(method, 0) + 1
            warning_count += len(warnings)
            if status == "failed":
                add_sample("failed", item)
            if status == "empty":
                add_sample("empty", item)
            if "timeout" in haystack:
                timeout_count += 1
                add_sample("timeout", item)
            if "partial" in haystack or "fallback" in haystack:
                partial_count += 1
                add_sample("partial", item)
            if "ocr returned empty" in haystack or "empty text" in haystack:
                ocr_empty_count += 1
                add_sample("ocr_empty", item)

        failed = int(by_status.get("failed", 0))
        empty = int(by_status.get("empty", 0))
        indexed = int(by_status.get("indexed", 0))
        problem_count = failed + empty
        status = "ok"
        if problem_count or timeout_count or partial_count or ocr_empty_count:
            status = "warning"
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": status,
            "scope": "all_source_documents",
            "total_documents": total,
            "indexed_documents": indexed,
            "failed_documents": failed,
            "empty_documents": empty,
            "problem_count": problem_count,
            "timeout_count": timeout_count,
            "partial_count": partial_count,
            "ocr_empty_count": ocr_empty_count,
            "warning_count": warning_count,
            "by_status": by_status,
            "by_extension": by_extension,
            "by_extraction_method": by_method,
            "samples": samples,
            "note": "This checks corpus extraction outcomes, not OCR runtime availability.",
        }

    def rebuild_memory_vectors(self) -> dict:
        memories = [
            row
            for row in self.memory_db.all_memories()
            if not self._is_internal_memory(
                kind=str(row["kind"] or ""),
                title=str(row["tags"] or row["kind"] or ""),
                content=str(row["content"] or ""),
            )
        ]
        if not memories:
            self.memory_db.replace_memory_vectors([])
            self.memory_db.replace_memory_idf({})
            return {"memories": 0, "vector_features": 0}

        texts = [str(m["content"]) for m in memories]
        vectors, norms, idf = build_sparse_tfidf(texts, dim=self.settings.vector_dim)
        records = [
            (int(memories[i]["id"]), self.memory_db.serialize_vector(vectors[i]), float(norms[i]))
            for i in range(len(memories))
        ]
        self.memory_db.replace_memory_vectors(records)
        self.memory_db.replace_memory_idf(idf)
        return {"memories": len(memories), "vector_features": len(idf)}

    def rebuild_book_vectors(self) -> dict:
        rows = self.book_db.all_chunks()
        if not rows:
            self.book_db.replace_chunk_vectors([])
            self.book_db.replace_idf({})
            return {"chunks": 0, "vector_features": 0}

        texts = [str(r["content"]) for r in rows]
        vectors, norms, idf = build_sparse_tfidf(texts, dim=self.settings.vector_dim)
        records = [
            (int(rows[i]["id"]), self.book_db.serialize_vector(vectors[i]), float(norms[i]))
            for i in range(len(rows))
        ]
        self.book_db.replace_chunk_vectors(records)
        self.book_db.replace_idf(idf)
        return {"chunks": len(rows), "vector_features": len(idf)}

    def remember(
        self,
        content: str,
        kind: str = "manual",
        source: str = "",
        tags: str = "",
        reindex: bool = True,
    ) -> int:
        memory_id = self.memory_db.add_memory(kind=kind, content=content, source=source, tags=tags)
        if reindex:
            self.rebuild_memory_vectors()
        return memory_id

    @staticmethod
    def _rank_to_score(rank_pos: int) -> float:
        return 1.0 / (1.0 + rank_pos)

    def _book_vector_cache_paths(self, scope: str = "legacy") -> tuple[Path, Path, Path]:
        safe_scope = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(scope or "legacy"))[:80] or "legacy"
        cache_dir = self.settings.memory_dir / "cache"
        return (
            cache_dir / f"book_vectors_{safe_scope}_t_dense_v1.npy",
            cache_dir / f"book_vectors_{safe_scope}_chunk_ids_v1.npy",
            cache_dir / f"book_vectors_{safe_scope}_dense_v1.meta.json",
        )

    @staticmethod
    def _fast_json_loads(payload: str):
        try:
            import orjson

            return orjson.loads(payload)
        except Exception:
            return json.loads(payload)

    @staticmethod
    def _book_vector_cache_enabled() -> bool:
        return os.getenv("DESTINY_DISABLE_BOOK_VECTOR_CACHE", "").strip().lower() not in {
            "1",
            "true",
            "yes",
            "y",
            "on",
        }

    @staticmethod
    def _book_vector_cache_signature_matches(meta: dict, signature: dict, vector_dim: int) -> bool:
        return (
            int(meta.get("cache_version") or 0) == 1
            and int(meta.get("vector_dim") or 0) == int(vector_dim)
            and meta.get("signature") == signature
        )

    def _load_or_build_book_vector_cache(self, scope: str):
        if not self._book_vector_cache_enabled():
            return None
        try:
            import numpy as np
        except Exception:
            return None

        matrix_path, ids_path, meta_path = self._book_vector_cache_paths(scope)
        try:
            signature = self.book_db.vector_store_signature(scope)
        except Exception:
            return None

        if matrix_path.exists() and ids_path.exists() and meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if self._book_vector_cache_signature_matches(meta, signature, self.settings.vector_dim):
                    matrix_t = np.load(matrix_path, mmap_mode="r")
                    chunk_ids = np.load(ids_path, mmap_mode="r")
                    if (
                        matrix_t.shape[0] == int(self.settings.vector_dim)
                        and matrix_t.shape[1] == int(signature["vector_count"])
                        and chunk_ids.shape[0] == int(signature["vector_count"])
                    ):
                        return chunk_ids, matrix_t
            except Exception:
                pass

        try:
            matrix_path.parent.mkdir(parents=True, exist_ok=True)
            vector_count = int(signature["vector_count"])
            vector_dim = int(self.settings.vector_dim)
            matrix_t = np.zeros((vector_dim, vector_count), dtype=np.float32)
            chunk_ids = np.zeros(vector_count, dtype=np.int64)

            for row_index, row in enumerate(self.book_db.iter_chunk_vector_light_rows(scope)):
                if row_index >= vector_count:
                    break
                chunk_ids[row_index] = int(row["chunk_id"])
                norm = float(row["norm"]) or 1e-12
                raw_vec = self._fast_json_loads(str(row["vector_json"]))
                for raw_idx, raw_value in raw_vec.items():
                    idx = int(raw_idx)
                    if 0 <= idx < vector_dim:
                        matrix_t[idx, row_index] = float(raw_value) / norm

            tmp_matrix = matrix_path.with_suffix(".npy.tmp")
            tmp_ids = ids_path.with_suffix(".npy.tmp")
            tmp_meta = meta_path.with_suffix(".json.tmp")
            with tmp_matrix.open("wb") as fh:
                np.save(fh, matrix_t, allow_pickle=False)
            with tmp_ids.open("wb") as fh:
                np.save(fh, chunk_ids, allow_pickle=False)
            tmp_meta.write_text(
                json.dumps(
                    {
                        "cache_version": 1,
                        "vector_dim": vector_dim,
                        "signature": signature,
                        "matrix_shape": [int(matrix_t.shape[0]), int(matrix_t.shape[1])],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            os.replace(tmp_matrix, matrix_path)
            os.replace(tmp_ids, ids_path)
            os.replace(tmp_meta, meta_path)
            return np.load(ids_path, mmap_mode="r"), np.load(matrix_path, mmap_mode="r")
        except Exception:
            return None

    def _vector_candidates_books_from_cache(
        self,
        query: str,
        limit: int,
        q_vec: dict[int, float],
        q_norm: float,
    ) -> list[tuple[int, float, dict]]:
        scope = self._book_vector_scope_from_env()
        cached = self._load_or_build_book_vector_cache(scope)
        if cached is None:
            return []
        try:
            import numpy as np
        except Exception:
            return []

        chunk_ids, matrix_t = cached
        if not q_vec or q_norm <= 0:
            return []
        q_indices = np.array(list(q_vec.keys()), dtype=np.int64)
        q_values = np.array([float(q_vec[int(idx)]) for idx in q_indices], dtype=np.float32)
        scores = (q_values @ matrix_t[q_indices, :]) / float(q_norm)
        positive = np.flatnonzero(scores > 0)
        if positive.size == 0:
            return []
        pool_size = min(max(limit * 10, 120), int(positive.size))
        if positive.size > pool_size:
            candidate_positions = positive[np.argpartition(scores[positive], -pool_size)[-pool_size:]]
        else:
            candidate_positions = positive
        ordered_positions = candidate_positions[np.argsort(scores[candidate_positions])[::-1]]
        top = float(scores[ordered_positions[0]])
        floor = max(0.05, top * 0.55)
        selected_positions: list[int] = []
        for pos in ordered_positions:
            if float(scores[pos]) < floor:
                continue
            selected_positions.append(int(pos))
            if len(selected_positions) >= limit:
                break

        selected_ids = [int(chunk_ids[pos]) for pos in selected_positions]
        chunk_rows = self.book_db.chunk_rows_by_ids(selected_ids)
        results: list[tuple[int, float, dict]] = []
        for pos, cid in zip(selected_positions, selected_ids):
            row = chunk_rows.get(cid)
            if row is None:
                continue
            title = str(row["title"])
            domain, _ = self._source_domain_weight(query, str(row["source_path"]), title)
            results.append(
                (
                    cid,
                    float(scores[pos]),
                    {
                        "source": str(row["source_path"]),
                        "title": title,
                        "content": str(row["content"]),
                        "chunk_index": int(row["chunk_index"]),
                        "citation": f"{title}#{int(row['chunk_index'])}",
                        "domain": domain,
                        "vector_scope": scope,
                        "retrieval_channel": "vector",
                    },
                )
            )
        return results

    def _vector_candidates_books(self, query: str, limit: int) -> list[tuple[int, float, dict]]:
        scope = self._book_vector_scope_from_env()
        scope_info = self.book_db.book_vector_scope_info(scope)
        actual_scope = str(scope_info.get("scope") or scope)
        storage_mode = str(scope_info.get("storage_mode") or "legacy")
        idf = self.book_db.load_idf(actual_scope)
        if not idf:
            return []
        q_vec, q_norm = encode_query(query, idf, dim=self.settings.vector_dim)
        cached = self._vector_candidates_books_from_cache(query, limit, q_vec, q_norm)
        if cached:
            return cached

        top_pool = max(limit * 10, 120)
        heap: list[tuple[float, int]] = []
        for row in self.book_db.iter_chunk_vector_light_rows(actual_scope):
            vec = self.book_db.deserialize_vector(str(row["vector_json"]))
            score = cosine_sparse(q_vec, q_norm, vec, float(row["norm"]))
            if score > 0:
                cid = int(row["chunk_id"])
                if len(heap) < top_pool:
                    heapq.heappush(heap, (float(score), cid))
                else:
                    heapq.heappushpop(heap, (float(score), cid))
        if not heap:
            return []
        scored_pairs = sorted(heap, key=lambda x: x[0], reverse=True)
        top = scored_pairs[0][0]
        floor = max(0.05, top * 0.55)
        selected = [(cid, score) for score, cid in scored_pairs if score >= floor][:limit]
        chunk_rows = self.book_db.chunk_rows_by_ids([cid for cid, _ in selected])
        scored: list[tuple[int, float, dict]] = []
        for cid, score in selected:
            row = chunk_rows.get(cid)
            if row is None:
                continue
            title = str(row["title"])
            domain, _ = self._source_domain_weight(query, str(row["source_path"]), title)
            scored.append(
                (
                    cid,
                    score,
                    {
                        "source": str(row["source_path"]),
                        "title": title,
                        "content": str(row["content"]),
                        "chunk_index": int(row["chunk_index"]),
                        "citation": f"{title}#{int(row['chunk_index'])}",
                        "domain": domain,
                        "vector_scope": actual_scope,
                        "vector_storage_mode": storage_mode,
                    },
                )
            )
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:limit]

    def _vector_candidates_memories(self, query: str, limit: int) -> list[tuple[int, float, dict]]:
        idf = self.memory_db.load_memory_idf()
        if not idf:
            return []
        q_vec, q_norm = encode_query(query, idf, dim=self.settings.vector_dim)
        rows = self.memory_db.memory_vector_rows()
        scored: list[tuple[int, float, dict]] = []
        for row in rows:
            vec = self.memory_db.deserialize_vector(str(row["vector_json"]))
            score = cosine_sparse(q_vec, q_norm, vec, float(row["norm"]))
            if score > 0:
                kind = str(row["kind"])
                title = str(row["tags"] or row["kind"])
                content = str(row["content"])
                if self._is_internal_memory(kind=kind, title=title, content=content):
                    continue
                scored.append(
                    (
                        int(row["id"]),
                        score,
                        {
                            "source": str(row["source"]),
                            "title": title,
                            "content": content,
                        },
                    )
                )
        scored.sort(key=lambda x: x[1], reverse=True)
        if not scored:
            return []
        top = scored[0][1]
        floor = max(0.08, top * 0.45)
        return [s for s in scored if s[1] >= floor][:limit]

    def hybrid_search(self, query: str, top_k: int = 8, min_book_hits: int | None = None) -> list[SearchResult]:
        candidate_limit = max(top_k * 4, 20)

        merged: dict[tuple[str, int], dict] = {}

        book_lex = self._lexical_candidates_books(query, candidate_limit)
        book_vector_candidates: list[tuple[int, float, dict]] = []
        for cid, lex_score, meta in book_lex:
            domain, _ = self._source_domain_weight(query, meta["source"], meta["title"])
            key = ("book", cid)
            item = merged.setdefault(
                key,
                {
                    "type": "book",
                    "id": cid,
                    "source": meta["source"],
                    "title": meta["title"],
                    "content": meta["content"],
                    "chunk_index": meta.get("chunk_index"),
                    "citation": meta.get("citation", ""),
                    "domain": meta.get("domain") or domain,
                    "retrieval_channel": "lexical",
                    "vector_scope": "",
                    "vec": 0.0,
                    "lex": 0.0,
                },
            )
            item["lex"] = max(item["lex"], float(lex_score))

        mem_lex = self._lexical_candidates_memories(query, candidate_limit)
        for mid, lex_score, meta in mem_lex:
            key = ("memory", mid)
            item = merged.setdefault(
                key,
                {
                    "type": "memory",
                    "id": mid,
                    "source": meta["source"],
                    "title": meta["title"] or "memory",
                    "content": meta["content"],
                    "chunk_index": None,
                    "citation": "",
                    "vec": 0.0,
                    "lex": 0.0,
                },
            )
            item["lex"] = max(item["lex"], float(lex_score))

        enable_full_book_vector = os.getenv("DESTINY_ENABLE_FULL_BOOK_VECTOR_SCAN", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "y",
            "on",
        }
        enable_book_vector_refinement = os.getenv("DESTINY_ENABLE_BOOK_VECTOR_REFINEMENT", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "y",
            "on",
        }
        required_book_hits = self.settings.min_book_hits if min_book_hits is None else max(0, int(min_book_hits))
        should_scan_book_vectors = enable_full_book_vector and (
            enable_book_vector_refinement or len(book_lex) < max(1, required_book_hits)
        )
        if should_scan_book_vectors:
            book_vector_candidates = self._vector_candidates_books(query, candidate_limit)
            if book_lex:
                lexical_book_ids = {cid for cid, _, _ in book_lex}
                for cid, vec_score, _ in book_vector_candidates:
                    key = ("book", cid)
                    if cid in lexical_book_ids and key in merged:
                        merged[key]["vec"] = max(merged[key]["vec"], float(vec_score))
                        merged[key]["retrieval_channel"] = "hybrid"
                        merged[key]["vector_scope"] = self._book_vector_scope_from_env()
            else:
                for cid, vec_score, meta in book_vector_candidates:
                    key = ("book", cid)
                    item = merged.setdefault(
                        key,
                        {
                            "type": "book",
                            "id": cid,
                            "source": meta["source"],
                            "title": meta["title"],
                            "content": meta["content"],
                            "chunk_index": meta.get("chunk_index"),
                            "citation": meta.get("citation", ""),
                            "domain": meta.get("domain") or self.classify_source_domain(meta["source"], meta["title"]),
                            "retrieval_channel": "vector",
                            "vector_scope": meta.get("vector_scope") or self._book_vector_scope_from_env(),
                            "vec": 0.0,
                            "lex": 0.0,
                        },
                    )
                    item["vec"] = max(item["vec"], float(vec_score))

        for mid, vec_score, meta in self._vector_candidates_memories(query, candidate_limit):
            key = ("memory", mid)
            item = merged.setdefault(
                key,
                {
                    "type": "memory",
                    "id": mid,
                    "source": meta["source"],
                    "title": meta["title"],
                    "content": meta["content"],
                    "chunk_index": None,
                    "citation": "",
                    "vec": 0.0,
                    "lex": 0.0,
                },
            )
            item["vec"] = max(item["vec"], float(vec_score))

        results: list[SearchResult] = []
        for item in merged.values():
            source_boost = 0.08 if item["type"] == "book" and required_book_hits > 0 else 0.0
            domain = str(item.get("domain") or "")
            domain, domain_boost = (
                self._source_domain_weight(query, item.get("source", ""), item.get("title", ""))
                if item["type"] == "book"
                else ("", 0.0)
            )
            title_text = str(item.get("title") or "")
            source_text = str(item.get("source") or "")
            memory_boost = (
                0.14
                if item["type"] == "memory"
                and (
                    "langmem" in title_text
                    or "mem0" in title_text
                    or source_text.startswith("langmem")
                )
                else 0.0
            )
            score = (
                self.settings.hybrid_alpha * item["vec"]
                + (1.0 - self.settings.hybrid_alpha) * item["lex"]
                + source_boost
                + domain_boost
                + memory_boost
            )
            results.append(
                SearchResult(
                    item_type=item["type"],
                    item_id=int(item["id"]),
                    source=item["source"],
                    title=item["title"],
                    content=item["content"],
                    score=score,
                    vector_score=float(item["vec"]),
                    lexical_score=float(item["lex"]),
                    chunk_index=(
                        int(item["chunk_index"]) if item.get("chunk_index") is not None else None
                    ),
                    citation=str(item.get("citation") or ""),
                    domain=domain,
                    vector_scope=str(item.get("vector_scope") or ""),
                    retrieval_channel=str(item.get("retrieval_channel") or ""),
                )
            )

        results.sort(key=lambda r: r.score, reverse=True)

        selected: list[SearchResult] = []
        seen: set[tuple[str, int]] = set()

        book_first = [r for r in results if r.item_type == "book"]
        for r in book_first[:required_book_hits]:
            selected.append(r)
            seen.add((r.item_type, r.item_id))

        for r in results:
            key = (r.item_type, r.item_id)
            if key in seen:
                continue
            selected.append(r)
            seen.add(key)
            if len(selected) >= top_k:
                break

        final = selected[:top_k]
        if hasattr(self.book_db, "book_vector_scope_info"):
            vector_scope_info = self.book_db.book_vector_scope_info(self._book_vector_scope_from_env())
        else:
            vector_scope_info = {
                "scope": self._book_vector_scope_from_env(),
                "storage_mode": "unknown",
                "vector_count": 0,
                "idf_count": 0,
                "max_chunk_id": 0,
                "metadata": {},
            }
        domain_policy = self.retrieval_domain_policy(query)
        self.last_retrieval_debug = {
            "query": query,
            "top_k": int(top_k),
            "candidate_limit": int(candidate_limit),
            "domain_policy": domain_policy,
            "book_vector_scope": vector_scope_info,
            "full_book_vector_scan_env": bool(enable_full_book_vector),
            "book_vector_refinement_env": bool(enable_book_vector_refinement),
            "full_book_vector_scan_enabled": bool(should_scan_book_vectors),
            "required_book_hits": int(required_book_hits),
            "lexical_book_candidates": len(book_lex),
            "lexical_memory_candidates": len(mem_lex),
            "vector_book_candidates": len(book_vector_candidates),
            "merged_candidates": len(merged),
            "selected_count": len(final),
            "selected_book_count": sum(1 for r in final if r.item_type == "book"),
            "selected_memory_count": sum(1 for r in final if r.item_type == "memory"),
        }
        return final
