from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from fortune_agents import DestinyStudioAgentSystem, load_settings
from fortune_agents.doctor import build_doctor_report
from fortune_agents.memory_extractor import LangMemStyleExtractor
from graph.adapters.subject_router import (
    ROUTING_POLICY_MODES,
    GRAPH_CONFIG_PATH,
    load_subject_routing_policy,
    save_subject_routing_policy,
)


ROOT = Path(__file__).resolve().parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="WillFate destiny & personal growth agent system")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Initialize empty local databases and directory structure under WILLFATE_HOME (~/.willfate)")
    sub.add_parser("ingest-books", help="Read all books and build persistent hybrid index")
    sub.add_parser("ingest-target-library", help="Ingest target text/PDF book corpus")
    p_audit_target = sub.add_parser("audit-target-library", help="Audit target corpus coverage and citation readiness")
    p_audit_target.add_argument("--no-write", action="store_true", help="Run audit without updating target_library_audit.json")
    sub.add_parser("rebuild-book-vectors", help="Rebuild vector index from existing book chunks")
    sub.add_parser("rebuild-memory-index", help="Rebuild memory vector index")
    sub.add_parser("stats", help="Show memory and book index stats")
    p_doctor = sub.add_parser("doctor", help="Run production-readiness checks without ask/chat")
    p_doctor.add_argument("--full", action="store_true", help="Include encoding and golden retrieval checks")
    sub.add_parser("doctor-full", help="Alias for doctor --full")
    sub.add_parser("corpus-extraction-health", help="Check corpus extraction outcomes separately from OCR runtime")
    p_encoding = sub.add_parser("encoding-doctor", help="Scan source/config text files for decode errors and mojibake markers")
    p_encoding.add_argument("--max-files", type=int, default=400)
    sub.add_parser("golden-queries", help="Run small retrieval golden-query checks")
    p_pre_snapshot = sub.add_parser("pre-upgrade-snapshot", help="Copy source/config snapshot before risky upgrades")
    p_pre_snapshot.add_argument("--out-dir", default="")
    sub.add_parser("ocr-health", help="Check OCR backend readiness")
    sub.add_parser("llm-health", help="Check LLM backend readiness")
    sub.add_parser("personalization-health", help="Check Graphiti/DeepEval/Langfuse personalization stack")
    sub.add_parser("governance-health", help="Check P0 method readiness and direct-reading contract governance")
    sub.add_parser("external-corpus-governance", help="Show P2 external corpus usage policy and manifest gate")
    sub.add_parser("graph-health", help="Check Neo4j graph V1 and book vector adapter health")
    sub.add_parser("graph-init", help="Apply graph V1 constraints and seed nodes")
    sub.add_parser("book-vector-health", help="Check read-only book vector adapter health")
    sub.add_parser("external-capabilities", help="List configured and candidate external destiny tools")
    sub.add_parser("mcp-health", help="Probe connected external MCP servers")
    sub.add_parser("renhuai-health", help="Check Renhuai offline Ziwei adapter readiness")
    sub.add_parser("eval-set", help="Run local regression checks for verifier and output contracts")

    p_renhuai_profile = sub.add_parser("renhuai-profile-chart", help="Run Renhuai offline Ziwei adapter for a stored profile")
    p_renhuai_profile.add_argument("--profile-id", default="primary")

    p_graph_smoke = sub.add_parser("graph-smoke", help="Run graph V1 smoke tests")
    p_graph_smoke.add_argument("--write-graph", action="store_true")
    p_graph_smoke.add_argument("--test-run-id", default="test-smoke-zhangsan")

    p_graph_cleanup = sub.add_parser("graph-cleanup-test-run", help="Clean graph V1 test run data")
    p_graph_cleanup.add_argument("--test-run-id", default="test-smoke-zhangsan")
    p_graph_cleanup.add_argument("--dry-run", action="store_true")

    p_graph_summary = sub.add_parser("graph-summary-refresh", help="Refresh MemorySummary nodes for a subject")
    p_graph_summary.add_argument("--subject-id", default="user:primary")
    p_graph_summary.add_argument("--dry-run", action="store_true")

    p_graph_claim_audit = sub.add_parser("graph-claim-audit", help="Audit sampled Claim governance")
    p_graph_claim_audit.add_argument("--subject-id", default="user:primary")
    p_graph_claim_audit.add_argument("--limit", type=int, default=20)
    p_graph_claim_audit.add_argument("--include-text", action="store_true")

    p_subject_policy = sub.add_parser("subject-policy", help="Show or set neo4j subject routing")
    subject_policy_sub = p_subject_policy.add_subparsers(dest="subject_policy_command", required=True)
    subject_policy_sub.add_parser("show", help="Show current neo4j subject routing")
    p_subject_policy_set = subject_policy_sub.add_parser("set", help="Set neo4j subject routing mode")
    p_subject_policy_set.add_argument("mode", choices=sorted(ROUTING_POLICY_MODES))
    p_subject_policy_set.add_argument(
        "--test-subjects",
        choices=["on", "off", "keep"],
        default="keep",
        help="Enable or disable reserved Zhangsan/Lisi smoke-test subject routing",
    )

    p_book_vector_search = sub.add_parser("book-vector-search", help="Search read-only book vector adapter")
    p_book_vector_search.add_argument("--query", required=True)
    p_book_vector_search.add_argument("--top-k", type=int, default=5)
    p_book_vector_search.add_argument("--file-ext", default="")

    p_divination = sub.add_parser("divination-snapshot", help="Build current-time Taibu divination snapshot")
    p_divination.add_argument("--question", required=True)

    p_profile_get = sub.add_parser("profile-get", help="Get structured profile")
    p_profile_get.add_argument("--profile-id", default="primary")

    p_profile_import = sub.add_parser("profile-import", help="Import structured profile from local memories")
    p_profile_import.add_argument("--profile-id", default="primary")

    p_context_pack = sub.add_parser("context-pack", help="Show current user context pack")
    p_context_pack.add_argument("--profile-id", default="primary")
    p_context_pack.add_argument("--query", default="")

    p_case_review = sub.add_parser("case-review", help="Generate and persist a structured case review")
    p_case_review.add_argument("--question", required=True)
    p_case_review.add_argument("--case-key", default="default")
    p_case_review.add_argument("--profile-id", default="primary")
    p_case_review.add_argument("--top-k", type=int, default=8)

    p_remember = sub.add_parser("remember", help="Save manual memory into long-term store")
    p_remember.add_argument("--text", required=True)
    p_remember.add_argument("--tags", default="")
    p_remember.add_argument("--source", default="manual")

    p_search = sub.add_parser("search", help="Hybrid search only")
    p_search.add_argument("--query", required=True)
    p_search.add_argument("--top-k", type=int, default=8)

    p_ask = sub.add_parser("ask", help="Ask with book+memory hybrid retrieval")
    p_ask.add_argument("--question", required=True)
    p_ask.add_argument("--top-k", type=int, default=8)

    p_ask_img = sub.add_parser("ask-with-image", help="Ask with chart image OCR + hybrid retrieval")
    p_ask_img.add_argument("--question", required=True)
    p_ask_img.add_argument("--image", required=True)
    p_ask_img.add_argument("--top-k", type=int, default=8)

    p_snapshot = sub.add_parser("snapshot", help="Export runtime snapshot JSON")
    p_snapshot.add_argument("--out", default="", help="Output path (defaults to <memory_dir>/snapshot.json)")

    return parser


