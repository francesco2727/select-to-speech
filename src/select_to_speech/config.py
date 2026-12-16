"""Configuration management for select-to-speech"""

import os
import sys
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field


def _platform_default(linux: str, windows: str):
    """Default factory for a setting whose default differs on Windows."""
    return lambda: windows if sys.platform == "win32" else linux


# Languages the default Kokoro model speaks (the keys of VoiceConfig.language_models)
_DEFAULT_VOICE_LANGUAGES = ("en", "es", "fr", "hi", "it", "ja", "pt", "zh")


def system_language() -> str:
    """Two-letter language of the session on Linux (``LC_ALL``, ``LC_MESSAGES``, ``LANG``).

    The first of those variables that is set decides, as in the C library; "" when
    none is, or when it names the C/POSIX locale.
    """
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var, "")
        if value:
            code = value.split(".")[0].split("@")[0].split("_")[0].lower()
            return "" if code in ("c", "posix") else code
    return ""


def is_gnome_desktop() -> bool:
    """True in a GNOME session on Linux (``XDG_CURRENT_DESKTOP`` such as ``ubuntu:GNOME``)."""
    if sys.platform == "win32":
        return False
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "")
    return "gnome" in (d.strip().lower() for d in desktops.split(":"))


def _default_voice_language() -> str:
    """The language of the session on Linux, when the default model speaks it; else English.

    Windows keeps Italian, as before.
    """
    if sys.platform == "win32":
        return "it"
    language = system_language()
    return language if language in _DEFAULT_VOICE_LANGUAGES else "en"


def _default_ocr_language() -> str:
    """Tesseract languages: Italian too in an Italian session on Linux, else English only.

    The packages install only the English and Italian Tesseract data.
    """
    if sys.platform == "win32" or system_language() == "it":
        return "ita+eng"
    return "eng"


def _default_trigger_key() -> str:
    """Alt+Esc, except on GNOME, which keeps Alt+Esc to switch windows."""
    return "q" if is_gnome_desktop() else "esc"


class AudioConfig(BaseModel):
    """Audio playback configuration"""

    device_id: Optional[int] = Field(
        None, description="Audio device ID (None for default)"
    )
    speed: float = Field(
        1.0,
        ge=0.5,
        le=3.0,
        description="Speech speed multiplier (the same pace with every engine)",
    )
    pitch: float = Field(1.0, ge=0.5, le=2.0, description="Speech pitch multiplier")
    volume: float = Field(1.0, ge=0.0, le=2.0, description="Audio volume multiplier")
    normalize_volume: bool = Field(
        True, description="Bring every voice to the same loudness"
    )
    sentence_pause: float = Field(
        0.25,
        ge=0.0,
        le=2.0,
        description="Pause after each sentence, in seconds at speed 1",
    )
    bass: float = Field(0.0, ge=-12.0, le=12.0, description="Low tones, in dB")
    treble: float = Field(0.0, ge=-12.0, le=12.0, description="High tones, in dB")
    sound_feedback: bool = Field(True, description="Enable audio earcon feedback tones")
    ducking: bool = Field(True, description="Lower background audio while playing")


