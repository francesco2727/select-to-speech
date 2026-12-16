from unittest.mock import patch

from select_to_speech import config as config_module
from select_to_speech.config import (
    AppConfig,
    VoiceConfig,
    AudioConfig,
    KeyboardConfig,
    load_config,
)


def test_default_config(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    config = AppConfig(
        voice=VoiceConfig(), audio=AudioConfig(), keyboard=KeyboardConfig()
    )

    assert config.voice.engine == "kokoro"
    assert config.audio.speed == 1.0
    assert config.keyboard.trigger_key == "esc"


@patch("select_to_speech.config.Path.exists")
@patch("builtins.open")
def test_load_config_file_not_found(mock_open, mock_exists):
    mock_exists.return_value = False

    config = load_config()

    assert isinstance(config, AppConfig)
    assert config.debug is False
    # Verify open wasn't called because file doesn't exist
    mock_open.assert_not_called()


@patch("select_to_speech.config.Path.exists")
@patch("builtins.open")
@patch("yaml.safe_load")
def test_load_config_with_file(mock_yaml_load, mock_open, mock_exists, monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    mock_exists.return_value = True

    # Provide a dummy YAML config mapping
    mock_yaml_load.return_value = {
        "debug": True,
        "voice": {"engine": "kokoro", "model": "kokoro-v1.0"},
        "audio": {"speed": 1.2},
        "keyboard": {"modifier_key": "ctrl"},
    }

    config = load_config()

    assert config.debug is True
    assert config.voice.engine == "kokoro"
    # Legacy kokoro-v1.0 is automatically migrated to kokoro-multi-lang-v1_0
    assert config.voice.model == "kokoro-multi-lang-v1_0"
    assert config.audio.speed == 1.2
    assert config.keyboard.modifier_key == "ctrl"
    assert config.keyboard.trigger_key == "esc"  # Default value remains


def test_linux_directories_follow_the_xdg_layout(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    monkeypatch.setattr(config_module.Path, "home", lambda: tmp_path)

    assert config_module.get_config_dir() == tmp_path / ".config/select-to-speech"
    assert config_module.get_data_dir() == tmp_path / ".local/share/select-to-speech"
    assert config_module.get_state_dir() == tmp_path / ".local/state/select-to-speech"
    assert config_module.get_log_dir() == config_module.get_state_dir()
    assert config_module.get_state_dir().is_dir()


def test_windows_directories_share_one_root_in_localappdata(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    root = tmp_path / "select-to-speech"

    assert config_module.get_config_dir() == root / "config"
    assert config_module.get_data_dir() == root / "data"
    assert config_module.get_state_dir() == root / "state"
    assert config_module.get_log_dir() == root / "state"
    assert (root / "data").is_dir()


def test_windows_directories_without_localappdata(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "win32")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(config_module.Path, "home", lambda: tmp_path)

    assert (
        config_module.get_config_dir()
        == tmp_path / "AppData/Local/select-to-speech/config"
    )


def test_config_file_is_read_as_utf8(tmp_path):
    """A hand-edited file is UTF-8 whatever the platform's default (cp1252 on Windows)."""
    path = tmp_path / "config.yaml"
    path.write_bytes(
        "voice:\n  language_models:\n    it: voce_è_日本\n".encode("utf-8")
    )

    assert load_config(path).voice.language_models["it"] == "voce_è_日本"

    config_module.save_config(load_config(path), path)
    assert load_config(path).voice.language_models["it"] == "voce_è_日本"


def test_voice_and_ocr_language_follow_the_session_on_linux(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    config = AppConfig()
    assert config.voice.language == "es"
    assert config.ocr.language == "eng"

    monkeypatch.setenv("LANG", "it_IT.UTF-8")
    config = AppConfig()
    assert config.voice.language == "it"
    assert config.ocr.language == "ita+eng"


def test_lc_all_and_lc_messages_come_before_lang(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    monkeypatch.setenv("LANG", "it_IT.UTF-8")
    monkeypatch.setenv("LC_MESSAGES", "fr_FR.UTF-8")
    assert VoiceConfig().language == "fr"
    monkeypatch.setenv("LC_ALL", "pt_BR.UTF-8")
    assert VoiceConfig().language == "pt"


def test_unknown_or_missing_language_falls_back_to_english(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    assert VoiceConfig().language == "en"
    monkeypatch.setenv("LANG", "C.UTF-8")
    assert VoiceConfig().language == "en"
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert VoiceConfig().language == "en"
    assert AppConfig().ocr.language == "eng"


def test_windows_keeps_italian_defaults(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "win32")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    config = AppConfig()
    assert config.voice.language == "it"
    assert config.ocr.language == "ita+eng"


def test_saved_language_is_kept_whatever_the_session(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    path = tmp_path / "config.yaml"
    path.write_text("voice:\n  language: it\nocr:\n  language: ita+eng\n")
    config = load_config(path)
    assert config.voice.language == "it"
    assert config.ocr.language == "ita+eng"


def test_reading_shortcut_is_alt_q_on_gnome(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    assert KeyboardConfig().trigger_key == "q"
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert KeyboardConfig().trigger_key == "esc"
    monkeypatch.setattr(config_module.sys, "platform", "win32")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    assert KeyboardConfig().trigger_key == "esc"


def test_each_shortcut_falls_back_to_the_common_modifier():
    from select_to_speech.config import KeyboardConfig

    keys = KeyboardConfig(modifier_key="alt", ocr_modifier="ctrl+alt")
    assert keys.modifier_for("ocr_key") == "ctrl+alt"
    assert keys.modifier_for("trigger_key") == "alt"
