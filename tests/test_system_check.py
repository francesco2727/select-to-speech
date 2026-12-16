import logging
import sys

import pytest
from unittest.mock import patch, MagicMock
from select_to_speech.system_check import (
    check_system_dependencies,
    get_audio_devices,
    main_audio_devices,
)


def test_check_system_dependencies_all_present():
    """Test when all required, optional, and OCR packages are present"""

    def fake_which(cmd):
        return f"/usr/bin/{cmd}"

    with (
        patch("select_to_speech.system_check.shutil.which", side_effect=fake_which),
        patch("select_to_speech.ocr_engine.subprocess.run") as mock_run,
    ):
        mock_run.return_value = MagicMock(
            returncode=0, stdout="List of available languages (2):\neng\nita\n"
        )
        assert check_system_dependencies() is True


def test_check_system_dependencies_missing_ocr_warns():
    """Test when OCR dependencies are missing (should still return True if required wl-paste is found)"""

    def fake_which(cmd):
        if cmd == "wl-paste":
            return "/usr/bin/wl-paste"
        return None

    with patch("select_to_speech.system_check.shutil.which", side_effect=fake_which):
        assert check_system_dependencies() is True


@pytest.mark.skipif(sys.platform == "win32", reason="wl-paste is a Linux requirement")
def test_check_system_dependencies_missing_required_fails():
    """Test when required wl-paste is missing (should return False)"""

    def fake_which(cmd):
        return None

    with patch("select_to_speech.system_check.shutil.which", side_effect=fake_which):
        assert check_system_dependencies() is False


def test_check_system_dependencies_missing_portaudio_fails():
    """Test when required portaudio library is missing (should return False)"""

    def fake_which(cmd):
        return f"/usr/bin/{cmd}"

    with (
        patch("select_to_speech.system_check.shutil.which", side_effect=fake_which),
        patch("select_to_speech.system_check._check_portaudio", return_value=False),
    ):
        assert check_system_dependencies() is False


def test_check_system_dependencies_missing_kokoro_model_warns():
    """Test when kokoro model is missing (optional warning, check still returns True if core deps present)"""

    def fake_which(cmd):
        return f"/usr/bin/{cmd}"

    with (
        patch("select_to_speech.system_check.shutil.which", side_effect=fake_which),
        patch("select_to_speech.system_check._check_portaudio", return_value=True),
        patch("select_to_speech.voice_manager.is_kokoro_installed", return_value=False),
    ):
        assert check_system_dependencies() is True


def test_detect_language_and_multilingual_check():
    """Test language detection and explicit overrides (`en`, `it`, `fr`, `es`, default fallback)."""
    from select_to_speech.system_check import _detect_language

    assert _detect_language("it") == "it"
    assert _detect_language("fr_FR.UTF-8") == "fr"
    assert _detect_language("es_ES") == "es"
    assert _detect_language("de_DE") == "en"

    def fake_which(cmd):
        return f"/usr/bin/{cmd}"

    with (
        patch("select_to_speech.system_check.shutil.which", side_effect=fake_which),
        patch("select_to_speech.ocr_engine.subprocess.run") as mock_run,
    ):
        mock_run.return_value = MagicMock(
            returncode=0, stdout="List of available languages (2):\neng\nita\n"
        )
        assert check_system_dependencies(lang="fr") is True
        assert check_system_dependencies(lang="es") is True


