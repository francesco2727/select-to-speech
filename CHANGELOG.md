# Changelog

All notable changes to this project will be documented in this file.

## [v0.6.0] - 2026-12-15

### Added
- **Windows Port, Daemon Foundations**: first step of the Windows 10/11 port; nothing changes on Linux. On Windows the daemon keeps its files under one per-user root, `%LOCALAPPDATA%\select-to-speech\` (`config\config.yaml`, `data\voices`, `state\app.log`), and serves the API on `127.0.0.1` instead of a Unix socket, which Windows cannot offer to the GUI. A TCP port can be reached by any local program and by web pages, so the daemon picks a free port and a random token at every start, publishes both in `state\ipc.json`, and rejects every request without the `X-STS-Token` header or with a `Host` other than its own address. A named mutex keeps two daemons from starting together. `select-to-speech --check` has a Windows branch (no `wl-paste`, libpulse or Wayland capture tools; `winget` hints for Tesseract) in the four languages, and reads the CPU name from the registry. Screen capture on Windows comes in the next steps.
- **Windows Port, Shortcuts and Selected Text**: on Windows the shortcuts are registered with the system (`RegisterHotKey`), which swallows the combination: the application in front never receives it, so it cannot open a menu or type a character while the selection is read. A shortcut that Windows or another program already holds cannot be taken; `GET /status` now reports those in `hotkey_errors` (`{"play": "in_use"}`). Windows has no primary selection, so the selected text is read by sending the copy shortcut to the application in front and reading the clipboard, which is saved before and put back after in every memory format (text, HTML, RTF, file lists, images), not only as text. The copy is sent once the shortcut's modifiers are released; consoles get Ctrl+Insert instead of Ctrl+C, which with nothing selected would interrupt the running program. No extra key is injected while the modifiers are released when Ctrl is among them or a console is in front: a key press clears the selection in Windows Terminal.
- **Windows Port, Audio Ducking**: with ducking on, the other applications are lowered while speech plays on Windows too, through the per-application volumes of the Volume Mixer (audio sessions, via `pycaw`), and each gets back the volume it had. Only applications that are producing sound are touched, since Windows remembers per-application volumes and a lowered one would stay quiet if the daemon were killed.
- **Ducked Volumes Are Restored Before the Daemon Exits**: on shutdown the daemon now waits for the volumes to be put back (both platforms); the restoration used to be left in a queue that the exiting process could drop. On Windows, switching ducking off while speech is playing also restores what was lowered.
- **Windows Voices**: on Windows the app can speak with the voices installed in the system (SAPI 5, both the classic "Desktop" voices and the newer ones added from Settings → Time & language → Speech), and does so by default: it reads right after installation, with nothing to download. Each language uses the first voice installed for it, or the one chosen in the new `voice.windows_language_models` setting; text in a language without an installed voice is read with the default language's voice. Speed, volume, pitch, pause, stop, output device and ducking work as with the other engines, since the audio goes through the same playback pipeline. `voice.engine` accepts `windows`; `GET /engines` lists it first on Windows only, and `GET /voices?engine=windows` returns the installed voices per language. Kokoro and Piper remain available on Windows and give a better voice quality. A configuration with `engine: windows` loaded on Linux falls back to Kokoro. `select-to-speech --check` lists the installed voices.
- **Windows Screen Reading (OCR)**: the OCR shortcut (Alt+R) works on Windows. The region is chosen with the app's own overlay rather than the Snipping Tool: the screen is frozen and dimmed as it was when the shortcut was pressed (open menus included), a rectangle is dragged over it on any monitor, and Esc or the right mouse button cancel. The clipboard is never touched and nothing is saved or notified by another application. Protected (DRM) content comes out black. Tesseract is found even when it is not on `PATH`, which is how its usual Windows installer (also the one `winget` installs) leaves it: Program Files, the per-user install folder, Chocolatey and Scoop are searched. Tesseract's output is read as UTF-8 regardless of the system code page, and no console window flashes when it runs. `select-to-speech --check` looks in the same places.
- **Windows Default Shortcuts**: the same as on Linux: Alt+Esc reads the selection, Alt+R runs OCR, Alt+W pauses and Alt+S stops. Once the app holds Alt+Esc, Windows no longer sends the active window to the back. A shortcut registered on Windows is taken away from every application, so pause and stop are held only while speech is being read: the rest of the time Alt+W and Alt+S keep working in the application in front (Alt+S sends the message in Outlook, for example). Alt+R is held all the time.
- **Windows Settings Window and Tray Icon**: the Flutter GUI builds and runs on Windows (`src/ui/windows/`, executable `select-to-speech-gui.exe`). As on Linux, closing the window leaves the app running in the notification area, `--background` starts it there without showing the window, and only one instance runs: "Settings" in the tray menu, or launching the app again, brings the existing window to the front. The GUI reads the daemon's port and token from `state\ipc.json` at every request, so it keeps working after the daemon restarts; "Quit" asks the daemon to stop through `POST /shutdown` and waits for it, also when the daemon was started on its own. The tray icon follows the taskbar's light or dark theme, which Windows keeps apart from the theme of the applications. On Windows the Voice tab offers the "Windows" engine with a voice selector per language and a button that opens the Speech page of the Windows settings; the list of downloaded voices is shown only for Kokoro and Piper. The log path and the Tesseract install instructions shown in the window are the Windows ones, and the interface language is detected from Windows locale names (`it-IT`).
- **`POST /shutdown`**: stops the daemon cleanly (listeners, playback, ducked volumes). The GUI needs it on Windows, where terminating a process gives it no chance to clean up; `SIGTERM` still works as before on Linux.
- **Windows Installer**: `select-to-speech-<version>-setup.exe` (Inno Setup, 64-bit) installs the app for the current user in `%LOCALAPPDATA%\Programs\Select to Speech`, without administrator rights, in English, Italian, Spanish or French. It adds the Start menu entry and, as an option ticked by default, starts the app in the notification area at sign-in. Running a newer installer over an installed version closes the running app first and replaces it; a silent upgrade starts it again. The uninstaller closes the app too and asks whether to delete settings, downloaded voices and logs (kept by default; `/PURGE` deletes them in a silent uninstallation). The installer is not code-signed, so Windows shows the SmartScreen warning. Windows 11 on ARM is allowed to install it and runs it through its x64 emulation (not tried on a real device).
- **Windows Build Scripts and CI**: `packaging/windows/` holds the PowerShell counterparts of the Linux build scripts (`build-lingua.ps1`, `build-backend.ps1`, `build-gui.ps1`, `build-installer.ps1`) and `test-installer.ps1`, which installs silently, runs `--help` and `--check`, starts the daemon and checks that it answers only with its token, starts the GUI and uninstalls with the app running. The Nuitka version, the lingua-rs release and the list of lingua languages are read from the Linux scripts, which stay their only source. The release workflow has a `build-windows` job on `windows-2022` that runs the tests and these scripts, and the release also carries the installer, listed in `SHA256SUMS`. The Linux jobs are unchanged.
- **`select-to-speech --stop`**: stops the running daemon through `POST /shutdown` and returns once its process is gone (exit code 1 if it is still running after 15 seconds). The Windows installer uses it to close the daemon cleanly before replacing or removing its files; it works on Linux as well.
- **`install-local.ps1` and `uninstall.ps1`**: development install on Windows, like `install-local.sh`: `uv sync`, release build of the GUI, a "Select to Speech (dev)" Start menu shortcut and start at sign-in (`-NoAutostart` to skip it).

### Changed
- **Models Are Unloaded Before Their Files Are Deleted**: deleting a downloaded voice, or downloading it again, now releases the loaded model first instead of afterwards. Windows refuses to delete files that a loaded model still has mapped.
- **Platform Markers on Dependencies**: `pynput`, `python-xlib` and `pulsectl` are installed only on Linux; `pycaw` and `pillow` only on Windows.
- **`config.yaml` Is Always Read and Written as UTF-8**, not in the platform's default encoding.

### Fixed
- **No Warning for a Shortcut That Windows Refused**: on Windows a shortcut already held by the system or by another program cannot be registered, and the settings window said nothing: the shortcut was saved and simply did nothing when pressed. The Keyboard tab now marks the field in red and says under it that the shortcut is already in use (or that the key cannot be a shortcut), in the four languages. The state is read again after every change and when a tab is opened.
- **Kokoro Voices Listed Without a Model**: with no Kokoro model downloaded, the Voice tab still showed a voice selector for every language, with the default Italian, English and French voices selected, as if they could be used. The "Language Voices" card now says to download the model, and the selectors appear once it is installed (also after deleting the model). On Windows, when no system voice is found, the card says so instead of showing a progress wheel that never ended.
- **Windows Voices Not Found by the Installed App**: the app installed with the installer listed no Windows voice and could not speak with them, although the same code run from source did. The COM wrappers for the speech API were generated on the build machine, and the library that provides them (comtypes) accepts a wrapper only if the system's speech library has the same file date as on the machine that generated it; on any other computer they were discarded and could not be written again. The voices are now reached through late binding, with no generated wrapper. A failure to list the voices is also written to the log as a warning instead of being hidden.
- **`--check` Suggested `pacman` on Every Distribution**: the report named the missing packages as Arch does and always ended with `sudo pacman -S ...`, also on Debian, Ubuntu and Fedora. It now uses the package names and the command of the distribution in use (`sudo apt install tesseract-ocr tesseract-ocr-eng ...`, `sudo dnf install tesseract-langpack-eng ...`), found as `install.sh` does from the package manager that is installed, and the heading names the distribution family. On Arch nothing changes.
- **`--check` Output Redirected on Windows**: with the output sent to a file or to another program instead of the console (`select-to-speech --check > check.txt`), Windows encodes it with the system code page, which has none of the symbols the report uses (✓, ⚠, 👉): every line with one was replaced by a `UnicodeEncodeError` traceback. Characters that cannot be written are now replaced by `?`. The same applies to the daemon's log when its output is captured.
- **Silent Failure When the Engine Cannot Speak**: when the selected engine had no usable voice (for example Piper with no voice chosen for the language, or a model that could not be downloaded), pressing the shortcut did nothing audible and the log still ended with "Successfully read text". A reading that produces no audio is now reported as a failure: the error tone plays (if sound feedback is on) and the log says which engine and language produced nothing.
- **Black Settings Window When Reopened on Wayland**: after closing the settings window, opening it again from the tray showed an empty black window (with a `--background` start, as after a login, this happened from the second open on). GTK destroys the window's Wayland surface when it is hidden and makes a new one when it is shown again, but only after the Flutter view is mapped, so Flutter's renderer found no surface to put its subsurface on and, the size being unchanged, never looked again. The Linux runner now makes the view go through a resize once the window is shown, so the renderer moves to the new surface and draws a frame.

## [v0.5.4] - 2026-11-29

### Fixed
- **Crackling Voice While Other Audio Plays**: when speech started while another app was playing (music, a video), the voice crackled. The playback stream was opened with PortAudio's lowest latency (~8 ms on the PipeWire ALSA device), shorter than the ~21 ms cycle PipeWire runs at when another stream is active, so its buffer ran dry every cycle. The stream now uses a 1024-frame buffer (~43 ms at 24 kHz), which removes the underruns.
- **Black Settings Window After a Background Start**: when the GUI was started with `--background` (autostart, installers), opening the settings from the tray showed an empty black window until the app was restarted. The Linux runner showed the window and hid it right away to start Flutter, which left a view that never drew again; it now only realizes the view, so the window is mapped for the first time when the settings are opened.

## [v0.5.3] - 2026-11-28

### Added
- **License**: the project is now released under the GNU General Public License v3.0 or later. The text is in `LICENSE`, the SPDX identifier `GPL-3.0-or-later` is set in `pyproject.toml` and in the native packages, which install the license in `/usr/share/licenses/select-to-speech/`, and the README has a License section that also lists the voice model licenses.
- **Piper Voices**: Besides Kokoro, the app can now speak with the 184 Piper voices that sherpa-onnx publishes, in 42 languages (Arabic, Catalan, Czech, Welsh, Danish, German, Greek, English, Spanish, Basque, Persian, Finnish, French, Hindi, Hungarian, Indonesian, Icelandic, Italian, Georgian, Kazakh, Kurdish, Luxembourgish, Latvian, Malayalam, Nepali, Dutch, Norwegian, Polish, Portuguese, Romanian, Russian, Slovak, Slovenian, Albanian, Serbian, Swedish, Swahili, Turkish, Ukrainian, Urdu, Vietnamese, Chinese). In **Settings → Voice**, a Kokoro / Piper selector picks the engine, and the per-language voice menus list only the languages that engine has voices for. Piper voices are listed by name and download size, with the accent for English voices as for Kokoro (`Amy (American)`, `Alan (British)`); the quality or the locale is added only to tell apart voices that would otherwise read the same. Each Piper voice is downloaded separately, from its language row or the first time that language speaks; up to three voices stay loaded, so mixed-language text does not reload a model on every segment. New config fields: `voice.engine` (`kokoro`/`piper`), `voice.piper_language_models` and `voice.piper_precision`.
- **Piper Model Precision**: a dedicated menu picks INT8 (default, smallest), FP16 or FP32 for all Piper voices. Voices published only in FP32 fall back to it.
- **Speaker Choice for Multi-Speaker Voices**: Piper voices with several speakers (e.g. `en_US-libritts_r-medium` with 904, `de_DE-mls-medium` with 236) show a searchable speaker menu; the choice is stored as `voice_key#speaker_id`.
- **Downloaded Voices**: a new card in the Voice tab lists the downloaded Kokoro models and Piper voices with their disk usage and whether they are in use, and deletes them after confirmation.
- **Bundled Piper Catalog**: `src/select_to_speech/data/piper_voices.json` lists every Piper voice with its sizes and speaker names, so the voice list works offline; `scripts/update_piper_catalog.py` regenerates it from the sherpa-onnx release and the upstream Piper catalog.
- **API**: `GET /engines`, `GET /installed_models` and `DELETE /installed_models`; `GET /voices` takes `engine` and `precision`, and `POST /download_model`, `GET /model_installed` take `engine` and `precision` for Piper voices. `GET /download_status` also reports what is being downloaded.
- **Spoken Reminder When Tesseract Is Missing**: Pressing the OCR shortcut (`Alt+R`) without Tesseract or its language packs installed no longer opens the screen selection and ends with an error tone: a voice now says that Tesseract and its language packs must be installed, in the default voice language (`voice.language`, English if there is no message for it).
- **`GET /ocr_status`**: returns `{"installed": bool, "languages": [...]}`, so the GUI can tell a missing Tesseract apart from missing language packs.

