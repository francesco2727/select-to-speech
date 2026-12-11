"""Consistency checks between the app code and the packaging scripts."""

import re
from pathlib import Path

from select_to_speech.main import _LINGUA_LANGUAGES

ROOT = Path(__file__).resolve().parent.parent


def test_slim_lingua_build_covers_all_detectable_languages():
    """packaging/build-lingua.sh must embed a model for every language main.py can detect.

    A language missing from the slim build would not exist in the lingua.Language enum,
    so main.py would fail at import time in the packaged binary.
    """
    script = (ROOT / "packaging" / "build-lingua.sh").read_text()
    match = re.search(r"^LANGUAGES=\(([^)]*)\)", script, re.MULTILINE)
    assert match, "LANGUAGES=(...) not found in build-lingua.sh"
    built = set(match.group(1).split())
    needed = {lang.name.lower() for lang in _LINGUA_LANGUAGES.values()}
    assert built == needed


def test_windows_scripts_find_the_values_they_read_from_the_linux_scripts():
    """packaging/windows/*.ps1 read versions from the Linux scripts instead of repeating them.

    Renaming or reformatting one of those variables would only fail in the Windows build.
    """
    reads = []
    for script in sorted((ROOT / "packaging" / "windows").glob("*.ps1")):
        reads += re.findall(
            r"Get-ShellVariable '([^']+)' '([^']+)'", script.read_text(encoding="utf-8")
        )
    assert reads, "no Get-ShellVariable call found in packaging/windows"
    for linux_script, name in reads:
        text = (ROOT / "packaging" / linux_script).read_text()
        assert re.search(rf'^{name}="[^"]+"', text, re.MULTILINE), (
            f"{name} not found in packaging/{linux_script}"
        )
