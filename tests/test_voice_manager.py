from unittest.mock import patch
import pytest
from select_to_speech import voice_manager


def test_download_kokoro_cli_already_installed():
    with (
        patch("select_to_speech.voice_manager.is_kokoro_installed", return_value=True),
        patch("builtins.print") as mock_print,
    ):
        voice_manager.download_kokoro_cli([])
        mock_print.assert_called_with(
            "Kokoro model kokoro-multi-lang-v1_0 files are already installed."
        )


def test_download_kokoro_cli_success():
    with (
        patch("select_to_speech.voice_manager.is_kokoro_installed", return_value=False),
        patch(
            "select_to_speech.voice_manager.download_kokoro", return_value=True
        ) as mock_download,
        patch("builtins.print") as mock_print,
    ):
        voice_manager.download_kokoro_cli([])
        mock_download.assert_called_once()
        mock_print.assert_any_call(
            "✓ Kokoro model files downloaded and installed successfully!"
        )


def test_download_kokoro_cli_failure():
    with (
        patch("select_to_speech.voice_manager.is_kokoro_installed", return_value=False),
        patch(
            "select_to_speech.voice_manager.download_kokoro", return_value=False
        ) as mock_download,
        patch("builtins.print") as mock_print,
        pytest.raises(SystemExit) as excinfo,
    ):
        voice_manager.download_kokoro_cli([])
    assert excinfo.value.code == 1
    mock_download.assert_called_once()
    mock_print.assert_any_call("✗ Failed to download Kokoro model files.")


def test_download_kokoro_cli_keyboard_interrupt():
    with (
        patch("select_to_speech.voice_manager.is_kokoro_installed", return_value=False),
        patch(
            "select_to_speech.voice_manager.download_kokoro",
            side_effect=KeyboardInterrupt,
        ) as mock_download,
        patch("builtins.print") as mock_print,
        pytest.raises(SystemExit) as excinfo,
    ):
        voice_manager.download_kokoro_cli([])
    assert excinfo.value.code == 1
    mock_download.assert_called_once()
    mock_print.assert_any_call("\n✗ Download interrupted by user.")


@pytest.fixture
def fresh_downloads(monkeypatch):
    tracker = voice_manager.DownloadTracker()
    monkeypatch.setattr(voice_manager, "downloads", tracker)
    return tracker


def test_a_download_started_by_a_reading_is_tracked(fresh_downloads):
    seen = []

    def fake_download(archive, dir_name, progress_cb):
        progress_cb(50, 200)
        seen.append(fresh_downloads.snapshot())
        return True

    with (
        patch.object(voice_manager, "is_kokoro_installed", return_value=False),
        patch.object(voice_manager, "cleanup_legacy_kokoro"),
        patch.object(voice_manager, "_download_and_extract", side_effect=fake_download),
    ):
        assert voice_manager.download_kokoro("kokoro-multi-lang-v1_0")

    during = seen[0]
    assert during["status"] == "downloading"
    assert (during["engine"], during["model_id"]) == ("kokoro", "kokoro-multi-lang-v1_0")
    assert during["progress"] == 25
    assert fresh_downloads.snapshot()["status"] == "success"


def test_a_failed_download_is_reported(fresh_downloads):
    with (
        patch.object(voice_manager, "is_kokoro_installed", return_value=False),
        patch.object(voice_manager, "cleanup_legacy_kokoro"),
        patch.object(voice_manager, "_download_and_extract", return_value=False),
    ):
        assert not voice_manager.download_kokoro("kokoro-multi-lang-v1_0")
    state = fresh_downloads.snapshot()
    assert state["status"] == "failed"
    assert state["error"]


def test_the_same_model_is_not_downloaded_twice_at_once(fresh_downloads):
    """A reading and the settings asking for the same missing model: the second
    waits for the first and then finds it installed."""
    import threading

    installed = threading.Event()
    started = threading.Event()
    release = threading.Event()
    calls = []

    def slow_download(archive, dir_name, progress_cb):
        calls.append(dir_name)
        started.set()
        release.wait(5)
        installed.set()
        return True

    with (
        patch.object(voice_manager, "is_kokoro_installed", side_effect=lambda _m: installed.is_set()),
        patch.object(voice_manager, "cleanup_legacy_kokoro"),
        patch.object(voice_manager, "_download_and_extract", side_effect=slow_download),
    ):
        first = threading.Thread(target=voice_manager.download_kokoro, args=("kokoro-multi-lang-v1_0",))
        first.start()
        assert started.wait(5)
        results = []
        second = threading.Thread(
            target=lambda: results.append(voice_manager.download_kokoro("kokoro-multi-lang-v1_0"))
        )
        second.start()
        second.join(0.2)
        assert second.is_alive()  # waiting for the first download
        release.set()
        first.join(5)
        second.join(5)

    assert calls == ["kokoro-multi-lang-v1_0"]
    assert results == [True]


def test_try_begin_refuses_while_a_download_runs(fresh_downloads):
    assert fresh_downloads.try_begin("kokoro", "kokoro-multi-lang-v1_0")
    assert not fresh_downloads.try_begin("piper", "it_IT-paola-medium", "int8")
    assert fresh_downloads.is_downloading("kokoro", "kokoro-multi-lang-v1_0")
    fresh_downloads.finish(True)
    assert fresh_downloads.try_begin("piper", "it_IT-paola-medium", "int8")
