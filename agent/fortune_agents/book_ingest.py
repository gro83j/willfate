from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import io
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import tempfile
import time
from queue import Empty
import zipfile
from shutil import which
from urllib import request

from .config import Settings


def _env_truthy(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "")
    if not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass
class ExtractedBook:
    source_path: str
    title: str
    extension: str
    text: str = ""
    method: str = ""
    ocr_pages: int = 0
    warnings: list[str] = field(default_factory=list)
    error: str = ""


def _item_payload(item: ExtractedBook) -> dict:
    return {
        "source_path": item.source_path,
        "title": item.title,
        "extension": item.extension,
        "text": item.text,
        "method": item.method,
        "ocr_pages": int(item.ocr_pages),
        "warnings": list(item.warnings),
        "error": item.error,
    }


def _item_from_payload(payload: dict) -> ExtractedBook:
    return ExtractedBook(
        source_path=str(payload.get("source_path", "")),
        title=str(payload.get("title", "")),
        extension=str(payload.get("extension", "")),
        text=str(payload.get("text", "")),
        method=str(payload.get("method", "")),
        ocr_pages=int(payload.get("ocr_pages", 0) or 0),
        warnings=list(payload.get("warnings", []) or []),
        error=str(payload.get("error", "")),
    )


def _extract_worker(settings: Settings, file_path: str, out_q) -> None:
    ing = BookIngestor(settings)
    item = ing.extract(Path(file_path))
    out_q.put(_item_payload(item))


