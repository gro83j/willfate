from __future__ import annotations

import html
import json
import re
import time
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from urllib.error import HTTPError


ROOT = Path(__file__).resolve().parents[1]
OUT_JSON = ROOT / "static" / "hexagrams.json"
OUT_TXT = ROOT / "static" / "hexagrams.txt"
CACHE = ROOT / "scripts" / ".wikisource-cache"
SOURCE = "https://zh.wikisource.org/zh-hans/\u5468\u6613"

HEXAGRAMS = [
    ("\u4e7e", "\u4e7e\u4e3a\u5929"),
    ("\u5764", "\u5764\u4e3a\u5730"),
    ("\u5c6f", "\u6c34\u96f7\u5c6f"),
    ("\u8499", "\u5c71\u6c34\u8499"),
    ("\u9700", "\u6c34\u5929\u9700"),
    ("\u8a1f", "\u5929\u6c34\u8bbc"),
    ("\u5e2b", "\u5730\u6c34\u5e08"),
    ("\u6bd4", "\u6c34\u5730\u6bd4"),
    ("\u5c0f\u755c", "\u98ce\u5929\u5c0f\u755c"),
    ("\u5c65", "\u5929\u6cfd\u5c65"),
    ("\u6cf0", "\u5730\u5929\u6cf0"),
    ("\u5426", "\u5929\u5730\u5426"),
    ("\u540c\u4eba", "\u5929\u706b\u540c\u4eba"),
    ("\u5927\u6709", "\u706b\u5929\u5927\u6709"),
    ("\u8b19", "\u5730\u5c71\u8c26"),
    ("\u8c6b", "\u96f7\u5730\u8c6b"),
    ("\u96a8", "\u6cfd\u96f7\u968f"),
    ("\u8831", "\u5c71\u98ce\u86ca"),
    ("\u81e8", "\u5730\u6cfd\u4e34"),
    ("\u89c0", "\u98ce\u5730\u89c2"),
    ("\u566c\u55d1", "\u706b\u96f7\u566c\u55d1"),
    ("\u8cc1", "\u5c71\u706b\u8d32"),
    ("\u525d", "\u5c71\u5730\u5265"),
    ("\u5fa9", "\u5730\u96f7\u590d"),
    ("\u65e0\u5984", "\u5929\u96f7\u65e0\u5984"),
    ("\u5927\u755c", "\u5c71\u5929\u5927\u755c"),
    ("\u9824", "\u5c71\u96f7\u9890"),
    ("\u5927\u904e", "\u6cfd\u98ce\u5927\u8fc7"),
    ("\u574e", "\u574e\u4e3a\u6c34"),
    ("\u96e2", "\u79bb\u4e3a\u706b"),
    ("\u54b8", "\u6cfd\u5c71\u54b8"),
    ("\u6052", "\u96f7\u98ce\u6052"),
    ("\u906f", "\u5929\u5c71\u9041"),
    ("\u5927\u58ef", "\u96f7\u5929\u5927\u58ee"),
    ("\u6649", "\u706b\u5730\u664b"),
    ("\u660e\u5937", "\u5730\u706b\u660e\u5937"),
    ("\u5bb6\u4eba", "\u98ce\u706b\u5bb6\u4eba"),
    ("\u777d", "\u706b\u6cfd\u777d"),
    ("\u8e47", "\u6c34\u5c71\u8e47"),
    ("\u89e3", "\u96f7\u6c34\u89e3"),
    ("\u640d", "\u5c71\u6cfd\u635f"),
    ("\u76ca", "\u98ce\u96f7\u76ca"),
    ("\u592c", "\u6cfd\u5929\u592c"),
    ("\u59e4", "\u5929\u98ce\u59e4"),
    ("\u8403", "\u6cfd\u5730\u8403"),
    ("\u5347", "\u5730\u98ce\u5347"),
    ("\u56f0", "\u6cfd\u6c34\u56f0"),
    ("\u4e95", "\u6c34\u98ce\u4e95"),
    ("\u9769", "\u6cfd\u706b\u9769"),
    ("\u9f0e", "\u706b\u98ce\u9f0e"),
    ("\u9707", "\u9707\u4e3a\u96f7"),
    ("\u826e", "\u826e\u4e3a\u5c71"),
    ("\u6f38", "\u98ce\u5c71\u6e10"),
    ("\u6b78\u59b9", "\u96f7\u6cfd\u5f52\u59b9"),
    ("\u8c50", "\u96f7\u706b\u4e30"),
    ("\u65c5", "\u706b\u5c71\u65c5"),
    ("\u5dfd", "\u5dfd\u4e3a\u98ce"),
    ("\u514c", "\u5151\u4e3a\u6cfd"),
    ("\u6e19", "\u98ce\u6c34\u6da3"),
    ("\u7bc0", "\u6c34\u6cfd\u8282"),
    ("\u4e2d\u5b5a", "\u98ce\u6cfd\u4e2d\u5b5a"),
    ("\u5c0f\u904e", "\u96f7\u5c71\u5c0f\u8fc7"),
    ("\u65e2\u6fdf", "\u6c34\u706b\u65e2\u6d4e"),
    ("\u672a\u6fdf", "\u706b\u6c34\u672a\u6d4e"),
]


