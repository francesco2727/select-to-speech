"""OCR Engine using Tesseract CLI"""

import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


logger = logging.getLogger(__name__)

# Spoken when the OCR shortcut is used but Tesseract (or its language packs) is missing.
# Keyed by the voice language codes Kokoro can speak; falls back to English.
OCR_MISSING_MESSAGES: dict[str, str] = {
    "en": "Screen reading is not available. To use it, install Tesseract and its language packs.",
    "it": "La lettura dallo schermo non è disponibile. Per usarla, installa Tesseract e i relativi pacchetti lingua.",
    "es": "La lectura de pantalla no está disponible. Para usarla, instala Tesseract y sus paquetes de idioma.",
    "fr": "La lecture de l'écran n'est pas disponible. Pour l'utiliser, installez Tesseract et ses paquets de langue.",
    "pt": "A leitura de tela não está disponível. Para usá-la, instale o Tesseract e os seus pacotes de idioma.",
    "hi": "स्क्रीन से पढ़ना उपलब्ध नहीं है। इसका उपयोग करने के लिए Tesseract और उसके भाषा पैक इंस्टॉल करें।",
    "ja": "画面の読み上げは利用できません。使用するには、Tesseract と言語パックをインストールしてください。",
    "ko": "화면 읽기를 사용할 수 없습니다. 사용하려면 Tesseract와 언어 팩을 설치하세요.",
    "zh": "屏幕朗读不可用。要使用此功能，请安装 Tesseract 及其语言包。",
}


def ocr_missing_message(language: str) -> str:
    """Return the "install Tesseract" reminder in the given language (English fallback)."""
    return OCR_MISSING_MESSAGES.get(language, OCR_MISSING_MESSAGES["en"])


def _windows_tesseract_candidates() -> list[Path]:
    """Where Tesseract is installed on Windows when it is not on PATH.

    The usual installer (UB Mannheim, also what winget installs) does not add itself
    to PATH.
    """
    candidates: list[Path] = []
    env = os.environ
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if env.get(var):
            candidates.append(Path(env[var]) / "Tesseract-OCR" / "tesseract.exe")
    if env.get("LOCALAPPDATA"):
        local = Path(env["LOCALAPPDATA"])
        candidates.append(local / "Programs" / "Tesseract-OCR" / "tesseract.exe")
        candidates.append(local / "Tesseract-OCR" / "tesseract.exe")
    if env.get("ProgramData"):
        candidates.append(
            Path(env["ProgramData"]) / "chocolatey" / "bin" / "tesseract.exe"
        )
    if env.get("USERPROFILE"):
        scoop = Path(env["USERPROFILE"]) / "scoop"
        candidates.append(scoop / "shims" / "tesseract.exe")
        candidates.append(scoop / "apps" / "tesseract" / "current" / "tesseract.exe")
    return candidates


def find_tesseract() -> Optional[str]:
    """The command that runs Tesseract, or None when it is not installed."""
    if shutil.which("tesseract") is not None:
        return "tesseract"
    if sys.platform == "win32":
        for candidate in _windows_tesseract_candidates():
            if candidate.is_file():
                return str(candidate)
    return None


