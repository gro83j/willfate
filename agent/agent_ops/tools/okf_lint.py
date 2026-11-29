from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path


SCHEMA = "willfate.agent_ops.okf_lint.v1"
REQUIRED_FIELDS = ("title", "type", "status", "privacy", "source", "updated")
ALLOWED_PRIVACY = {"public-safe", "internal-safe", "private-redacted"}
TEXT_EXTENSIONS = {".md", ".txt", ".json", ".yaml", ".yml", ".py"}
FORBIDDEN_FILE_EXTENSIONS = {".db", ".sqlite", ".sqlite3", ".docx", ".pdf", ".png", ".jpg", ".jpeg", ".webp"}
SENSITIVE_PATTERNS = {
    "id_number": re.compile(r"\b\d{17}[\dXx]\b"),
    "phone": re.compile(r"\b1[3-9]\d{9}\b"),
    "private_absolute_path": re.compile(
        r"(?:[A-Za-z]:\\[^\s`]+)",
        re.IGNORECASE,
    ),
    "database_artifact": re.compile(r"\b(?:personal_memory|books)\.db\b", re.IGNORECASE),
}
DATE_PATTERN = re.compile(r"(?:19|20)\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}(?:日)?")
BIRTH_CONTEXT_PATTERN = re.compile(r"(?:出生|生辰|生日|birth\s*(?:date|data|profile)?)", re.IGNORECASE)


@dataclass
class Finding:
    path: str
    issue: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "issue": self.issue, "detail": self.detail}


def agent_ops_root() -> Path:
    return Path(__file__).resolve().parents[1]


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    raw = text[4:end]
    body = text[end + 5 :]
    data: dict[str, str] = {}
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data, body


def rel(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root)).replace("\\", "/")
    except ValueError:
        return str(path)


def scan_sensitive_text(path: Path, text: str, root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for name, pattern in SENSITIVE_PATTERNS.items():
        if pattern.search(text):
            findings.append(Finding(rel(path, root), "sensitive_pattern", name))
    for match in DATE_PATTERN.finditer(text):
        window = text[max(0, match.start() - 80) : match.end() + 80]
        if BIRTH_CONTEXT_PATTERN.search(window):
            findings.append(Finding(rel(path, root), "sensitive_pattern", "birth_date"))
            break
    return findings


def lint_wiki(root: Path) -> tuple[list[Finding], list[str]]:
    findings: list[Finding] = []
    checked: list[str] = []
    wiki = root / "wiki"
    if not wiki.exists():
        return [Finding("wiki", "missing_directory", "wiki directory does not exist")], checked

    for path in sorted(wiki.rglob("*")):
        if path.is_dir():
            continue
        checked.append(rel(path, root))
        if path.suffix.lower() in FORBIDDEN_FILE_EXTENSIONS:
            findings.append(Finding(rel(path, root), "forbidden_file_type", path.suffix.lower()))
            continue
        if path.suffix.lower() != ".md":
            findings.append(Finding(rel(path, root), "unexpected_wiki_file", "wiki files must be markdown"))
            continue
        text = path.read_text(encoding="utf-8-sig")
        frontmatter, body = parse_frontmatter(text)
        missing = [field for field in REQUIRED_FIELDS if not frontmatter.get(field)]
        if missing:
            findings.append(Finding(rel(path, root), "missing_frontmatter", ", ".join(missing)))
        privacy = frontmatter.get("privacy", "")
        if privacy and privacy not in ALLOWED_PRIVACY:
            findings.append(Finding(rel(path, root), "invalid_privacy", privacy))
        findings.extend(scan_sensitive_text(path, text, root))
        findings.extend(check_links(path, body, root))
    return findings, checked


def check_links(path: Path, body: str, root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for match in re.finditer(r"\[[^\]]+\]\(([^)]+)\)", body):
        target = match.group(1).strip()
        if not target or re.match(r"^[a-z]+://", target, re.IGNORECASE) or target.startswith("#"):
            continue
        target_path = (path.parent / target.split("#", 1)[0]).resolve()
        if root not in target_path.parents and target_path != root:
            findings.append(Finding(rel(path, root), "link_outside_agent_ops", target))
        elif not target_path.exists():
            findings.append(Finding(rel(path, root), "broken_link", target))
    return findings


def scan_agent_ops_privacy(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        if path.suffix.lower() in FORBIDDEN_FILE_EXTENSIONS:
            findings.append(Finding(rel(path, root), "forbidden_file_type", path.suffix.lower()))
            continue
        if path.suffix.lower() in TEXT_EXTENSIONS:
            try:
                text = path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError:
                findings.append(Finding(rel(path, root), "decode_error", "expected utf-8 text"))
                continue
            findings.extend(scan_sensitive_text(path, text, root))
    return findings


def main(argv: list[str] | None = None) -> int:
    started = time.perf_counter()
    parser = argparse.ArgumentParser(description="Lint WillFate agent_ops OKF-lite wiki and privacy boundary.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)

    root = agent_ops_root()
    wiki_findings, checked = lint_wiki(root)
    privacy_findings = scan_agent_ops_privacy(root)
    seen = {json.dumps(f.to_dict(), sort_keys=True) for f in wiki_findings}
    findings = wiki_findings + [
        f for f in privacy_findings if json.dumps(f.to_dict(), sort_keys=True) not in seen
    ]
    payload = {
        "schema": SCHEMA,
        "ok": not findings,
        "root": str(root),
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "checked": checked,
        "findings": [finding.to_dict() for finding in findings],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("OK" if payload["ok"] else "FAILED")
        for finding in findings:
            print(f"- {finding.path}: {finding.issue}: {finding.detail}")
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