def fetch_page(page: str) -> str:
    CACHE.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE / f"{quote(page, safe='')}.html"
    if cache_file.exists():
        return cache_file.read_text(encoding="utf-8")

    url = (
        "https://zh.wikisource.org/w/api.php?action=parse&prop=text&format=json&variant=zh-hans&page="
        + quote(page)
    )
    payload = None
    for attempt in range(6):
        req = Request(url, headers={"User-Agent": "MingliBridge/1.0"})
        try:
            with urlopen(req, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except HTTPError as exc:
            if exc.code != 429 or attempt == 5:
                raise
            time.sleep(2.5 + attempt * 2.0)
    if "parse" not in payload:
        raise RuntimeError(f"Wikisource page not found: {page}")
    page_html = payload["parse"]["text"]["*"]
    cache_file.write_text(page_html, encoding="utf-8")
    time.sleep(0.45)
    return page_html


def clean(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", "", fragment)
    text = html.unescape(text)
    return re.sub(r"\\s+", "", text)


def line_entries(page_html: str) -> list[dict[str, str]]:
    blue_items = [clean(item) for item in re.findall(r'<span style="color:blue">(.*?)</span>', page_html, re.S)]
    entries: list[dict[str, str]] = []
    for item in blue_items:
        match = re.match(r"^(\u521d[\u4e5d\u516d]|[\u4e5d\u516d][\u4e8c\u4e09\u56db\u4e94]|\u4e0a[\u4e5d\u516d])[\uff1a\uff0c](.+)$", item)
        if match:
            entries.append({"line": match.group(1), "text": match.group(2)})
    if len(entries) < 6:
        raise RuntimeError(f"Expected six line statements, got {len(entries)}")
    return entries[:6]


def main() -> None:
    data = []
    for index, (page_name, display_name) in enumerate(HEXAGRAMS):
        page_html = fetch_page(f"\u5468\u6613/{page_name}")
        data.append(
            {
                "index": index + 1,
                "name": display_name,
                "shortName": page_name,
                "symbolCodePoint": 0x4DC0 + index,
                "source": f"https://zh.wikisource.org/zh-hans/\u5468\u6613/{quote(page_name)}",
                "lines": line_entries(page_html),
            }
        )
    line_count = sum(len(item["lines"]) for item in data)
    if len(data) != 64 or line_count != 384:
        raise RuntimeError(f"Expected 64 hexagrams / 384 lines, got {len(data)} / {line_count}")
    OUT_JSON.write_text(
        json.dumps({"source": SOURCE, "hexagrams": data}, ensure_ascii=False, indent=2) + "\
",
        encoding="utf-8",
    )
    text_lines = [
        "# Mingli Chat hexagram line statements",
        "# Source: https://zh.wikisource.org/zh-hans/\u5468\u6613",
        "# Format: 卦序|卦名|Unicode卦象|爻位|爻辞",
    ]
    for item in data:
        symbol = chr(int(item["symbolCodePoint"]))
        for line in item["lines"]:
            text_lines.append(f"{item['index']}|{item['name']}|{symbol}|{line['line']}|{line['text']}")
    OUT_TXT.write_text("\n".join(text_lines) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {"ok": True, "hexagrams": len(data), "lines": line_count, "json": str(OUT_JSON), "txt": str(OUT_TXT)},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