def test_get_audio_devices_without_default_output_device():
    """Audio listing should still work when the system has no default output device."""
    mock_pyaudio = MagicMock()
    mock_pyaudio.get_default_output_device_info.side_effect = OSError(
        "No Default Output Device Available"
    )
    mock_pyaudio.get_device_count.return_value = 2
    mock_pyaudio.get_device_info_by_index.side_effect = [
        {
            "name": "Input only",
            "maxOutputChannels": 0,
            "defaultSampleRate": 44100,
        },
        {
            "name": "USB speakers",
            "maxOutputChannels": 2,
            "defaultSampleRate": 48000,
        },
    ]

    with patch("select_to_speech.system_check.pyaudio") as mock_pyaudio_module:
        mock_pyaudio_module.PyAudio.return_value = mock_pyaudio

        assert get_audio_devices() == [
            {
                "id": 1,
                "name": "USB speakers",
                "channels": 2,
                "sample_rate": 48000,
                "is_default": False,
            }
        ]

    mock_pyaudio.terminate.assert_called_once()


def test_get_audio_devices_when_pyaudio_cannot_initialize():
    """Headless CI runners may have no usable ALSA/PulseAudio backend."""
    with patch("select_to_speech.system_check.pyaudio") as mock_pyaudio_module:
        mock_pyaudio_module.PyAudio.side_effect = OSError("No audio backend")

        assert get_audio_devices() == []


def test_main_audio_devices_help(capsys):
    with pytest.raises(SystemExit) as exc_info:
        main_audio_devices(["--help"])

    assert exc_info.value.code == 0
    assert "List Select-to-Speech audio output devices" in capsys.readouterr().out


def test_get_hardware_info():
    from select_to_speech.system_check import get_hardware_info

    info = get_hardware_info()
    assert "cpu_model" in info
    assert "total_threads" in info
    assert "optimal_threads" in info
    assert info["total_threads"] >= 1
    assert 1 <= info["optimal_threads"] <= info["total_threads"]


def test_find_legacy_install(tmp_path):
    from select_to_speech.system_check import find_legacy_install

    assert find_legacy_install(tmp_path) == []

    (tmp_path / ".local/share/select-to-speech/bin").mkdir(parents=True)
    (tmp_path / ".local/share/select-to-speech/voices").mkdir()  # user data: not legacy
    (tmp_path / ".cache/select-to-speech/v0.5.0").mkdir(parents=True)
    found = find_legacy_install(tmp_path)
    assert tmp_path / ".local/share/select-to-speech/bin" in found
    assert tmp_path / ".cache/select-to-speech/v0.5.0" in found
    assert tmp_path / ".local/share/select-to-speech/voices" not in found