def run_tesseract(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    """Run Tesseract and capture its output (UTF-8, whatever the system's code page)."""
    command = find_tesseract() or "tesseract"
    kwargs: dict = {}
    if sys.platform == "win32":
        # The daemon has no console: without this a console window would flash
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    return subprocess.run(
        [command, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        **kwargs,
    )


@dataclass(frozen=True)
class OcrWord:
    """A word Tesseract recognised, with its box in the pixels of the image it read."""

    text: str
    left: int
    top: int
    width: int
    height: int
    block: int
    par: int
    line: int
    conf: float

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height


def parse_tsv(tsv: str) -> list[OcrWord]:
    """Words of Tesseract's ``tsv`` output, in reading order; empty boxes are dropped.

    Columns: level page_num block_num par_num line_num word_num left top width
    height conf text. Only level 5 rows are words.
    """
    words: list[OcrWord] = []
    for row in tsv.splitlines():
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        text = cols[11].strip()
        if not text:
            continue
        try:
            block, par, line = int(cols[2]), int(cols[3]), int(cols[4])
            left, top, width, height = (int(c) for c in cols[6:10])
            conf = float(cols[10])
        except ValueError:
            continue
        words.append(OcrWord(text, left, top, width, height, block, par, line, conf))
    return words


class OcrEngine:
    """Extracts text from images using native Tesseract CLI (to keep uv environment lightweight)."""

    def __init__(self, default_languages: str = "ita+eng"):
        self.default_languages = default_languages
        self._available_langs: Optional[set[str]] = None

    def is_available(self) -> bool:
        """Check if tesseract CLI is installed."""
        return find_tesseract() is not None

    def get_available_languages(self) -> set[str]:
        """Check available tesseract language data packs."""
        # Only a non-empty result is cached, so installing Tesseract or a language
        # pack while the daemon runs is picked up without a restart.
        if self._available_langs:
            return self._available_langs

        if not self.is_available():
            return set()

        try:
            res = run_tesseract(["--list-langs"], timeout=3)
            if res.returncode == 0:
                lines = [
                    line.strip() for line in res.stdout.splitlines() if line.strip()
                ]
                # First line is usually "List of available languages (N):"
                langs = {
                    line
                    for line in lines
                    if not line.lower().startswith("list of") and line.lower() != "osd"
                }
                self._available_langs = langs or None
                return langs
        except Exception as e:
            logger.debug(f"Could not list tesseract languages: {e}")

        return set()

    def is_ready(self) -> bool:
        """True when Tesseract is installed with at least one language pack."""
        return self.is_available() and bool(self.get_available_languages())

    def _resolve_lang_flag(self, requested_langs: str) -> Optional[str]:
        """Resolve valid tesseract language string based on installed packs."""
        available = self.get_available_languages()
        if not available:
            return None

        parts = [p.strip() for p in requested_langs.split("+") if p.strip()]
        valid_parts = [p for p in parts if p in available]

        if valid_parts:
            return "+".join(valid_parts)

        # Fallback to 'eng' or 'ita' or first available
        if "eng" in available:
            logger.warning(
                f"Requested Tesseract languages '{requested_langs}' not found, falling back to 'eng'"
            )
            return "eng"
        if "ita" in available:
            logger.warning(
                f"Requested Tesseract languages '{requested_langs}' not found, falling back to 'ita'"
            )
            return "ita"

        fallback = next(iter(available), None)
        logger.warning(
            f"Requested Tesseract languages '{requested_langs}' not found. "
            f"Using installed pack '{fallback}'. Please install tesseract-data-ita tesseract-data-eng."
        )
        return fallback

    def extract_text(
        self, image_path: Path | str, languages: Optional[str] = None
    ) -> str:
        """
        Extract text from an image file using Tesseract CLI.

        Args:
            image_path: Path to the image file
            languages: Language code(s) like 'ita+eng'

        Returns:
            Extracted text string
        """
        if not self.is_available():
            logger.error(
                "Tesseract CLI not found. Please install tesseract and language packs "
                "(run `select-to-speech --check` for the command)"
            )
            return ""

        img_path = Path(image_path)
        if not img_path.exists():
            logger.error(f"Image file not found for OCR: {img_path}")
            return ""

        lang_req = languages or self.default_languages
        lang_flag = self._resolve_lang_flag(lang_req)

        args = [str(img_path), "stdout"]
        if lang_flag:
            args.extend(["-l", lang_flag])

        logger.debug(f"Running Tesseract OCR: tesseract {' '.join(args)}")
        try:
            res = run_tesseract(args, timeout=15)
            if res.returncode != 0:
                logger.warning(
                    f"Tesseract exited with status {res.returncode}: {res.stderr}"
                )

            cleaned = res.stdout.strip()
            logger.info(f"OCR extracted {len(cleaned)} characters from {img_path.name}")
            return cleaned
        except subprocess.TimeoutExpired:
            logger.error("Tesseract OCR timed out")
        except Exception as e:
            logger.error(f"Error running Tesseract OCR: {e}")

        return ""

    def extract_words(
        self, image_path: Path | str, languages: Optional[str] = None
    ) -> list[OcrWord]:
        """Words of an image with their position, block, paragraph and line."""
        if not self.is_available():
            logger.error("Tesseract CLI not found")
            return []

        args = [str(image_path), "stdout"]
        lang_flag = self._resolve_lang_flag(languages or self.default_languages)
        if lang_flag:
            args.extend(["-l", lang_flag])
        args.append("tsv")

        try:
            res = run_tesseract(args, timeout=15)
        except subprocess.TimeoutExpired:
            logger.error("Tesseract OCR timed out")
            return []
        except Exception as e:
            logger.error(f"Error running Tesseract OCR: {e}")
            return []
        if res.returncode != 0:
            logger.warning(f"Tesseract exited with status {res.returncode}: {res.stderr}")
        words = parse_tsv(res.stdout)
        logger.info(f"OCR found {len(words)} words in {Path(image_path).name}")
        return words
