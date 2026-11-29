from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from shutil import which


@dataclass
class OCRResult:
    text: str
    backend: str


class VisionAgent:
    @staticmethod
    def _resolve_tesseract_cmd(pytesseract_module) -> str | None:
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
        return None

    def health(self) -> dict:
        status = {
            "rapidocr": False,
            "pytesseract": False,
            "tesseract_binary": False,
        }

        try:
            import rapidocr_onnxruntime  # noqa: F401

            status["rapidocr"] = True
        except Exception:
            pass

        try:
            import pytesseract

            status["pytesseract"] = True
            cmd = self._resolve_tesseract_cmd(pytesseract)
            if cmd:
                pytesseract.pytesseract.tesseract_cmd = cmd
                status["tesseract_binary"] = True
        except Exception:
            pass

        return status

    def extract_text(self, image_path: str) -> OCRResult:
        img = Path(image_path)
        if not img.exists():
            raise FileNotFoundError(f"Image not found: {image_path}")

        rapid = self._try_rapidocr(img)
        if rapid is not None:
            return rapid

        tesseract = self._try_tesseract(img)
        if tesseract is not None:
            return tesseract

        raise RuntimeError(
            "No OCR backend available. "
            f"Current status={self.health()}. Install pytesseract and Tesseract OCR binary "
            "(or RapidOCR on compatible Python)."
        )

    @staticmethod
    def _try_rapidocr(img: Path) -> OCRResult | None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception:
            return None

        try:
            engine = RapidOCR()
            result, _ = engine(str(img))
            lines: list[str] = []
            if result:
                for item in result:
                    if not isinstance(item, (list, tuple)) or len(item) < 2:
                        continue
                    text_part = item[1]
                    if isinstance(text_part, (list, tuple)):
                        text_part = text_part[0] if text_part else ""
                    text = str(text_part).strip()
                    if text:
                        lines.append(text)
            text = "\n".join(lines).strip()
            return OCRResult(text=text, backend="rapidocr")
        except Exception:
            return None

    @staticmethod
    def _try_tesseract(img: Path) -> OCRResult | None:
        try:
            import pytesseract
            from PIL import Image
        except Exception:
            return None

        try:
            cmd = VisionAgent._resolve_tesseract_cmd(pytesseract)
            if not cmd:
                return None
            pytesseract.pytesseract.tesseract_cmd = cmd
            text = pytesseract.image_to_string(Image.open(img), lang="chi_sim+eng")
            return OCRResult(text=text.strip(), backend="pytesseract")
        except Exception:
            return None