def test_windows_check_needs_no_linux_tools(monkeypatch, tmp_path, caplog):
    """wl-paste, libpulse and the Wayland capture tools are not asked for on Windows."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    caplog.set_level(logging.INFO)

    with (
        patch("select_to_speech.system_check.shutil.which", return_value=None),
        patch("select_to_speech.system_check._check_portaudio", return_value=True),
        patch("select_to_speech.system_check.find_legacy_install") as legacy,
    ):
        assert check_system_dependencies(lang="en") is True

    out = caplog.text
    legacy.assert_not_called()
    for linux_only in ("wl-paste", "libpulse", "spectacle", "pacman", "ARCH LINUX"):
        assert linux_only not in out
    assert "INSTALLATION INSTRUCTIONS (WINDOWS)" in out
    assert "winget install -e --id UB-Mannheim.TesseractOCR" in out


@pytest.mark.parametrize("lang", ["en", "it", "fr", "es"])
def test_windows_check_is_translated(monkeypatch, tmp_path, lang):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    with (
        patch("select_to_speech.system_check.shutil.which", return_value=None),
        patch("select_to_speech.system_check._check_portaudio", return_value=True),
    ):
        assert check_system_dependencies(lang=lang) is True


def test_linux_install_hints_are_unchanged(monkeypatch, caplog):
    monkeypatch.setattr(sys, "platform", "linux")
    caplog.set_level(logging.INFO)
    with patch("select_to_speech.system_check.shutil.which", return_value=None):
        assert check_system_dependencies(lang="en") is False

    out = caplog.text
    assert "INSTALLATION INSTRUCTIONS (ARCH LINUX)" in out
    assert "sudo pacman -S wl-clipboard" in out
    assert (
        "tesseract language packs (packages: tesseract-data-ita tesseract-data-eng) "
        "[MISSING - OPTIONAL]"
    ) in out
    assert "winget" not in out
    # The screen capture is the app's own: no tool to install for it
    for tool in ("spectacle", "grim", "slurp"):
        assert tool not in out
    assert "screen region selection: not available on this desktop" in out


def test_linux_check_reports_the_builtin_screen_capture(monkeypatch, caplog):
    monkeypatch.setattr(sys, "platform", "linux")
    caplog.set_level(logging.INFO)
    with (
        patch("select_to_speech.system_check.shutil.which", return_value=None),
        patch("select_to_speech.linux_capture.is_available", return_value=True),
    ):
        check_system_dependencies(lang="en")
    assert "✓ screen region selection (built into the app)" in caplog.text


def test_hardware_info_reads_cpu_name_from_registry_on_windows(monkeypatch):
    from select_to_speech.system_check import get_hardware_info

    fake_winreg = MagicMock()
    fake_winreg.QueryValueEx.return_value = ("  Fake CPU 9000  ", 1)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)

    assert get_hardware_info()["cpu_model"] == "Fake CPU 9000"


@pytest.mark.parametrize(
    ("command", "header", "expected"),
    [
        (
            "apt-get",
            "INSTALLATION INSTRUCTIONS (DEBIAN / UBUNTU)",
            [
                "sudo apt install wl-clipboard",
                "sudo apt install libpulse0 "
                "tesseract-ocr tesseract-ocr-eng tesseract-ocr-ita",
                "(packages: tesseract-ocr-ita tesseract-ocr-eng)",
            ],
        ),
        (
            "dnf",
            "INSTALLATION INSTRUCTIONS (FEDORA)",
            [
                "sudo dnf install wl-clipboard",
                "sudo dnf install pulseaudio-libs "
                "tesseract tesseract-langpack-eng tesseract-langpack-ita",
            ],
        ),
        (
            "pacman",
            "INSTALLATION INSTRUCTIONS (ARCH LINUX)",
            [
                "sudo pacman -S wl-clipboard",
                "sudo pacman -S libpulse "
                "tesseract tesseract-data-eng tesseract-data-ita",
            ],
        ),
    ],
)
def test_linux_install_hints_follow_the_package_manager(
    monkeypatch, caplog, command, header, expected
):
    """The hints name the packages and the command of the distribution in use."""
    monkeypatch.setattr(sys, "platform", "linux")
    caplog.set_level(logging.INFO)

    def which(name, *args, **kwargs):
        return f"/usr/bin/{name}" if name == command else None

    with (
        patch("select_to_speech.system_check.shutil.which", side_effect=which),
        patch("select_to_speech.system_check._check_portaudio", return_value=True),
        patch("select_to_speech.system_check._check_pulseaudio", return_value=False),
        patch("select_to_speech.ocr_engine.find_tesseract", return_value=None),
    ):
        assert check_system_dependencies(lang="en") is False

    out = caplog.text
    assert header in out
    for line in expected:
        assert line in out
    if command != "pacman":
        assert "pacman" not in out


def test_check_fails_when_espeak_does_not_load(monkeypatch, caplog):
    """Without espeak-ng the Kokoro and Piper voices cannot speak: --check says so."""
    monkeypatch.setattr(sys, "platform", "linux")
    caplog.set_level(logging.INFO)
    with (
        patch("select_to_speech.system_check.shutil.which", return_value="/usr/bin/x"),
        patch("select_to_speech.system_check._check_portaudio", return_value=True),
        patch("select_to_speech.system_check._check_espeak", return_value=False),
    ):
        assert check_system_dependencies(lang="en") is False
    assert "✗ espeak-ng [MISSING - REQUIRED]" in caplog.text
    assert "reinstall Select-to-Speech" in caplog.text