class VoiceConfig(BaseModel):
    """Voice configuration"""

    engine: Literal["kokoro", "piper", "supertonic", "windows"] = Field(
        default_factory=_platform_default("kokoro", "windows"),
        description="TTS engine: 'kokoro', 'piper', 'supertonic', or 'windows' (voices "
        "installed in Windows; the default there, and only available there)",
    )
    model: str = Field("kokoro-multi-lang-v1_0", description="Kokoro model ID")
    language: str = Field(
        default_factory=_default_voice_language,
        description="Default language code (default: the language of the session "
        "on Linux, when the voices speak it, else English)",
    )
    language_models: dict[str, str] = Field(
        default_factory=lambda: {
            "en": "af_heart",
            "es": "",
            "fr": "",
            "hi": "",
            "it": "if_sara",
            "ja": "",
            "pt": "",
            "zh": "",
        },
        description="Kokoro: map of language codes to speaker names",
    )
    piper_language_models: dict[str, str] = Field(
        default_factory=dict,
        description="Piper: map of language codes to voice references ('voice_key' or 'voice_key#speaker_id')",
    )
    supertonic_language_models: dict[str, str] = Field(
        default_factory=lambda: {"en": "F1", "it": "F1"},
        description="Supertonic: map of language codes to voice names (F1-F5, M1-M5); "
        "one model speaks every language, a language without a voice is not detected",
    )
    supertonic_steps: int = Field(
        5,
        ge=2,
        le=16,
        description="Supertonic: synthesis steps (more steps: better quality, slower)",
    )
    windows_language_models: dict[str, str] = Field(
        default_factory=dict,
        description="Windows voices: map of language codes to voice ids; a language "
        "left out uses the first voice installed for it",
    )
    piper_precision: Literal["int8", "fp16", "fp32"] = Field(
        "int8", description="Piper model precision to download and load"
    )
    piper_expressiveness: float = Field(
        1.0,
        ge=0.0,
        le=2.0,
        description="Piper: how much the voice and its rhythm vary (1: as the voice "
        "was published, 0: flat and always the same)",
    )
    num_threads: int = Field(
        0,
        ge=0,
        le=64,
        description="Threads for neural inference (0 = Auto-detect optimal)",
    )
    provider: str = Field("cpu", description="Execution provider: 'cpu', 'cuda', etc.")

    def active_language_models(self) -> dict[str, str]:
        """Language → voice map of the active engine."""
        if self.engine == "piper":
            return self.piper_language_models
        if self.engine == "supertonic":
            return self.supertonic_language_models
        if self.engine == "windows":
            return self.windows_language_models
        return self.language_models


class KeyboardConfig(BaseModel):
    """Keyboard shortcut configuration"""

    modifier_key: str = Field(
        "alt",
        description="Modifier key(s): 'alt', 'ctrl', 'shift', 'super', or two joined by '+'",
    )
    trigger_key: str = Field(
        default_factory=_default_trigger_key,
        description="Trigger key when combined with modifier (default: esc; q on "
        "GNOME, which keeps Alt+Esc to switch windows)",
    )
    pause_key: str = Field(
        "w", description="Pause/Resume toggle key when combined with modifier"
    )
    stop_key: str = Field(
        "s", description="Explicit stop key when combined with modifier"
    )
    ocr_key: str = Field(
        "r", description="OCR Screen Capture key when combined with modifier"
    )
    pointer_key: str = Field(
        "e",
        description="Read-under-the-pointer key when combined with modifier",
    )
    # Each action may have its own modifier(s); None uses modifier_key
    trigger_modifier: Optional[str] = Field(
        None, description="Modifier(s) of the reading shortcut (None: modifier_key)"
    )
    pause_modifier: Optional[str] = Field(
        None, description="Modifier(s) of the pause shortcut (None: modifier_key)"
    )
    stop_modifier: Optional[str] = Field(
        None, description="Modifier(s) of the stop shortcut (None: modifier_key)"
    )
    ocr_modifier: Optional[str] = Field(
        None, description="Modifier(s) of the OCR shortcut (None: modifier_key)"
    )
    pointer_modifier: Optional[str] = Field(
        None,
        description="Modifier(s) of the read-under-the-pointer shortcut (None: modifier_key)",
    )

    def modifier_for(self, key_field: str) -> str:
        """Modifier(s) of the action whose key is ``key_field`` (e.g. ``ocr_key``)."""
        own = getattr(self, key_field.replace("_key", "_modifier"), None)
        return own if own is not None else self.modifier_key


class OcrConfig(BaseModel):
    """OCR configuration"""

    language: str = Field(
        default_factory=_default_ocr_language,
        description="Language code(s) for Tesseract OCR (e.g., 'ita+eng', 'eng')",
    )