### Changed
- **`GET /voices` Response Shape**: it now returns `{lang: [{id, name, quality, precision, size_bytes, installed, speakers}]}` instead of `{lang: [voice_id]}`, and leaves out languages without voices (Kokoro's empty Korean entry is gone).
- **Language Detection for Every Piper Language**: lingua now detects the 39 languages that Kokoro or Piper can speak (previously 10), using those with a voice in the active engine. The slim release build (`packaging/build-lingua.sh`) embeds the same list, so the backend package grows. Korean, which no engine speaks, was dropped.
- **No Symbols Read in English for Other Languages**: math and currency symbols are spelled out only for languages with a word table (en, it, es, fr, de, pt, ja, zh, hi, ko). Other languages keep them instead of hearing them in English, and emojis are dropped when the language has no emoji names.
- **Navigation Header Without Logo**: the settings sidebar header shows only the app name and "Settings", without the icon in its tinted box.
- **Tray Icon Without `libayatana-appindicator`**: The GUI now uses `tray_manager` 0.9 from pub.dev instead of the local `tray_manager_patched` fork. On Linux its `nativeapi` core exports the icon as a StatusNotifierItem over D-Bus by itself, so the packages no longer depend on `libayatana-appindicator`, `build-gui.sh` no longer needs `patchelf`, and `select-to-speech --check` no longer checks for it (it wrongly reported it missing on Fedora and Debian/Ubuntu, where the library is not under `/usr/lib`). The tray icon is now a 128 px PNG (white/black for dark/light themes) sent to the panel as a pixmap. Building the GUI needs Flutter 3.50 and the X11/Xi development files; `install-local.sh` checks for them.
- **GitHub Actions on Node.js 24**: The release workflow uses the Node 24 majors of its actions (`checkout@v7`, `upload-artifact@v7`, `download-artifact@v8`, `cache@v6`, `setup-python@v7`, `astral-sh/setup-uv@v10.4.0`, `softprops/action-gh-release@v3`), removing the Node.js 20 deprecation warnings.
- **Lighter Settings Saves**: the GUI saves the configuration on every tweak, and each save used to restart the global hotkey listener and rebuild the language detector. The listener is now restarted only when a shortcut changes, and the detector is rebuilt only when the set of languages with a voice changes, so moving a slider no longer leaves the hotkeys briefly unbound.
- **Faster Text Preprocessing and Model List**: typographic quotes, dashes and ellipses are normalized in one pass instead of thirteen string replacements, and the disk usage shown in **Downloaded Voices** is computed with one `stat` per file instead of two.
- **Code Cleanup**: removed unused code (`_retry_synthesis`, `get_available_models` and `get_voices_for_language` in `tts_engine.py`, `AudioPlayer.invalidate_device_cache`, `PUNCT_MODEL_ID`, the no-op Pydantic `Config` class that raised a deprecation warning, the `saveTimer` getter in the GUI, unused imports) and merged duplicated code in the audio player (chunked write, buffer drain, stream close, pitch shift), the two `wl-paste` readers and the keyboard handler setup. Trailing whitespace and blank-line spacing were normalized across sources and tests.
- **Streaming-Only Playback Path**: the code the app never called was removed together with its tests: batch synthesis (`synthesize`, `_chunk_text`), one-shot playback (`AudioPlayer.play`, `_get_device_name`, `_list_devices`), `WaylandSelectionListener.on_trigger` with its `on_selection_change` callback (the listener is now built without arguments) and `format_voice_ref`. The playback tests that used `AudioPlayer.play` now run through `play_stream`, the path the app uses.

### Fixed
- **Numbered List Markers Not Read**: with text normalization on, `1.`, `2)` or `a.` at the start of a line were dropped together with bullet symbols, so the item numbers were never spoken. Enumerators are now kept (`2)` becomes `2.`) and only symbol bullets (`•`, `*`, `-`, …) are removed.
- **`@` Not Read**: the at sign was removed by the text sanitizer, so `mario@example.com` was read as "marioexample dot com". It is now spelled out in languages with a word table (`at`, `chiocciola`, `arroba`, `arobase`, …).
- **End of Reading Cut Off When Pitch Is Not 1.0**: with a pitch other than 1.0, the last ~1 second of every reading was never played (with both Kokoro and Piper), because the Pedalboard `PitchShift` latency stayed in the plugin buffer when the stream ended (`reset=False`). Each sentence chunk is now processed with `reset=True`, which compensates the latency and returns the whole chunk. The non-streaming `play()` had the same issue and is fixed too.
- **Fallback Voice for Languages Without a Voice**: when a language had no voice assigned, Kokoro looked up the model id (`kokoro-multi-lang-v1_0`) as a speaker name and always fell back to `af_heart`. It now uses the default language's voice.
- **OCR Tab When Tesseract Is Not Installed**: the OCR tab now says that Tesseract is not installed and that it and its language packs are needed for OCR (with a pointer to `select-to-speech --check`), instead of the generic "no languages found" notice. The list of Tesseract languages is no longer cached while empty, so installing Tesseract or a language pack is picked up without restarting the daemon.
- **`uninstall.sh` Stops the Running `install-local.sh` App**: it deleted the launchers and desktop entries but left the tray app running, because the GUI is started through the `~/.local/bin/select-to-speech-gui` symlink and its command line never contained the resolved bundle path the script was matching. It now also matches the launcher path (GUI first, so it can't respawn the backend).

## [v0.5.2] - 2026-11-15

### Changed
- **Friendlier Voice Names**: The voice dropdowns now show just the name (`Sara` instead of `if_sara`); English voices add the accent in parentheses (`Nova (American)`, `Emma (British)`). Stored config values are unchanged.
- **Adaptive Tray Icon**: On Linux the tray icon is now monochrome: white when the system theme is dark and black when it is light, and it switches live when the theme changes (`select_to_speech_tray_icon_light.svg` / `_dark.svg`). The colored `select_to_speech_tray_icon.svg` remains the application icon.
- **Release Notes from the Changelog**: The release workflow now copies the tag's `CHANGELOG.md` section into the GitHub release body (`body_path` in `.github/workflows/release.yml`), so the release page shows the formatted changelog entries alongside the auto-generated `Full Changelog` comparison link. Tags without a changelog section still publish, with only the generated notes.

### Fixed
- **`install-local.sh` Checks for PortAudio Headers**: `uv sync` failed with `portaudio.h: No such file or directory` when building `pyaudio` without the PortAudio development package. The script now checks for it up front and prints the install command for Arch, Debian/Ubuntu and Fedora; the README documents the build requirements.
- **Application Icon in Menu and Taskbar**: Plasma showed the Breeze "select" (cursor) icon instead of the app icon, because KDE strips dash-separated suffixes from icon names (`select-to-speech` → `select`) and finds the Breeze icon before the hicolor theme. The icon is now named `com.selecttospeech.gui` (matching the application id) and the SVG no longer has the legacy `DOCTYPE` header.
- **`uninstall.sh` Now Removes the Installed Package**: it only cleaned per-user leftovers and left the native package installed. It now also removes the `select-to-speech` package via pacman/apt/dnf (with `sudo`); `--user-only` restores the previous behavior and is used by `install.sh` when migrating from an old per-user install.

## [v0.5.1] - 2026-11-08

### Added
- **Native Packages for Arch, Debian/Ubuntu and Fedora**: Releases now ship a `.pkg.tar.zst`, a `.deb` and an `.rpm` (built with nfpm from `packaging/nfpm.yaml`, zstd-compressed, with `SHA256SUMS`) instead of two tarballs plus a per-user installer. The package manager installs the required system libraries (`wl-clipboard`, GTK 3, `libayatana-appindicator`, PortAudio, libpulse, libatomic, EGL/GLES) and handles updates and removal; the OCR tools are recommended/suggested on deb/rpm and listed after installation on Arch. Files go to `/usr/lib/select-to-speech/{backend,gui}` with `/usr/bin/select-to-speech` and `/usr/bin/select-to-speech-gui` links, a `select-to-speech-gui.desktop` menu entry and the icon in the hicolor theme.
- **Autostart at Login via XDG Autostart**: `/etc/xdg/autostart/select-to-speech.desktop` starts the tray app in the background on every desktop environment, and can be disabled from the desktop's autostart settings. Replaces the systemd user service.
- **Package Smoke Tests in CI**: `packaging/test-packages.sh` installs each package in clean Debian 12, Ubuntu 22.04/24.04, Fedora and Arch containers and checks that every bundled library resolves, the CLI runs, and the daemon answers `/status` and exits on SIGTERM. The release workflow runs it before publishing and can also be started manually (`workflow_dispatch`) without publishing.
- **Leftover Detection in `--check`**: `select-to-speech --check` warns about leftovers of the old per-user installation (onefile binary, systemd user service, onefile caches) and prints the cleanup command.

### Changed
- **Standalone Backend Instead of Onefile**: The Nuitka backend is now built with `--standalone` and installed as a directory. The onefile build unpacked ~520 MB into `~/.cache/select-to-speech/<version>/` (one copy per version, never removed) and took 2.3–3.9 s to answer `/status`; the standalone build answers in ~0.7 s, with about half the memory at idle (~610 MB instead of ~1.1 GB, measured on the same machine).
- **Slim Language Detector**: The release builds lingua (`packaging/build-lingua.sh`, pinned lingua-rs v1.8.0 = lingua-language-detector 2.2.0) with only the 10 languages the app can speak, instead of the PyPI wheel that embeds the models of all 75 languages (290 MB on disk). The installed backend shrinks from 471 MB to 211 MB and each package is ~85 MB (the previous onefile binary alone was 549 MB). `tests/test_packaging.py` keeps the list in sync with `_LINGUA_LANGUAGES`.
- **Release Builds on Ubuntu 22.04**: All release jobs run on `ubuntu-22.04` (glibc 2.35) instead of `ubuntu-latest`, so the binaries also run on Debian 12 and Ubuntu 22.04; backend dependencies are installed from `uv.lock` (`uv sync --frozen`) instead of being resolved fresh. Build steps live in `packaging/build-*.sh` and are the same in CI and locally.
- **Single CLI Entry Point**: Subcommands are flags of the `select-to-speech` command only: `select-to-speech --check`, `--audio-devices` and `--download`. The `select-to-speech-check`, `select-to-speech-audio`, `select-to-speech-download` and `select-to-speech-settings` aliases were removed (use `select-to-speech-gui --settings` for the settings window).
- **Faster GUI Startup**: The GUI no longer probes the backend socket (up to ~1 s of retries) when the socket file does not exist or the connection is refused, and launches the backend right away.
- **Installer Scripts**: `install.sh` now detects pacman/apt/dnf, downloads the matching package from the latest release, verifies its checksum and installs it with the package manager. `install-local.sh` (development) uses the same desktop/autostart files as the package and links the locally built GUI bundle. `uninstall.sh` now removes per-user installs (legacy layout, development install, onefile caches) and gained `--purge`.
- **Dart Debug Symbols Split Out**: The GUI is built with `--split-debug-info`; the symbols are kept as a CI artifact instead of inside `libapp.so`.

### Removed
- The `select-to-speech-backend-linux.tar.gz` / `select-to-speech-gui-linux.tar.gz` release assets, the systemd user service (`select-to-speech.service`), the root `select-to-speech.desktop` with its `select-to-speech-gui.desktop` symlink, and the `bin/*.sh` wrapper scripts.

### Fixed
- **Daemon Ignored SIGTERM**: `SelectToSpeechApp` replaced uvicorn's SIGTERM/SIGINT handlers with its own, which only set a flag nobody read while running inside the API server, so the backend never exited on SIGTERM and was left running when the GUI quit. The onefile bootstrap hid the problem by killing its child process. Signal handlers are now installed only by the standalone `run()` loop.
- **Failing `download_kokoro_cli` Tests**: The CLI subcommands parsed `sys.argv` themselves and choked on pytest's arguments; they now receive their arguments explicitly from the dispatcher.
- **GUI Build on GLib < 2.74**: `my_application.cc` used `G_APPLICATION_DEFAULT_FLAGS`, which does not exist on Ubuntu 22.04's GLib 2.72; added a compatibility define.
- **Bundled `libdartjni.so` Broke the Package Check**: The `jni` Dart package (transitive, Android-only via `dynamic_color`) ships `libdartjni.so`, which needs `libjvm.so` and cannot load on a desktop; `packaging/build-gui.sh` now removes it from the GUI bundle.
- **Slim Lingua Build Failed in CI**: `packaging/build-lingua.sh` now resolves `PYTHON` to an absolute path (it changes directory while building) and no longer fails with `git clone` when only `build/lingua-rs/target` was restored from the CI cache.
- **Flaky nfpm Download**: `packaging/build-packages.sh` retries the nfpm download on transient errors (e.g. HTTP 504).

## [v0.5.0] - 2026-10-31

### Added
- **System Dynamic Color Synchronization**: Integrated `dynamic_color` (`DynamicColorBuilder`) and native Linux XDG Desktop Portal / KDE Plasma (`kdeglobals`) accent color detection with live file-watcher updates to automatically generate harmonized Material 3 light and dark `ColorScheme`s from the operating system's accent color.
- **UI Animations & Micro-Interactions**:
  - Added smooth Material 3 tab transitions (`AnimatedSwitcher` with combined fade and vertical slide using `Curves.easeOutCubic`).
  - Added staggered entrance animations (`_StaggeredEntrance`) for settings cards on tab navigation.
  - Added pulsing border/glow animations and Material 3 keycap badges (`_KeycapBadge`) to `ShortcutRecorderWidget` when recording keyboard shortcuts, plus animated layout transitions (`AnimatedSize`) for model download progress bars and audio slider reset controls.

### Changed
- **More Vivid Color Scheme**: `ColorScheme.fromSeed` now uses `DynamicSchemeVariant.content`, which raises the primary accent chroma (48 instead of 36) while keeping the OS accent hue, so switches, sliders, focused fields, and filled buttons render noticeably more saturated in both light and dark themes.
- **Thicker Slider Tracks**: Raised the slider track height from 4px to 6px so the accent color is more visible on the speed/pitch/volume controls.
- **Card Header Icon Boxes Removed**: Section titles no longer wrap their icon in a 42px rounded `secondaryContainer` box; the icon is rendered directly next to the card title in the theme's primary color (26px).
- **xclip Dependency Removed**: X11 PRIMARY/CLIPBOARD selections from non-native XWayland applications are now read directly through python-Xlib (already bundled as a pynput dependency) instead of shelling out to `xclip`. The optional `xclip` system package was removed from `select-to-speech-check`, the README requirements, and the install commands; selections in XWayland apps now work out of the box.
- **General Tab Settings Reorganization**: Reorganized the General tab into four focused Material 3 cards — Appearance (GUI language, theme), Performance (inference threads, detected CPU), Text Processing (smart text formatting, neural punctuation restoration with its model download UI), and Diagnostics (debug logging) — instead of the previous two-card layout that mixed unrelated settings.
- **Settings Tile Layout**: Refactored switch tiles (`_buildM3SwitchTile`) from `SwitchListTile` to a row-based layout so the `Switch` stays aligned with the setting title instead of being vertically centered across the whole tile (previously most visible on the tall Neural Punctuation tile).
- **Per-Setting Icon Removal**: Individual settings inside a card no longer carry their own leading icons — the icon now appears only next to the card section title (e.g. Text Processing). Removed the 42px icon containers from all switch tiles (audio ducking, text normalization, neural punctuation, debug logging) and the small inline leading icons from the audio sliders (speed, pitch, volume). The setting description now renders directly beneath the setting title instead of being indented 56px to the right. Shortcut recorder fields in the Keyboard tab also lost their leading keyboard/recording icon and trailing edit pencil, leaving just the keycap badges.
- **Dropdown Icon Removal**: Removed the inline `prefixIcon` from all dropdown fields (voice model, default language, per-language voices, output device, modifier key, GUI language, inference threads) for a cleaner, more consistent form layout.

### Fixed
- **Hotkey Reads Stale Selection Instead of the Selected Text**: When pressing the read shortcut, only the start tone and a short blip were heard while the actual selected text was ignored. Root cause: the selection listener always preferred the Wayland primary selection whenever its content differed from the last spoken text, so a stale primary selection (e.g., an old terminal prompt) kept winning over the user's freshly selected/copied text that lived in the clipboard, and the stale prompt was spoken as a meaningless fragment. The listener now records per-source freshness via `wl-paste --watch` change events (Wayland primary and clipboard) plus content-change detection, and speaks whichever source changed most recently, so a fresh clipboard copy beats a stale primary, re-copying the same text is detected, and pressing the hotkey twice with no changes replays the same text. X11 sources from XWayland apps participate in the same freshness comparison.
- **Generic Taskbar Icon**: The running app showed a generic Wayland taskbar icon instead of the app icon because the Flutter Linux binary was still named `ui` from the project template, so the GTK window reported `app_id = "ui"` and no `.desktop` file matched it. Renamed the binary to `select-to-speech-gui` (`BINARY_NAME` in `src/ui/linux/CMakeLists.txt`), set the window title to "Select to Speech", set the GTK window icon name to `select-to-speech`, updated the wrapper scripts (`bin/select-to-speech-gui.sh`, `bin/select-to-speech-settings.sh`), updated `StartupWMClass` in `select-to-speech.desktop`, and changed the Wayland desktop-file symlink from `com.example.ui.desktop` to `select-to-speech-gui.desktop` in `install.sh` / `install-local.sh` (with cleanup of the stale symlink in `uninstall.sh`). Also replaced the placeholder GTK application ID `com.example.ui` with `com.selecttospeech.gui`.
- **Material 3 UI Refactoring**:
  - Migrated the entire Flutter settings interface (`src/ui/lib/main.dart`) to canonical Material 3 components and semantic `ColorScheme` / `TextTheme` design tokens.
  - Replaced the custom glassmorphic sidebar with an adaptive Material 3 `NavigationDrawer` (and `NavigationRail` on compact window widths) featuring stadium indicator pills and distinct selected/unselected icons.
  - Upgraded the theme selector in the General tab to a Material 3 `SegmentedButton`, replaced legacy buttons with `FilledButton.icon` / `FilledButton.tonalIcon`, and styled switches with Material 3 checkmark `thumbIcon`s.

## [v0.4.1] - 2026-10-25

### Fixed
- **Precompiled Backend Garbled Speech on Non-English Text**: Fixed a critical bug in the pre-compiled Nuitka release where Italian (and other non-English) text was read as unintelligible syllable fragments, while English was mostly correct.
  - **Root cause**: the release CI installs dependencies with `uv pip install --system .`, which ignores `uv.lock` and resolves `sherpa-onnx>=1.13.0` fresh from PyPI. The v0.4.0 build silently picked up the newly released `sherpa-onnx` 2.0.0, which removed the espeak-ng G2P engine from Kokoro TTS ("Deprecated. Ignored since v2.0.0: espeak-ng is no longer used"). Without espeak-ng, only lexicon-based phonemization remains (`lexicon-us-en.txt` covers English), so Italian words could no longer be phonemized and were pronounced as garbled fragments. Local installations via `install-local.sh` (`uv sync`) honor `uv.lock` (sherpa-onnx 1.13.8) and were unaffected.
  - Pinned `sherpa-onnx` and `sherpa-onnx-core` to `>=1.13.x,<2.0.0` in `pyproject.toml` so both lockfile-based and fresh PyPI resolution stay on the 1.x line with espeak-ng support.
  - Added a runtime version guard in `KokoroEngine._init_tts` that refuses to initialize and logs a clear error if `sherpa-onnx >= 2.0.0` is detected (preventing silently garbled multi-language speech in future builds).

## [v0.4.0] - 2026-10-24

### Added
- **Sherpa-ONNX TTS Engine Integration**: Migrated the TTS engine backend from `kokoro-onnx` to `sherpa-onnx` (`OfflineTts`), leveraging native self-contained C++ bindings with built-in ONNX Runtime and espeak-ng.
- **Native C++ Streaming & Immediate Abort**: Implemented native streaming generation using Sherpa-ONNX's C++ callback (`callback(samples, progress) -> int`). Audio samples are emitted as each sentence batch is computed, and setting `stop_event` aborts ongoing neural inference directly at the C++ level.
- **Hardware Auto-Detection & Inference Threading**: Added automatic CPU topology detection and thread scaling configuration (`num_threads` / `provider`). Added a `/hardware` endpoint in FastAPI and a thread configuration selector with CPU chip badge in the Flutter settings UI.
- **Smart Text Formatting & De-Hyphenation**: Implemented `src/select_to_speech/text_normalizer.py` to fix soft line breaks from PDFs and terminal windows, automatically rejoining hyphenated words across line wraps (`de-hyphenation`) and formatting list/bullet items with clear pauses.
- **Neural Punctuation Restoration**: Added optional AI-based punctuation restoration powered by `sherpa-onnx.OfflinePunctuation` (`CT-Transformer INT8`, supporting English and Chinese) with lazy on-demand download management and toggles in the Flutter GUI.
- **Automated Legacy Model Cleanup**: Added automatic removal of obsolete `kokoro-onnx` model files (`kokoro-v1.0.onnx`, `voices-v1.0.bin`, etc.) to free disk space upon downloading sherpa-onnx models.
- **Config Migration**: Automatic migration of legacy model identifiers (`kokoro-v1.0` -> `kokoro-multi-lang-v1_0`, `kokoro-v1.0-int8` -> `kokoro-int8-multi-lang-v1_0`).
- **Comprehensive System Checks**: Expanded `system_check.py` to verify required C audio backend (`portaudio` / `libportaudio.so`), Kokoro TTS voice model files, and optional audio ducking server library (`libpulse` / PulseAudio / PipeWire) with localized explanations in English, Italian, French, and Spanish.

### Changed
- **Natural Text Segmentation**: Replaced artificial fixed-character regex chunking (`max_chars=80`) with native sentence-level synthesis, significantly improving speech prosody, naturalness, and intonation for long paragraphs.
- **Dependencies**: Removed `kokoro-onnx`, `misaki`, `onnxruntime`, and `soundfile` (along with `cffi` and `pycparser`) in favor of `sherpa-onnx`, `sherpa-onnx-core`, and Python's standard library `wave` module.
- **Model Distribution Format**: Models are now fetched as bundled `.tar.bz2` packages directly from the official `k2-fsa/sherpa-onnx` releases, containing ONNX weights, float32 voices binary, tokens, and lexicons.
- **CI & Build Pipeline (Unified Single Binary with Nuitka)**:
  - Consolidated the 4 separate Nuitka `--onefile` builds (`select-to-speech`, `select-to-speech-check`, `select-to-speech-audio`, `select-to-speech-download`) into a single unified multi-call binary with lightweight symlinks and a fast pre-import CLI dispatcher (checking both `sys.argv[0]` and `NUITKA_ONEFILE_BINARY`), cutting release archive size and CI compilation time by ~75%.
  - Enabled Nuitka Link-Time Optimization (`--lto=yes`), `--python-flag=no_site,no_docstrings,no_asserts`, and persistent extraction cache (`--onefile-tempdir-spec`) for near-instantaneous startup after first run.
  - Fixed Nuitka packaging flags by removing `sherpa_onnx_core`, `soundfile`, `_soundfile_data`, and `_cffi_backend`, adding `pedalboard_native` and `Xlib`, and excluding non-Linux `pynput` backends (`_darwin`, `_win32`), `pulsectl.tests`, and `sherpa_onnx.cli`.
  - Updated `AudioPlayer` and `system_check` to catch `(ImportError, OSError)` when loading optional `pulsectl` / `pyaudio` C libraries in compiled Nuitka builds, and updated `AudioDucker` to recognize the unpacked Nuitka binary name (`run_main`).
- **Runtime Performance Optimizations**:
  - **Zero-WAV-Copy Streaming**: Eliminated redundant in-memory WAV encoding (`soundfile.write`) and decoding (`wave.open`) between `KokoroEngine.synthesize_stream` and `AudioPlayer.play_stream` by passing raw `float32` NumPy arrays directly through the streaming queue, and reused a single `Pedalboard` instance across chunks when pitch shifting is active.
  - **Selective Language Detector Loading**: Filtered `SelectToSpeechApp._build_lingua_detector` to load only languages that have an active voice model configured instead of all 10 languages unconditionally, reducing startup time and RAM footprint.
  - **Persistent Earcon PyAudio & Tone Cache**: Cached synthetic sine wave tones via `functools.lru_cache` and reused a persistent `pyaudio.PyAudio` instance in `SoundFeedback`, eliminating 50–150ms PortAudio device re-scans on every hotkey press.
  - **Persistent PulseAudio Ducker Connection**: Reused a persistent `pulsectl.Pulse` connection in `AudioDucker` worker thread and restricted volume maximization to the daemon's own PID / application name.
  - **Precompiled Regexes & OCR Language Cache**: Precompiled all regular expressions at module level in `tts_engine.py` and `text_normalizer.py`, fixed missing cache return in `OcrEngine.get_available_languages()`, and streamed punctuation model archive downloads directly to disk in `punctuation_engine.py`.
- **Settings UI**: Updated model selector and download handlers in the Flutter GUI to use Sherpa Kokoro models.

### Fixed
- **Audio Output Buffer Truncation**: Fixed an issue in `AudioPlayer` (`play` and `play_stream`) where the trailing 1–2 seconds of speech were abruptly cut off because `stop_stream()` was called before the hardware output buffer finished draining.
- **Language Detection Misclassification & Routing**: Fixed a bug in `main.py` where short Italian texts or sentences containing borrowed words (e.g. "rock", "app", "develop") were falsely classified as English, overriding the user's default language and producing unintelligible speech with American English G2P (`af_heart`). Added confidence scoring thresholds and prioritization for the configured default language.
- **Typographical Apostrophe & Punctuation Sanitization**: Normalized curly apostrophes (`’`, `‘`, `ʼ`, `´`, ``` ` ```) and quotes (`“`, `”`, `«`, `»`) to standard ASCII equivalents in `tts_engine.py` before sanitization, preventing words from being joined together (e.g. `l’app` becoming `lapp`, `c’è` becoming `cè`) and garbling pronunciation.
- **Smart Line Break & Verse Segmentation**: Enhanced `text_normalizer.py` and `tts_engine.py` to insert natural pauses and sentence boundaries on multiline selections (such as song lyrics, poems, and headings) when lines start with uppercase letters or end without punctuation.
- **Shortcut Double-Trigger & Zombie Playback Fix**: Fixed an issue where stopping playback with the stop shortcut and immediately triggering reading caused duplicate executions and re-read the previous stale text.
  - Added debouncing (`350ms`) to shortcut triggers and serial execution locks (`_shortcut_lock`) preventing race conditions between concurrent triggers.
  - Reset `last_selection` to empty upon explicit stop so that cleared or newly selected texts are evaluated freshly.
  - Fixed `AudioPlayer.play_stream` to check for stop requests with a timeout when waiting for chunks from the synthesis queue.
  - Fixed `KeyboardHandler.stop` on Linux X11/XWayland to explicitly flush the record context and join the background listener thread.
- **Workaround Cleanup**: Removed monkey-patches for Kokoro tokenizer length truncation, espeak language tag stripping, and Nuitka bundle `config.json` extraction, now handled natively by sherpa-onnx.
- **Desktop Entry & Cross-Distro GUI Compatibility**:
  - Fixed `select-to-speech.desktop` validation errors by adding the required `Actions=Settings;` declaration and `AudioVideo` main category, and added `kbuildsycoca6`/`kbuildsycoca5` cache refresh to `install.sh`, `install-local.sh`, and `uninstall.sh` so the application immediately appears in the KDE Plasma launcher.
  - Fixed pre-compiled Flutter GUI startup crash (`libayatana-indicator3.so.7: cannot open shared object file`) on Arch/CachyOS/Fedora by stripping unused Ubuntu transitive `DT_NEEDED` entries (`libayatana-indicator3.so.7`, `libayatana-ido3-0.4.so.0`) in CI/CMake and adding compatibility symlinks in `install.sh` and wrapper scripts.

## [v0.3.3] - 2026-09-10

### Fixed
- **Pipe Buffer Saturation Deadlock**: Fixed a critical issue where the Python backend would hang indefinitely after reading a few texts due to standard output and error pipes filling the 64 KB Linux kernel buffer when launched by the Flutter UI (`Process.start`). The UI now continuously drains and decodes `stdout` and `stderr` streams.
- **Log Rotation**: Upgraded the file logger from `FileHandler` to `RotatingFileHandler` (5MB max per file, 2 backups) to prevent unlimited growth of `~/.local/state/select-to-speech/app.log`.

## [v0.3.2] - 2026-08-29

### Added
- **Dynamic Kokoro Model Reloading**: Added dynamic runtime reloading of Kokoro TTS models when configuration changes without requiring an application restart. Thread-safe updates deallocate previous ONNX sessions and initialize the new model lazily on demand.
- **Kokoro Model Pre-warming (Warmup)**: Added background model pre-warming on daemon startup that pre-allocates ONNX runtime execution buffers, reducing cold-start first-byte synthesis latency from ~1.5s down to sub-100ms.
- **Quantized Kokoro Models**: Integrated support for FP16 (~170MB) and INT8 (~89MB) quantized Kokoro models, offering significant disk space and RAM savings with nearly indistinguishable audio quality.
- **Dynamic Model Selection**: The UI now fetches available models dynamically from the backend and allows seamless switching between them.
- **Dynamic Language Filtering**: The language selection dropdown now dynamically filters to display only the languages supported by the currently selected voice model.

### Changed
- **Asynchronous Audio Ducking**: Refactored `AudioDucker` to lower and restore background volumes in dedicated non-blocking threads, eliminating a 20–40ms latency stall on audio playback start.
- **PortAudio Device Caching**: Cached output audio devices to avoid repeated PortAudio descriptor scans on every playback request.
- **Persistent Selection Listener Executor**: Replaced per-call ThreadPoolExecutor lifecycle with a reusable thread pool for Wayland and X11 clipboard queries.
- **Deduplicated Text Sanitization**: Optimized TTS text chunking to avoid redundant preprocessing passes.
- **Voice Model Dropdown & Dynamic Download**: Replaced the free-form text input for **Voice Model** in the settings UI with a dropdown selector (currently featuring `Kokoro v1.0 (82M)`). Renamed the download button from "Re-download" to "Download" across all languages, and configured it to be visible only when the model files are not installed locally or while a download is actively in progress.
- **Model Display Labels**: Standardized the formatting of model display names in the UI dropdown to consistently include precision and approximate download size (`Kokoro v1.0 (FP32, ~340 MB)`, `Kokoro v1.0 (FP16, ~175 MB)`, `Kokoro v1.0 (INT8, ~114 MB)`).
- **Backend Model Status API**: Added `/model_installed` endpoint to query whether model files are present on the system.
- **SVG Icon & Desktop Launcher Integration**: Adjusted the `viewBox` in `select_to_speech_tray_icon.svg` to tightly frame the graphic (removing large transparent margins) and ensured proper icon path resolution in the `.desktop` file and system icon directories, preventing fallback placeholder icons in the launcher and taskbar.
- **Nuitka Packaging & CI System Dependencies**: Updated and completed Nuitka include flags for packages and package data (`lingua`, `pedalboard`, `soundfile`, `pyaudio`, `pynput`, `emoji`, `requests`, `certifi`, `yaml`) and ensured required CI system dependencies are present.

### Fixed
- **CI Build Configuration & Check Entry Point**: Fixed the Flutter build configuration and resolved the `select-to-speech-check` CLI entry point execution in CI workflows.

## [v0.3.1] - 2026-08-13

### Fixed
- **Precompiled Release Audio Ducking**: Included `pulsectl` package in the Nuitka build process to fix audio ducking silently failing in the precompiled standalone backend.
- **Settings UI Startup Timeout**: Increased the UI's retry count and timeout logic when fetching configuration on the very first launch. This prevents an empty settings page error caused by the longer startup extraction time of the precompiled Nuitka backend.

## [v0.3.0] - 2026-08-12

### Added
- **Emoji Text-to-Speech**: Added the ability for the TTS engine to naturally read emojis. Emojis are now automatically translated into text in the user's selected language (e.g., "😊" -> "faccina sorridente" in Italian) before synthesis, using the `emoji` package.
- **Audio Ducking**: Added an audio ducking feature (with UI toggle) that automatically lowers the volume of other playing applications (like browsers or music players) while the text-to-speech voice is active, restoring their original volume when synthesis finishes.

### Changed
- **Unified Application Icon**: Configured the `.desktop` file to use the custom SVG logo (`select-to-speech.svg`) instead of the generic system `audio-headphones` icon.
- **Window Icon Fix**: Added `StartupWMClass=com.example.ui` to the `.desktop` file to ensure Wayland and X11 correctly associate the running settings window with the application's `.desktop` file and icon.
- **Installer Updates**: Updated `install.sh` and `uninstall.sh` to correctly install and remove the SVG icon into the user's `~/.local/share/icons/hicolor/scalable/apps/` directory.

### Fixed
- **Missing OCR Translation**: Fixed a UI issue where the OCR shortcut label would incorrectly display the internal variable name (`ocr_key`) by adding proper translations for all supported languages.

## [v0.2.5] - 2026-08-09

### Changed
- **CI/CD Workflow Overhaul**: Comprehensive improvements to `.github/workflows/release.yml`:
  - Switched from `pip` to `uv` for dependency installation, consistent with project tooling.
  - Deduplicated Nuitka build commands into a reusable shell function with shared flags array.
  - Added `allow-prereleases: true` for Python 3.14 setup to prevent CI failures.
  - Configured `ccache` properly with `hendrikmuhs/ccache-action` for faster recompilation.
  - Added `pip` caching via `actions/setup-python` cache option.
  - Pinned Flutter version to `3.32.x` for reproducible builds.
  - Added explicit `flutter pub get` step before Flutter build.
  - Removed harmful `tray_manager_patched/lib` overwrite that replaced patched code with vanilla pub.dev version.
  - Added `concurrency` group to prevent duplicate release builds.
  - Added smoke tests for compiled binaries.
  - Improved tar packaging with dedicated `dist/` directory.
  - Enhanced GitHub Release with auto-generated release notes and descriptive name.

### Fixed
- **Date Reading Validation**: Fixed an issue where slashes (`/`) and hyphens (`-`) in dates were incorrectly read as mathematical operations ("divided by", "minus") by the TTS engine. Added recognition for major Anglo-Saxon and European date formats (e.g., DD/MM/YYYY, MM/DD/YYYY, YYYY-MM-DD, MM/YYYY) to preserve their native formatting and allow the TTS to read them naturally as dates.

## [v0.2.4] - 2026-08-05

### Added
- **Interactive Shortcut Recording**: Replaced standard text inputs for shortcut configuration with an interactive widget that listens to physical keystrokes, eliminating the need to manually type key names (e.g., "esc", "ctrl").
- **OCR Language Selection**: Added a dropdown menu in the OCR tab to select the Tesseract OCR language, with dynamic fetching of installed language packs. The backend now respects this setting during OCR extraction.

### Changed
- **UI Settings Sidebar**: Renamed the existing "Shortcuts" tab to "OCR" and created a new dedicated "Shortcuts" tab to manage all keyboard shortcuts, updating the sidebar layout to support 5 tabs instead of 4.

## [v0.2.3] - 2026-07-26

### Added
- **Nuitka Backend Compilation**: Added a new CI job (`build-backend`) in `.github/workflows/release.yml` to compile the Python backend and entry points (`select-to-speech`, `select-to-speech-check`, `select-to-speech-audio`, `select-to-speech-download`) into a standalone binary tarball (`select-to-speech-backend-linux.tar.gz`).
- **Binary-Only Installation**: Created a new `install.sh` designed for end-users that automatically downloads pre-compiled backend and GUI tarballs from GitHub Releases, completely removing the dependency on `uv`, `pip`, or a local Python toolchain.
- **Multilingual System Check (`select-to-speech-check`)**: Added full localization (`en`, `it`, `fr`, `es`) and automatic system language detection (`LC_ALL`, `LANG`, or `locale`) for dependency check descriptions and installation instructions, with English (`en`) as the fallback default and an explicit CLI override option (`--lang en|it|fr|es`).
- **Language-Adaptive Currency Reading**: Added intelligent text normalization (`preprocess_text`) across all Kokoro supported languages (`en`, `it`, `es`, `fr`, `de`, `pt`, `ja`, `zh`, `hi`, `ko`) for currency symbols (`$`, `€`, `£`, `¥`, `₹`, `₽`, `₩`, `¢`, `฿`, `₺`, `₴`), automatically converting prefix notation (`$100`, `$100 milioni`) and suffix/standalone symbols (`50€`) into naturally spoken words (`100 dollari`, `100 milioni dollari`, `50 euro`, etc.) adapted to the detected language.
- **OCR System Checks**: Added diagnostic verification of OCR dependencies (`tesseract` CLI with language packs `tesseract-data-ita` / `tesseract-data-eng`, plus screen capture tools `spectacle` and `slurp` + `grim`) to `select-to-speech-check` (`system_check.py`), reporting installed OCR capabilities and precise installation instructions (`sudo pacman -S tesseract tesseract-data-ita tesseract-data-eng spectacle slurp grim`) when needed.

### Changed
- **Local Installation**: Refactored `install-local.sh` to strictly handle local installations from source code (requiring local `uv` and `flutter`), completely removing fallback remote download logic.

### Fixed
- **Nuitka Backend Compilation**: Fixed a critical `ImportError` on backend startup caused by compiling `main.py` directly instead of treating it as a module (`select_to_speech.main`), which broke relative imports.
- **FastAPI / Uvicorn Missing Modules**: Added explicit Nuitka `--include-package` flags for `uvicorn`, `fastapi`, and `pydantic` to prevent dynamic import errors when starting the backend server.
- **Installation Script (`install.sh`)**: Added `$HOME/.cargo/bin` alongside `$HOME/.local/bin` to `$PATH` when automatically installing `uv` to ensure seamless detection across different Linux configurations.
- **Kokoro ONNX Token Truncation**: Fixed `IndexError: index 510 is out of bounds for axis 0 with size 510` in `kokoro_onnx` when phoneme sequences exceed model capacity by intercepting and truncating tokenized sequences to 509 tokens and chunking long text in `synthesize()`.
- **Audio Stream Concurrency & Race Conditions**: Added `_play_lock` around `play()` and `play_stream()` in `AudioPlayer` with clean state reset (`_stop_requested = False`) upon lock acquisition, and guarded `stream.write()` with `_stream_lock` to prevent crashes, freezes, or blocked playback when rapid hotkey presses interrupt ongoing audio.
- **Screen Capture Timeouts & Concurrency**: Added timeouts (`30s` for `spectacle`/`slurp`, `10s` for `grim`) and concurrency checks in `_on_ocr_pressed` to prevent deadlocks and infinite hangs when screen capture tools fail or cancel.

## [v0.2.2] - 2026-07-12

### Added
- **Audio Feedback (Earcons)**: Added synthetic, non-blocking audio feedback tones (`sound_feedback` option in `config.py`) for text selection start, OCR region selection activation, OCR success, and audio error alerts.
- **Screen OCR & Read**: Added support for capturing a rectangular region of the screen (`Alt + r` default shortcut) using KDE Spectacle (`spectacle -r -b -n`) and reading extracted text via CLI `tesseract` OCR.
- **OCR Shortcut Configuration**: Added configurable OCR hotkey setting (`ocr_key`) in `config.py` and editable directly from the Flutter GUI Keyboard Shortcuts tab.

### Changed
- **Screen OCR Capture Tool**: Configured KDE Spectacle with `-k` (`--release-capture`) for immediate region capture on click-and-release as the primary capture tool on KDE Wayland systems, with `slurp` + `grim` as fallback for wlroots environments.
- **Auto-Save Settings**: Removed the manual "Save Settings" button. Settings are now saved automatically and silently in the background when changed.

### Fixed
- **TTS Chunking Crash**: Fixed an `IndexError: index 510 is out of bounds` crash in Kokoro TTS caused by unpunctuated OCR segments exceeding 510 tokens by adding automatic word-level fallback chunking.
- **OCR Language Handling**: Filtered out `osd` from Tesseract available languages and added warning logs when requested language packs are missing.


## [v0.2.1] - 2026-06-21

### Added
- **Quick Install**: Restructured `install.sh` to support remote installation via `curl`, automatically downloading pre-compiled releases and avoiding local build steps for end-users.
- **Light Theme**: Implemented a new light theme for the Flutter GUI settings window.
- **Theme Selection Config**: Added `theme_mode` configuration option in `config.py` supporting `dark`, `light`, and `system` modes.

### Fixed / Chore
- **UI Code Cleanup**: Resolved all Flutter static analysis warnings and deprecations in `main.dart` and `widget_test.dart` to maintain a clean, warning-free UI codebase.

## [v0.2.0] - 2026-06-14

### Added
- **Single Instance Behavior**: Implemented single instance behavior using `GApplication` on Linux to prevent multiple instances of the app from running concurrently.
- **Background Mode**: Added support for running the GUI in the background upon closing the window.
- **UI Layout Redesign**: Re-architected the GUI settings panel with a modern left sidebar, centered layout, and relocated the save button to the bottom-right corner.
- **SVG Tray Icon**: Switched from traditional tray icons to a cleaner SVG tray icon.

### Changed / Refactored
- **App Indicator**: Migrated from deprecated `app_indicator_new` to `g_object_new` for better Linux integration.
- **Build System**: Updated `install.sh` to compile the Flutter GUI during installation.

## [v0.1.0] - 2026-06-12

### Added
- **GUI Migration**: Fully migrated the settings GUI from Python to Flutter.
- **FastAPI Backend**: Re-implemented the daemon backend using FastAPI.
- **Internationalization (i18n)**: Implemented full GUI internationalization in Flutter (with auto-compilation of translation files on install/runtime).
- **Audio Improvements**: Voices now read math symbols and dots in URLs/filenames. Added a clipboard fallback mechanism to read the last selected clipboard text.
- **CI/CD Workflow**: Added GitHub Actions workflow to build and package Linux GUI releases, supporting automated asset uploads.