class BookIngestor:
    @staticmethod
    def is_usable_ocr_page_text(text: str) -> bool:
        compact = re.sub(r'\s+', '', text or '')
        chinese = len(re.findall(r'[\u4e00-\u9fff]', compact))
        return chinese >= 20 and chinese / max(1, len(compact)) >= 0.5

    SUPPORTED_EXTS = {
        ".txt",
        ".docx",
        ".pdf",
        ".epub",
        ".mobi",
        ".azw3",
        ".djvu",
        ".djv",
        ".jpg",
        ".jpeg",
        ".png",
        ".bmp",
        ".webp",
        ".tif",
        ".tiff",
    }

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.auto_download_tessdata = _env_truthy("DESTINY_AUTO_DOWNLOAD_TESSDATA", default=True)
        self.pdf_ocr_dpi = max(120, int(os.getenv("DESTINY_PDF_OCR_DPI", "240")))
        self.pdf_force_ocr = _env_truthy("DESTINY_PDF_FORCE_OCR", default=False)
        self.pdf_ocr_max_pages = int(os.getenv("DESTINY_PDF_OCR_MAX_PAGES", "0"))
        self.djvu_ocr_max_pages = int(os.getenv("DESTINY_DJVU_OCR_MAX_PAGES", "20"))
        self.djvu_ocr_empty_stop = max(0, int(os.getenv("DESTINY_DJVU_OCR_EMPTY_STOP", "25")))
        self.image_ocr_psm = str(os.getenv("DESTINY_IMAGE_OCR_PSM", "5")).strip() or "5"
        self.image_ocr_threshold = max(120, min(220, int(os.getenv("DESTINY_IMAGE_OCR_THRESHOLD", "178"))))
        self.image_ocr_upscale_min = max(900, int(os.getenv("DESTINY_IMAGE_OCR_UPSCALE_MIN", "1800")))
        self.image_ocr_timeout = max(6, int(os.getenv("DESTINY_IMAGE_OCR_TIMEOUT", "18")))
        self.image_ocr_max_passes = max(1, min(4, int(os.getenv("DESTINY_IMAGE_OCR_MAX_PASSES", "2"))))
        self.image_ocr_max_side = max(1400, int(os.getenv("DESTINY_IMAGE_OCR_MAX_SIDE", "2400")))
        self.pdf_page_ocr_timeout = max(4, int(os.getenv("DESTINY_PDF_PAGE_OCR_TIMEOUT", "9")))
        self.pdf_ocr_empty_stop = max(0, int(os.getenv("DESTINY_PDF_OCR_EMPTY_STOP", "35")))
        self.risky_extract_timeout_sec = max(120, int(os.getenv("DESTINY_RISKY_EXTRACT_TIMEOUT_SEC", "900")))
        self.pdf_timeout_fallback_pages = max(10, int(os.getenv("DESTINY_PDF_TIMEOUT_FALLBACK_PAGES", "120")))
        self.pdf_timeout_fallback_ocr_pages = max(4, int(os.getenv("DESTINY_PDF_TIMEOUT_FALLBACK_OCR_PAGES", "24")))
        self.legacy_tessdata_dir = settings.memory_dir / "tessdata"
        self.tessdata_dir = Path(os.getenv("DESTINY_TESSDATA_DIR", str(settings.memory_dir / "tessdata")))

    @staticmethod
    def _skip_file(path: Path) -> bool:
        if not path.is_file():
            return True
        if any(part.lower() == "__macosx" for part in path.parts):
            return True
        name = path.name
        if name.startswith("._"):
            return True
        if name.endswith(".lnk"):
            return True
        return False

    def discover_source_files(self) -> tuple[list[Path], list[Path]]:
        supported: list[Path] = []
        unsupported: list[Path] = []
        for file_path in self.settings.books_dir.rglob("*"):
            if self._skip_file(file_path):
                continue
            ext = file_path.suffix.lower()
            if ext in self.SUPPORTED_EXTS:
                supported.append(file_path)
            else:
                unsupported.append(file_path)
        priority = {
            ".txt": 0,
            ".docx": 1,
            ".epub": 2,
            ".mobi": 3,
            ".azw3": 3,
            ".jpg": 4,
            ".jpeg": 4,
            ".png": 4,
            ".bmp": 4,
            ".webp": 4,
            ".tif": 4,
            ".tiff": 4,
            ".pdf": 5,
            ".djvu": 6,
            ".djv": 6,
        }
        supported.sort(key=lambda p: (priority.get(p.suffix.lower(), 99), str(p).lower()))
        unsupported.sort(key=lambda p: str(p).lower())
        return supported, unsupported

    @staticmethod
    def _safe_read_text(path: Path) -> str:
        encodings = ["utf-8", "utf-8-sig", "gb18030", "gbk", "big5"]
        for enc in encodings:
            try:
                return path.read_text(encoding=enc)
            except UnicodeDecodeError:
                continue
            except Exception:
                break
        return path.read_text(encoding="utf-8", errors="ignore")

    @staticmethod
    def _normalize_text(text: str) -> str:
        normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
        normalized = normalized.replace("\x00", " ").replace("\ufeff", "")
        normalized = normalized.replace("\u3000", " ")
        char_map = {
            "ﬁ": "fi",
            "ﬂ": "fl",
            "﹒": ".",
            "．": ".",
            "，": "，",
            "。": "。",
            "：": "：",
            "；": "；",
            "！": "！",
            "？": "？",
            "（": "（",
            "）": "）",
        }
        for bad, good in char_map.items():
            normalized = normalized.replace(bad, good)
        normalized = re.sub(r"[\ud800-\udfff]", "", normalized)
        normalized = normalized.encode("utf-8", errors="ignore").decode("utf-8", errors="ignore")
        normalized = re.sub(r"[ \t]+", " ", normalized)
        normalized = re.sub(r"\n{3,}", "\n\n", normalized)
        return normalized.strip()

    @staticmethod
    def _cjk_count(text: str) -> int:
        if not text:
            return 0
        return len(re.findall(r"[\u4e00-\u9fff]", text))

    @staticmethod
    def _resolve_cmd(candidates: list[str]) -> str:
        for name in candidates:
            hit = which(name)
            if hit:
                return hit
            if name.lower().endswith(".exe"):
                exe_name = name
            else:
                exe_name = f"{name}.exe"
            common_dirs = [
                Path(r"C:\Program Files (x86)\DjVuLibre"),
                Path(r"C:\Program Files\DjVuLibre"),
            ]
            for d in common_dirs:
                p = d / exe_name
                if p.exists():
                    return str(p)
        return ""

    @staticmethod
    def _resolve_tesseract_cmd(pytesseract_module) -> str:
        current = str(getattr(pytesseract_module.pytesseract, "tesseract_cmd", "tesseract"))
        if Path(current).exists() or which(current):
            return current
        common_paths = [
            Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
            Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        ]
        for candidate in common_paths:
            if candidate.exists():
                return str(candidate)
        return "tesseract"

    def _read_docx(self, path: Path) -> str:
        from docx import Document

        doc = Document(str(path))
        blocks: list[str] = []
        for para in doc.paragraphs:
            txt = para.text.strip()
            if txt:
                blocks.append(txt)
        for table in doc.tables:
            for row in table.rows:
                cell_texts = [c.text.strip() for c in row.cells if c.text.strip()]
                if cell_texts:
                    blocks.append(" | ".join(cell_texts))
        return "\n".join(blocks).strip()

    def _read_epub(self, path: Path) -> str:
        from bs4 import BeautifulSoup

        html_exts = (".xhtml", ".html", ".htm")
        pieces: list[str] = []
        with zipfile.ZipFile(path, "r") as zf:
            members = sorted(
                [
                    name
                    for name in zf.namelist()
                    if name.lower().endswith(html_exts) and "/__macosx/" not in name.lower()
                ]
            )
            for member in members:
                try:
                    raw = zf.read(member)
                except Exception:
                    continue
                soup = BeautifulSoup(raw, "html.parser")
                text = soup.get_text("\n")
                if text and text.strip():
                    pieces.append(text.strip())
        return "\n\n".join(pieces).strip()

    def _read_mobi_or_azw3(self, path: Path) -> str:
        import mobi
        from bs4 import BeautifulSoup

        tmp_dir = None
        try:
            tmp_dir, converted_path = mobi.extract(str(path))
            converted = Path(converted_path)
            ext = converted.suffix.lower()
            if ext in {".html", ".htm", ".xhtml"}:
                raw = converted.read_bytes()
                soup = BeautifulSoup(raw, "html.parser")
                return soup.get_text("\n").strip()
            if ext == ".epub":
                return self._read_epub(converted)
            if converted.exists():
                return self._safe_read_text(converted)
            return ""
        finally:
            if tmp_dir:
                try:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                except Exception:
                    pass

    def _ensure_cn_tessdata(self) -> tuple[list[str], str]:
        available: list[str] = []
        try:
            import pytesseract

            cmd = self._resolve_tesseract_cmd(pytesseract)
            pytesseract.pytesseract.tesseract_cmd = cmd
            available = list(pytesseract.get_languages(config=""))
        except Exception:
            return [], ""

        needed = ["chi_sim", "chi_tra", "chi_sim_vert", "chi_tra_vert"]
        missing = [lang for lang in needed if lang not in available]
        if not missing:
            return available, ""

        self.tessdata_dir.mkdir(parents=True, exist_ok=True)
        # Migrate existing language files from legacy path with non-ASCII characters.
        if self.legacy_tessdata_dir.exists() and self.legacy_tessdata_dir != self.tessdata_dir:
            for lang in needed:
                src = self.legacy_tessdata_dir / f"{lang}.traineddata"
                dst = self.tessdata_dir / f"{lang}.traineddata"
                if src.exists() and (not dst.exists() or dst.stat().st_size < 1024):
                    try:
                        shutil.copy2(src, dst)
                    except Exception:
                        pass
        for lang in missing:
            dest = self.tessdata_dir / f"{lang}.traineddata"
            if dest.exists() and dest.stat().st_size > 1024:
                continue
            if not self.auto_download_tessdata:
                continue
            url = f"https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/{lang}.traineddata"
            try:
                req = request.Request(url, headers={"User-Agent": "destiny-studio-agent/1.0"})
                with request.urlopen(req, timeout=120) as resp:
                    body = resp.read()
                if body:
                    dest.write_bytes(body)
            except Exception:
                continue

        local_langs: list[str] = []
        for lang in needed:
            if (self.tessdata_dir / f"{lang}.traineddata").exists():
                local_langs.append(lang)
        return available + local_langs, str(self.tessdata_dir)

    def _pick_tesseract_lang(self, *, vertical: bool = True) -> tuple[str, str]:
        available, local_tessdata_dir = self._ensure_cn_tessdata()
        unique = {lang for lang in available}
        lang_order: list[str] = []
        preferred = ("chi_sim_vert", "chi_tra_vert", "chi_sim", "chi_tra") if vertical else ("chi_tra", "chi_sim")
        for lang in preferred:
            if lang in unique:
                lang_order.append(lang)
        if not lang_order:
            lang_order = ["eng"]
        lang = "+".join(lang_order)
        extra = ""
        if local_tessdata_dir:
            extra = f" --tessdata-dir {local_tessdata_dir}"
        return lang, extra

    @staticmethod
    def _ocr_text_score(text: str) -> float:
        if not text:
            return -1.0
        compact = re.sub(r"\s+", "", text)
        if not compact:
            return -1.0
        cjk = len(re.findall(r"[\u4e00-\u9fff]", compact))
        alnum = len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", compact))
        noise = max(0, len(compact) - alnum)
        return cjk * 2.0 + alnum * 0.5 - noise * 0.4

    def _prepare_image_variants(self, image):
        from PIL import ImageOps, ImageFilter

        base = image.convert("L")
        if max(base.size) > self.image_ocr_max_side:
            ratio = self.image_ocr_max_side / float(max(base.size))
            new_size = (max(1, int(base.width * ratio)), max(1, int(base.height * ratio)))
            base = base.resize(new_size)
        if min(base.size) < self.image_ocr_upscale_min:
            ratio = self.image_ocr_upscale_min / float(min(base.size))
            new_size = (int(base.width * ratio), int(base.height * ratio))
            base = base.resize(new_size)

        auto = ImageOps.autocontrast(base)
        denoise = auto.filter(ImageFilter.MedianFilter(size=3))
        binary = auto.point(lambda p: 255 if p >= self.image_ocr_threshold else 0, mode="1").convert("L")

        return [
            ("auto", auto),
            ("denoise", denoise),
            ("binary", binary),
        ]

    def _ocr_image_from_pil(self, image, context: str = "", fast: bool = False) -> tuple[str, list[str]]:
        warnings: list[str] = []
        try:
            import pytesseract
        except Exception as exc:
            return "", [f"OCR backend missing: {exc}"]

        cmd = self._resolve_tesseract_cmd(pytesseract)
        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd

        lang, extra_cfg = self._pick_tesseract_lang(vertical=not fast and self.image_ocr_psm == '5')
        if "chi" not in lang:
            warnings.append("Chinese OCR language not detected; OCR quality may be weak for classical Chinese.")

        best_text = ""
        best_score = -1.0
        variants = self._prepare_image_variants(image)
        if fast:
            attempts = [(variants[0][1], os.getenv('DESTINY_PDF_OCR_PSM', '6'))]
            timeout_sec = min(self.image_ocr_timeout, self.pdf_page_ocr_timeout)
        else:
            attempts = [
                (variants[0][1], self.image_ocr_psm),
                (variants[min(1, len(variants) - 1)][1], "5"),
                (variants[min(2, len(variants) - 1)][1], "11"),
            ][: self.image_ocr_max_passes]
            timeout_sec = self.image_ocr_timeout

        for variant, psm in attempts:
            config = f"--oem 1 --psm {psm}{extra_cfg}"
            try:
                txt = pytesseract.image_to_string(
                    variant,
                    lang=lang,
                    config=config,
                    timeout=timeout_sec,
                ).strip()
            except RuntimeError:
                warnings.append(f"OCR timeout ({timeout_sec}s).")
                continue
            except Exception:
                continue
            score = self._ocr_text_score(txt)
            if score > best_score:
                best_score = score
                best_text = txt
            if score >= 320 and not fast:
                break

        if not best_text.strip() and context:
            warnings.append(f"OCR returned empty text for {context}.")
        return best_text, warnings

    def _read_image(self, path: Path, fast: bool = False) -> tuple[str, str, list[str]]:
        try:
            from PIL import Image
        except Exception as exc:
            return "", "image-ocr-missing", [f"Pillow missing: {exc}"]

        with Image.open(path) as image:
            text, warnings = self._ocr_image_from_pil(image, context=str(path), fast=fast)
        return text, "image-ocr", warnings

    def _ocr_pdf_pages(self, path: Path) -> tuple[str, int, list[str]]:
        warnings: list[str] = []
        try:
            import fitz
            from PIL import Image
        except Exception as exc:
            return "", 0, [f"OCR backend missing: {exc}"]

        text_parts: list[str] = []
        ocr_pages = 0
        empty_streak = 0
        with fitz.open(str(path)) as doc:
            page_total = len(doc)
            limit = page_total if self.pdf_ocr_max_pages <= 0 else min(page_total, self.pdf_ocr_max_pages)
            matrix = fitz.Matrix(self.pdf_ocr_dpi / 72.0, self.pdf_ocr_dpi / 72.0)
            for page_idx in range(limit):
                page = doc[page_idx]
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                image = Image.open(io.BytesIO(pix.tobytes("png")))
                page_text, page_warnings = self._ocr_image_from_pil(
                    image,
                    context=f"{path}#page{page_idx+1}",
                    fast=True,
                )
                warnings.extend(page_warnings)
                if page_text:
                    text_parts.append(page_text)
                    empty_streak = 0
                else:
                    empty_streak += 1
                ocr_pages += 1
                if self.pdf_ocr_empty_stop > 0 and empty_streak >= self.pdf_ocr_empty_stop:
                    warnings.append(
                        f"OCR stopped after {empty_streak} consecutive empty pages at page {page_idx+1}."
                    )
                    break

        return "\n\n".join(text_parts).strip(), ocr_pages, warnings

    def _read_pdf(self, path: Path) -> tuple[str, str, int, list[str]]:
        warnings: list[str] = []
        extracted = ""
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            pages_text: list[str] = []
            for page in reader.pages:
                try:
                    page_text = page.extract_text() or ""
                except Exception:
                    page_text = ""
                if page_text.strip():
                    pages_text.append(page_text.strip())
            extracted = "\n\n".join(pages_text).strip()
        except Exception as exc:
            warnings.append(f"pypdf failed: {exc}")

        enough_plain_text = len(extracted) >= 180 and (self._cjk_count(extracted) >= 60 or len(extracted) >= 1200)
        needs_ocr = self.pdf_force_ocr or not enough_plain_text
        if not needs_ocr:
            return extracted, "pdf-text", 0, warnings

        ocr_text, ocr_pages, ocr_warnings = self._ocr_pdf_pages(path)
        warnings.extend(ocr_warnings)
        if not ocr_text.strip():
            if extracted.strip():
                warnings.append("OCR produced empty text; fallback to extracted text.")
                return extracted, "pdf-text-fallback", ocr_pages, warnings
            return "", "pdf-ocr-empty", ocr_pages, warnings

        if extracted.strip():
            cjk_plain = self._cjk_count(extracted)
            cjk_ocr = self._cjk_count(ocr_text)
            if cjk_plain > 0 and cjk_plain >= int(cjk_ocr * 1.2):
                return extracted, "pdf-text-priority", ocr_pages, warnings
        return ocr_text, "pdf-ocr", ocr_pages, warnings

    def _read_pdf_timeout_fallback(self, path: Path) -> tuple[str, str, int, list[str]]:
        warnings: list[str] = [f"Full PDF extraction timed out; fallback to first {self.pdf_timeout_fallback_pages} pages."]
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            pages_text: list[str] = []
            limit = min(len(reader.pages), self.pdf_timeout_fallback_pages)
            for idx in range(limit):
                try:
                    page_text = reader.pages[idx].extract_text() or ""
                except Exception as exc:
                    warnings.append(f"Fallback page {idx+1} extract failed: {exc}")
                    page_text = ""
                if page_text.strip():
                    pages_text.append(page_text.strip())
            extracted = "\n\n".join(pages_text).strip()
            if extracted:
                return extracted, "pdf-timeout-fallback-partial", 0, warnings
        except Exception as exc:
            warnings.append(f"Fallback PDF text read failed: {exc}")

        try:
            import fitz
            from PIL import Image

            text_parts: list[str] = []
            ocr_pages = 0
            with fitz.open(str(path)) as doc:
                limit = min(len(doc), self.pdf_timeout_fallback_ocr_pages)
                matrix = fitz.Matrix(self.pdf_ocr_dpi / 72.0, self.pdf_ocr_dpi / 72.0)
                for page_idx in range(limit):
                    page = doc[page_idx]
                    pix = page.get_pixmap(matrix=matrix, alpha=False)
                    image = Image.open(io.BytesIO(pix.tobytes("png")))
                    page_text, page_warnings = self._ocr_image_from_pil(
                        image,
                        context=f"{path}#timeout_fallback_page{page_idx+1}",
                        fast=True,
                    )
                    warnings.extend(page_warnings)
                    if page_text.strip():
                        text_parts.append(page_text.strip())
                    ocr_pages += 1
            ocr_text = "\n\n".join(text_parts).strip()
            if ocr_text:
                warnings.append(f"Timeout fallback OCR used for first {ocr_pages} pages.")
                return ocr_text, "pdf-timeout-fallback-ocr", ocr_pages, warnings
        except Exception as exc:
            warnings.append(f"Fallback PDF OCR failed: {exc}")
        return "", "pdf-timeout", 0, warnings

    def _read_djvu_text_cli(self, path: Path) -> tuple[str, list[str]]:
        warnings: list[str] = []
        djvutxt = self._resolve_cmd(["djvutxt"])
        if not djvutxt:
            return "", ["djvutxt not found in PATH."]
        try:
            proc = subprocess.run(
                [djvutxt, str(path)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=240,
            )
            if proc.returncode != 0:
                stderr = (proc.stderr or "").strip()[:240]
                warnings.append(f"djvutxt failed rc={proc.returncode}: {stderr}")
                return "", warnings
            return (proc.stdout or "").strip(), warnings
        except Exception as exc:
            return "", [f"djvutxt exception: {exc}"]

    def _djvu_page_count(self, path: Path) -> int:
        djvused = self._resolve_cmd(["djvused"])
        if not djvused:
            return 0
        try:
            proc = subprocess.run(
                [djvused, str(path), "-e", "n"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=60,
            )
            if proc.returncode != 0:
                return 0
            raw = (proc.stdout or "").strip()
            if raw.isdigit():
                return int(raw)
            m = re.search(r"\d+", raw)
            if m:
                return int(m.group(0))
            return 0
        except Exception:
            return 0

    def _ocr_djvu_with_ddjvu(self, path: Path) -> tuple[str, int, list[str]]:
        warnings: list[str] = []
        ddjvu = self._resolve_cmd(["ddjvu"])
        if not ddjvu:
            return "", 0, ["ddjvu not found in PATH."]

        page_total = self._djvu_page_count(path)
        if page_total <= 0:
            if self.djvu_ocr_max_pages > 0:
                page_total = self.djvu_ocr_max_pages
            else:
                page_total = 400
                warnings.append("Could not detect DJVU page count; fallback to max 400 pages scan.")

        if self.djvu_ocr_max_pages > 0:
            page_total = min(page_total, self.djvu_ocr_max_pages)

        text_parts: list[str] = []
        ocr_pages = 0
        empty_streak = 0
        with tempfile.TemporaryDirectory(prefix="djvu_ocr_") as td:
            tmp_root = Path(td)
            for page_no in range(1, page_total + 1):
                out_img = tmp_root / f"page_{page_no:05d}.tif"
                cmd = [ddjvu, "-format=tiff", f"-page={page_no}", str(path), str(out_img)]
                try:
                    proc = subprocess.run(
                        cmd,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="ignore",
                        timeout=180,
                    )
                except Exception as exc:
                    warnings.append(f"ddjvu exception on page {page_no}: {exc}")
                    break

                if proc.returncode != 0:
                    stderr = (proc.stderr or "").strip()
                    if page_no == 1:
                        warnings.append(f"ddjvu failed rc={proc.returncode}: {stderr[:240]}")
                    break

                if not out_img.exists() or out_img.stat().st_size <= 128:
                    break

                page_text, _, page_warnings = self._read_image(out_img, fast=True)
                warnings.extend(page_warnings)
                if page_text.strip():
                    text_parts.append(page_text)
                    empty_streak = 0
                else:
                    empty_streak += 1
                ocr_pages += 1
                if self.djvu_ocr_empty_stop > 0 and empty_streak >= self.djvu_ocr_empty_stop:
                    warnings.append(
                        f"DJVU OCR stopped after {empty_streak} consecutive empty pages at page {page_no}."
                    )
                    break
        return "\n\n".join(text_parts).strip(), ocr_pages, warnings

    def _read_djvu(self, path: Path) -> tuple[str, str, int, list[str]]:
        text_cli, warnings = self._read_djvu_text_cli(path)
        enough_plain_text = len(text_cli) >= 160 and (self._cjk_count(text_cli) >= 40 or len(text_cli) >= 1200)
        if enough_plain_text:
            return text_cli, "djvu-text", 0, warnings

        ocr_text, ocr_pages, ocr_warnings = self._ocr_djvu_with_ddjvu(path)
        warnings.extend(ocr_warnings)
        if not ocr_text.strip():
            if text_cli.strip():
                return text_cli, "djvu-text-weak", 0, warnings
            if any("not found in PATH" in w for w in warnings):
                return "", "djvu-no-backend", 0, warnings
            return "", "djvu-ocr-empty", ocr_pages, warnings

        if text_cli.strip():
            cjk_plain = self._cjk_count(text_cli)
            cjk_ocr = self._cjk_count(ocr_text)
            if cjk_plain > 0 and cjk_plain >= int(cjk_ocr * 1.2):
                return text_cli, "djvu-text-priority", ocr_pages, warnings
        return ocr_text, "djvu-ocr", ocr_pages, warnings

    def extract(self, path: Path) -> ExtractedBook:
        ext = path.suffix.lower()
        item = ExtractedBook(
            source_path=str(path),
            title=path.stem,
            extension=ext,
        )

        try:
            if ext == ".txt":
                raw = self._safe_read_text(path)
                item.text = self._normalize_text(raw)
                item.method = "txt"
                return item

            if ext == ".docx":
                raw = self._read_docx(path)
                item.text = self._normalize_text(raw)
                item.method = "docx"
                return item

            if ext == ".epub":
                raw = self._read_epub(path)
                item.text = self._normalize_text(raw)
                item.method = "epub"
                return item

            if ext in {".mobi", ".azw3"}:
                raw = self._read_mobi_or_azw3(path)
                item.text = self._normalize_text(raw)
                item.method = ext.lstrip(".")
                return item

            if ext == ".pdf":
                raw, method, ocr_pages, warnings = self._read_pdf(path)
                item.text = self._normalize_text(raw)
                item.method = method
                item.ocr_pages = ocr_pages
                item.warnings.extend(warnings)
                return item

            if ext in {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}:
                raw, method, warnings = self._read_image(path)
                item.text = self._normalize_text(raw)
                item.method = method
                item.warnings.extend(warnings)
                return item

            if ext in {".djvu", ".djv"}:
                raw, method, ocr_pages, warnings = self._read_djvu(path)
                item.text = self._normalize_text(raw)
                item.method = method
                item.ocr_pages = ocr_pages
                item.warnings.extend(warnings)
                if method == "djvu-no-backend":
                    item.error = "DJVU backend unavailable (need djvutxt/ddjvu)."
                return item

            item.error = f"Unsupported extension: {ext}"
            return item
        except Exception as exc:
            item.error = str(exc)
            return item

    def extract_safely(self, path: Path) -> ExtractedBook:
        ext = path.suffix.lower()
        risky_exts = {".pdf", ".djvu", ".djv"}
        if ext not in risky_exts:
            return self.extract(path)

        if self.risky_extract_timeout_sec <= 0:
            return self.extract(path)

        ctx = mp.get_context("spawn")
        out_q = ctx.Queue(maxsize=1)
        proc = ctx.Process(target=_extract_worker, args=(self.settings, str(path), out_q))
        proc.start()
        # Drain before joining: a full pipe can keep the child's queue feeder
        # alive forever even after extraction has successfully completed.
        payload = None
        deadline = time.monotonic() + self.risky_extract_timeout_sec
        try:
            while time.monotonic() < deadline:
                try:
                    payload = out_q.get(timeout=min(0.25, max(0.01, deadline - time.monotonic())))
                    break
                except Empty:
                    if not proc.is_alive():
                        break
            if payload is not None:
                proc.join(5)
                if proc.is_alive():
                    proc.terminate()
                    proc.join(5)
                return _item_from_payload(payload)
        finally:
            out_q.close()
            out_q.join_thread()

        if proc.is_alive():
            proc.terminate()
            proc.join(5)
            timeout_item = ExtractedBook(
                source_path=str(path),
                title=path.stem,
                extension=ext,
                method=f"{ext.lstrip('.')}-timeout",
                error=f"Extraction timeout after {self.risky_extract_timeout_sec}s",
            )
            if ext == ".pdf":
                text, method, ocr_pages, warnings = self._read_pdf_timeout_fallback(path)
                if text.strip():
                    timeout_item.text = self._normalize_text(text)
                    timeout_item.method = method
                    timeout_item.ocr_pages = ocr_pages
                    timeout_item.warnings.extend(warnings)
                    timeout_item.error = ""
                else:
                    timeout_item.warnings.extend(warnings)
            return timeout_item

        proc.join(5)
        if proc.exitcode not in (0, None):
            return ExtractedBook(
                source_path=str(path),
                title=path.stem,
                extension=ext,
                method=f"{ext.lstrip('.')}-subprocess-error",
                error=f"Extractor process exited with code {proc.exitcode}",
            )

        return ExtractedBook(
            source_path=str(path), title=path.stem, extension=ext,
            method=f"{ext.lstrip('.')}-subprocess-empty",
            error="Extractor subprocess returned no payload",
        )