class AppConfig(BaseModel):
    """Main application configuration"""

    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    audio: AudioConfig = Field(default_factory=AudioConfig)
    keyboard: KeyboardConfig = Field(default_factory=KeyboardConfig)
    ocr: OcrConfig = Field(default_factory=OcrConfig)
    debug: bool = Field(False, description="Enable debug logging")
    gui_language: str = Field(
        "auto", description="GUI language: 'auto', 'en', 'it', 'es', 'fr'"
    )
    theme_mode: str = Field(
        "system", description="Theme mode: 'dark', 'light', 'system'"
    )
    text_normalization: bool = Field(
        True, description="Enable smart formatting, line unwrap, and de-hyphenation"
    )
    neural_punctuation: bool = Field(
        False,
        description="Enable neural punctuation restoration (Sherpa-ONNX CT-Transformer, EN/ZH)",
    )


APP_DIR_NAME = "select-to-speech"


def _windows_root() -> Path:
    """Per-user root of every app directory on Windows (``%LOCALAPPDATA%\\select-to-speech``)."""
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / APP_DIR_NAME


def _app_dir(windows_name: str, *linux_parts: str) -> Path:
    """Create and return an app directory: XDG-style on Linux, under one root on Windows."""
    if sys.platform == "win32":
        path = _windows_root() / windows_name
    else:
        path = Path.home().joinpath(*linux_parts, APP_DIR_NAME)
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_config_dir() -> Path:
    """Get configuration directory path"""
    return _app_dir("config", ".config")


def get_data_dir() -> Path:
    """Get data/cache directory path"""
    return _app_dir("data", ".local", "share")


def get_state_dir() -> Path:
    """Get runtime state directory path (IPC socket or connection file)"""
    return _app_dir("state", ".local", "state")


def get_log_dir() -> Path:
    """Get log directory path (``app.log`` lives next to the runtime state)"""
    return get_state_dir()


def _migrate_config_dict(config_dict: dict) -> dict:
    """Migrate legacy configuration values (e.g., kokoro-v1.0 -> kokoro-multi-lang-v1_0)."""
    voice = config_dict.get("voice")
    if isinstance(voice, dict):
        model = voice.get("model")
        if model in ("kokoro-v1.0", "kokoro-v1.0-fp16"):
            voice["model"] = "kokoro-multi-lang-v1_0"
        elif model == "kokoro-v1.0-int8":
            voice["model"] = "kokoro-int8-multi-lang-v1_0"
        engine = voice.get("engine")
        if engine == "windows" and sys.platform != "win32":
            # A configuration carried over from Windows: those voices do not exist here
            voice["engine"] = "kokoro"
        elif engine not in ("kokoro", "piper", "supertonic", "windows"):
            voice["engine"] = "kokoro"
        steps = voice.get("supertonic_steps")
        if steps is not None and not (isinstance(steps, int) and 2 <= steps <= 16):
            voice["supertonic_steps"] = 5
        if voice.get("piper_precision") not in (None, "int8", "fp16", "fp32"):
            voice["piper_precision"] = "int8"
    return config_dict


def load_config(config_path: Optional[Path] = None) -> AppConfig:
    """Load configuration from YAML file or use defaults"""
    if config_path is None:
        config_path = get_config_dir() / "config.yaml"

    if config_path.exists():
        with open(config_path, encoding="utf-8") as f:
            config_dict = yaml.safe_load(f) or {}
        config_dict = _migrate_config_dict(config_dict)
        return AppConfig(**config_dict)

    return AppConfig()


def save_config(config: AppConfig, config_path: Optional[Path] = None) -> None:
    """Save configuration to YAML file"""
    if config_path is None:
        config_path = get_config_dir() / "config.yaml"

    config_path.parent.mkdir(parents=True, exist_ok=True)

    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(config.model_dump(), f, default_flow_style=False)