def _search_min_book_hits(query: str) -> int:
    text = str(query or "")
    personal_markers = [
        "伤心", "委屈", "情绪", "性格", "当前", "最近", "状态",
        "工作", "被批评", "可靠", "计划", "不够深入", "害怕", "担忧",
    ]
    reading_markers = ["八字", "命盘", "解盘", "大运", "流年", "格局", "用神", "紫微"]
    if any(marker in text for marker in personal_markers) and not any(marker in text for marker in reading_markers):
        return 0
    return system_default_min_book_hits()


def system_default_min_book_hits() -> int:
    return 3


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    parser = build_parser()
    args = parser.parse_args()

    if args.command == "subject-policy":
        if args.subject_policy_command == "show":
            policy = load_subject_routing_policy()
        elif args.subject_policy_command == "set":
            test_subjects_enabled = None
            if args.test_subjects == "on":
                test_subjects_enabled = True
            elif args.test_subjects == "off":
                test_subjects_enabled = False
            policy = save_subject_routing_policy(
                mode=args.mode,
                test_subjects_enabled=test_subjects_enabled,
            )
        else:
            raise RuntimeError(f"Unknown subject-policy command: {args.subject_policy_command}")
        print(json.dumps({"path": str(GRAPH_CONFIG_PATH), "neo4j.subject_routing_policy": policy}, ensure_ascii=False, indent=2))
        return

    settings = load_settings()
    if args.command == "init":
        for folder in (
            settings.base_dir,
            settings.books_dir,
            settings.memory_dir,
            settings.memory_dir / "profiles",
            settings.base_dir / "readings",
            settings.base_dir / "charts",
            settings.base_dir / "warmstart",
        ):
            folder.mkdir(parents=True, exist_ok=True)
        system = DestinyStudioAgentSystem(settings)
        try:
            print(json.dumps({
                "initialized": True,
                "home": str(settings.base_dir),
                "memory_db": str(settings.memory_db_path),
                "book_db": str(settings.book_db_path),
                "books_dir": str(settings.books_dir),
                "profiles_dir": str(settings.memory_dir / "profiles"),
                "readings_dir": str(settings.base_dir / "readings"),
                "charts_dir": str(settings.base_dir / "charts"),
            }, ensure_ascii=False, indent=2))
            return
        finally:
            system.close()

    system = DestinyStudioAgentSystem(settings)

    try:
        if args.command == "ingest-books":
            print(json.dumps(system.ingest_books(), ensure_ascii=False, indent=2))
            return
        if args.command == "ingest-target-library":
            print(json.dumps(system.ingest_target_library(), ensure_ascii=False, indent=2))
            return
        if args.command == "audit-target-library":
            print(json.dumps(system.retriever.audit_target_library(no_write=args.no_write), ensure_ascii=False, indent=2))
            return
        if args.command == "rebuild-book-vectors":
            print(json.dumps(system.rebuild_book_vectors(), ensure_ascii=False, indent=2))
            return
        if args.command == "rebuild-memory-index":
            print(json.dumps(system.rebuild_memory_index(), ensure_ascii=False, indent=2))
            return
        if args.command == "stats":
            print(json.dumps(system.stats(), ensure_ascii=False, indent=2))
            return
        if args.command == "doctor":
            print(json.dumps(system.doctor(base_report=build_doctor_report(), full=args.full), ensure_ascii=False, indent=2))
            return
        if args.command == "doctor-full":
            print(json.dumps(system.doctor(base_report=build_doctor_report(), full=True), ensure_ascii=False, indent=2))
            return
        if args.command == "corpus-extraction-health":
            print(json.dumps(system.corpus_extraction_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "encoding-doctor":
            print(json.dumps(system.encoding_doctor(max_files=args.max_files), ensure_ascii=False, indent=2))
            return
        if args.command == "golden-queries":
            print(json.dumps(system.run_golden_queries(), ensure_ascii=False, indent=2))
            return
        if args.command == "pre-upgrade-snapshot":
            out_dir = Path(args.out_dir) if args.out_dir else None
            print(json.dumps(system.pre_upgrade_snapshot(out_dir=out_dir), ensure_ascii=False, indent=2))
            return
        if args.command == "ocr-health":
            print(json.dumps(system.vision.health(), ensure_ascii=False, indent=2))
            return
        if args.command == "llm-health":
            print(json.dumps(system.llm_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "personalization-health":
            print(json.dumps(system.personalization_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "governance-health":
            print(json.dumps(system.governance_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "external-corpus-governance":
            print(json.dumps(system.external_corpus_governance(), ensure_ascii=False, indent=2))
            return
        if args.command == "graph-health":
            print(json.dumps(system.graph_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "book-vector-health":
            print(json.dumps(system.book_vector_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "book-vector-search":
            filters = {"file_ext": args.file_ext} if args.file_ext else {}
            print(json.dumps(system.book_vector_search(query=args.query, top_k=args.top_k, filters=filters), ensure_ascii=False, indent=2))
            return
        if args.command == "graph-init":
            print(json.dumps(system.graph_init(), ensure_ascii=False, indent=2))
            return
        if args.command == "graph-smoke":
            print(json.dumps(system.graph_smoke(write_graph=args.write_graph, test_run_id=args.test_run_id), ensure_ascii=False, indent=2))
            return
        if args.command == "graph-cleanup-test-run":
            print(json.dumps(system.graph_cleanup_test_run(test_run_id=args.test_run_id, dry_run=args.dry_run), ensure_ascii=False, indent=2))
            return
        if args.command == "graph-summary-refresh":
            print(json.dumps(system.graph_summary_refresh(subject_id=args.subject_id, dry_run=args.dry_run), ensure_ascii=False, indent=2))
            return
        if args.command == "graph-claim-audit":
            print(json.dumps(system.graph_claim_audit(subject_id=args.subject_id, limit=args.limit, include_text=args.include_text), ensure_ascii=False, indent=2))
            return
        if args.command == "external-capabilities":
            print(json.dumps(system.external_capabilities(), ensure_ascii=False, indent=2))
            return
        if args.command == "mcp-health":
            print(json.dumps(system.mcp_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "renhuai-health":
            print(json.dumps(system.renhuai_health(), ensure_ascii=False, indent=2))
            return
        if args.command == "renhuai-profile-chart":
            print(json.dumps(system.renhuai_profile_chart(profile_id=args.profile_id), ensure_ascii=False, indent=2))
            return
        if args.command == "divination-snapshot":
            print(json.dumps(system.divination_snapshot(args.question), ensure_ascii=False, indent=2))
            return
        if args.command == "eval-set":
            print(json.dumps(system.run_evaluation_set(), ensure_ascii=False, indent=2))
            return
        if args.command == "profile-get":
            print(json.dumps(system.get_profile(profile_id=args.profile_id), ensure_ascii=False, indent=2))
            return
        if args.command == "profile-import":
            print(json.dumps(system.import_profile_from_memory(profile_id=args.profile_id), ensure_ascii=False, indent=2))
            return
        if args.command == "context-pack":
            pack = system.context_builder.build(
                profile_id=args.profile_id,
                query=args.query,
                graph_context=system.graphiti.recent_context(args.query, limit=6),
            )
            print(json.dumps(pack.to_dict(), ensure_ascii=False, indent=2))
            return
        if args.command == "case-review":
            print(json.dumps(system.review_case(question=args.question, case_key=args.case_key, profile_id=args.profile_id, top_k=args.top_k), ensure_ascii=False, indent=2))
            return
        if args.command == "remember":
            memory_id = system.remember(text=args.text, tags=args.tags, source=args.source)
            print(json.dumps({"memory_id": memory_id}, ensure_ascii=False, indent=2))
            return
        if args.command == "search":
            hits = system.retriever.hybrid_search(args.query, top_k=args.top_k, min_book_hits=_search_min_book_hits(args.query))
            payload = [
                {
                    "type": h.item_type,
                    "source": h.source,
                    "title": h.title,
                    "citation": h.citation,
                    "chunk_index": h.chunk_index,
                    "score": h.score,
                    "snippet": (LangMemStyleExtractor.display_content(h.content) if h.item_type == "memory" else h.content)[:180].replace("\n", " "),
                }
                for h in hits
            ]
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        if args.command == "ask":
            response = system.ask(question=args.question, top_k=args.top_k)
            print(json.dumps(system.to_dict(response), ensure_ascii=False, indent=2))
            return
        if args.command == "ask-with-image":
            response = system.ask(question=args.question, image_path=args.image, top_k=args.top_k)
            print(json.dumps(system.to_dict(response), ensure_ascii=False, indent=2))
            return
        if args.command == "snapshot":
            out = Path(args.out).expanduser() if args.out else settings.memory_dir / "snapshot.json"
            system.export_snapshot(out)
            print(json.dumps({"snapshot": str(out)}, ensure_ascii=False, indent=2))
            return
        raise RuntimeError(f"Unknown command: {args.command}")
    finally:
        system.close()


if __name__ == "__main__":
    main()
