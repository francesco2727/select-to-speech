# Select-to-Speech

Designed specifically for people with visual impairments, reading difficulties, or anyone requiring effortless audio feedback, Select-to-Speech is a text-to-speech application for Linux (Wayland-native) and Windows 10/11 that reads selected text aloud using a simple keyboard shortcut. It supports multilingual automatic language detection and streaming audio playback with natural voices.

## Features

- **Designed for accessibility** — tailored for visually impaired users to instantly listen to any on-screen text without complex screen reader setup
- **Read selected text** — highlight any text and press a hotkey to hear it spoken
- **Screen OCR & read** — draw a screen region (`Alt + r`) on the app's own overlay, which freezes and dims the screen, to extract text via Tesseract and read it aloud. No screenshot program is needed: it works on KDE Plasma and on wlroots compositors (Sway, Hyprland), and on Windows
- **Read under the pointer** — point the mouse at any text, even text that cannot be selected, and press `Alt + E` to hear its paragraph. On Windows the text comes from the application itself through UI Automation when it exposes it (documents, web pages, buttons), otherwise from OCR; on KDE Plasma it is recognised from the screen around the pointer. Made for people who work with a screen magnifier
- **Automatic language detection** — switches voice per language segment (e.g. Italian + English in the same paragraph)
- **Multilingual text normalization** — automatically converts math operators (`+`, `-`, `%`, etc.) and currency symbols (`$`, `€`, `£`, `¥`, etc.) into natural spoken words based on the detected language
- **TTS engines** — [Sherpa-ONNX](https://github.com/k2-fsa/sherpa-onnx) running Kokoro (one model, natural voices for 8 languages), Piper (184 lightweight voices in 42 languages) or Supertonic (one fast model for 31 languages), fully offline with a native C++ runtime
- **System tray GUI** — native tray icon with settings window
- **Pause / resume / stop** playback from tray or keyboard

---

## Installation

Select-to-Speech ships as a native package for **Arch Linux**, **Debian/Ubuntu** and **Fedora**
(x86_64; Debian 12 / Ubuntu 22.04 or newer). The package manager installs the required system
dependencies, and updates/removal go through it as well. For Windows there is an installer:
see [Windows](#windows).

### Quick install

```bash
curl -fsSL https://raw.githubusercontent.com/francesco2727/select-to-speech/main/install.sh | bash
```

The script picks the right package for your distribution from the
[latest release](https://github.com/francesco2727/select-to-speech/releases/latest), verifies its
checksum, installs it with `pacman`, `apt` or `dnf`, removes leftovers of old per-user installs
and starts the app.

### Manual install

Download the package for your distribution from the
[releases page](https://github.com/francesco2727/select-to-speech/releases/latest), then:

```bash
sudo pacman -U select-to-speech-*.pkg.tar.zst     # Arch Linux and derivatives
sudo apt install ./select-to-speech_*_amd64.deb   # Debian, Ubuntu and derivatives
sudo dnf install ./select-to-speech-*.x86_64.rpm  # Fedora
```

Select-to-Speech then starts automatically at login (XDG autostart; disable it from your
desktop's autostart settings). To start it right away, launch **Select to Speech** from the
application menu.

The Kokoro voice model (~350 MB) is downloaded on first use (a notification says so, and
reading starts once it is ready), or from **Settings**. To download it in advance:

```bash
select-to-speech --download
```

### Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/francesco2727/select-to-speech/main/uninstall.sh | bash
```

This removes the `select-to-speech` package through your package manager (it asks for `sudo`),
or you can remove the package yourself. Add `--purge` to also delete config, voice models and
logs; otherwise they are kept in `~/.config/select-to-speech/`, `~/.local/share/select-to-speech/` and
`~/.local/state/select-to-speech/`.

### Upgrading from v0.5 or older

Older versions were installed per user in `~/.local`, with a systemd user service that would
shadow the package. `install.sh` cleans this up automatically; if you install the package
manually, run this first (config and voices are kept):

```bash
curl -fsSL https://raw.githubusercontent.com/francesco2727/select-to-speech/main/uninstall.sh | bash -s -- --user-only
```

`select-to-speech --check` warns if any leftovers are still present.

---

## Requirements

Installed automatically with the package:

- **`wl-clipboard`** (`wl-paste`): reads the selected text on Wayland.
- **GTK 3** and **EGL**: settings window and system tray icon (a StatusNotifierItem over D-Bus, no `libayatana-appindicator` needed).
- **PortAudio**: audio output.
- **libpulse**: lowers other applications' volume while reading (PipeWire and PulseAudio).

> **XWayland compatibility is built in**: selections inside X11 applications running under
> XWayland are read directly through python-Xlib, so no extra package (e.g. `xclip`) is required.

### Building from source (`install-local.sh`)

The development install compiles `pyaudio` and the Flutter GUI, so it also needs the PortAudio headers, a C compiler and the GTK 3, X11 and Xi development files (plus the [Flutter SDK](https://docs.flutter.dev/get-started/install/linux), 3.50 or later):

| Arch | Debian / Ubuntu | Fedora |
|---|---|---|
| `sudo pacman -S portaudio base-devel gtk3 libx11 libxi` | `sudo apt install portaudio19-dev build-essential libgtk-3-dev libx11-dev libxi-dev` | `sudo dnf install portaudio-devel gcc gtk3-devel libX11-devel libXi-devel` |

`install-local.sh` checks for the headers and prints this hint if they are missing.

### Shortcuts on GNOME and KDE Plasma (Wayland)

On Wayland applications cannot simply listen to the keyboard. On **GNOME 48** (Ubuntu 25.04,
Fedora 42, Debian 14 and newer) and **KDE Plasma 5.27** and newer the app asks the desktop for
its shortcuts through the GlobalShortcuts portal: the first time it starts, the desktop shows a
dialog to allow them, and remembers the answer. The desktop then keeps those keys for the app,
so the application in front no longer receives them (before, on KDE, `Alt + T` both started
the reading and opened Firefox's Tools menu). The desktop takes the app's keys only the first
time: after that the shortcuts are changed in the desktop's own settings (below). The Keyboard
tab of the app then shows the keys the desktop uses, read-only, with a button that opens the
desktop's page of the app's shortcuts (where the portal offers it, as on KDE). A key changed in
`config.yaml` is not taken either: the app says aloud where to change it. Unlike Windows, pause
and stop (`Alt + W`, `Alt + S`) are held all the time, not only while something is being read:
binding them for each reading would show the dialog every time.

- **GNOME**: the keys can be changed or allowed later in **GNOME Settings → Apps → Select to
  Speech**. Only reading, pause and stop are held: screen reading (`Alt + R`) and reading under
  the pointer (`Alt + E`) are not available on GNOME. `Alt + Esc` switches windows there, so the
  default reading shortcut is **`Alt + Q`**. Before GNOME 48 (Ubuntu 24.04, Debian 13) there is
  no such portal: the shortcuts work only while an X11 application is in front, and the
  Keyboard tab of the settings says so.
- **KDE Plasma**: every shortcut is held, and they can be changed in **System Settings →
  Keyboard → Shortcuts**. Without the portal the app listens to the keyboard as before.

Firefox shows its menu bar when Alt is pressed and released alone, and that is all it sees of
an `Alt + …` shortcut held by the desktop. To stop it, set `ui.key.menuAccessKeyFocuses` to
`false` in `about:config` (the menus still open with `Alt + F`, `Alt + T`, …), or choose a
modifier other than Alt for the shortcuts.

### Optional: screen text recognition (OCR, `Alt + R`)

| | Arch | Debian / Ubuntu | Fedora |
|---|---|---|---|
| OCR engine + languages | `tesseract tesseract-data-eng tesseract-data-ita` | `tesseract-ocr tesseract-ocr-eng tesseract-ocr-ita` | `tesseract tesseract-langpack-eng tesseract-langpack-ita` |

On Debian/Ubuntu and Fedora the OCR engine is installed by default as a recommended package.
Install additional Tesseract language packs for other languages.

The screen region is chosen on the app's own overlay: no screenshot program has to be installed.
When `Alt + R` is pressed every monitor is photographed and shown dimmed, as it was at that
moment (open menus included); drag a rectangle over it, or cancel with `Esc` or the right mouse
button. It works on **Wayland with KDE Plasma** (KWin takes the photographs) and with **wlroots
compositors** such as Sway and Hyprland (`wlr-screencopy`). With the KDE screen magnifier (the
Zoom effect) on, the overlay shows the screen as it is and the magnifier keeps following the
mouse over it. GNOME offers neither way: there the shortcut says that it is not available.

### Optional: reading under the pointer (`Alt + E`)

On Linux it works on **KDE Plasma 6 on Wayland**: KWin tells the app where the pointer is (a
short script loaded over D-Bus for each reading) and photographs the window under it, which
comes out whole even while the screen magnifier (the Zoom effect) shows only a part of it: a
paragraph cut by the magnifier is read to its end. Where there is no window under the pointer,
its screen is photographed. It needs Tesseract, as above. Other desktops (GNOME, Sway, Hyprland)
give no way to know where the pointer
is: there the shortcut says that it is not available.

Without Tesseract, `Alt + R` tells you aloud (in your default voice language) that it needs to be installed, and the OCR tab of the settings says so too.

Check what is installed at any time with:

```bash
select-to-speech --check
```

---

## Windows

Windows 10 and 11, 64-bit (Intel/AMD; Windows 11 on ARM runs the same build through its x64
emulation, which has not been tried on a real device).

### Install

Download `select-to-speech-<version>-setup.exe` from the
[releases page](https://github.com/francesco2727/select-to-speech/releases/latest) and run it.
It installs for the current user only, in `%LOCALAPPDATA%\Programs\Select to Speech`, and does
not ask for administrator rights. The installer can start the app when you sign in (an option
during setup) and adds **Select to Speech** to the Start menu; the app then lives in the
notification area.

The installer is not signed, so Windows shows the "Windows protected your PC" (SmartScreen)
warning: choose **More info → Run anyway**. You can check the download against `SHA256SUMS` on
the releases page:

```powershell
Get-FileHash .\select-to-speech-*-setup.exe -Algorithm SHA256
```

To update, run the newer installer: it closes the running app and replaces it. To remove the
app use **Settings → Apps → Installed apps**; the uninstaller asks whether to delete settings,
downloaded voices and logs too (they are kept by default).

### Voices

Out of the box the app speaks with the voices installed in Windows, with nothing to download.
Add voices for other languages in **Settings → Time & language → Speech**. Their quality is
lower than Kokoro's and Piper's, which are available on Windows too: pick the engine in
**Settings → Voice** of the app. The "natural" voices of Narrator cannot be used by other apps.

### Shortcuts

The same as on Linux: `Alt + Esc` reads the selection, `Alt + R` reads a screen region,
`Alt + W` pauses and `Alt + S` stops. On Windows a registered shortcut is taken away from every
other application, so pause and stop are held only while something is being read; a shortcut
that another program already holds is reported in the Keyboard tab of the settings.

The selected text is read by sending the copy shortcut to the application in front; the
clipboard is put back as it was afterwards.

`Alt + E` reads the paragraph under the mouse pointer. Applications that expose their text to
accessibility tools (Word, Edge, Notepad, Windows Terminal, buttons and menus) give the exact
text at once; for everything else (images, scanned PDFs) the screen around the pointer is read
with Tesseract.

### Screen text recognition (OCR)

`Alt + R` dims the screen: drag a rectangle over the text to read, on any monitor. `Esc`
or the right mouse button cancel. The clipboard is not used. It needs
[Tesseract](https://github.com/UB-Mannheim/tesseract/wiki):

```powershell
winget install -e --id UB-Mannheim.TesseractOCR
```

Its installer lets you choose additional languages. Tesseract does not need to be on `PATH`.

### Files and command line

| | |
|---|---|
| Settings | `%LOCALAPPDATA%\select-to-speech\config\config.yaml` |
| Downloaded voices | `%LOCALAPPDATA%\select-to-speech\data\` |
| Log | `%LOCALAPPDATA%\select-to-speech\state\app.log` |

The command line program is not added to `PATH`:

```powershell
& "$env:LOCALAPPDATA\Programs\Select to Speech\backend\select-to-speech.exe" --check
```

---

## Command line

```bash
select-to-speech --check            # check system dependencies, voice models and old installs
select-to-speech --audio-devices    # list audio output devices (to find device_id)
select-to-speech --download         # download the Kokoro voice model
select-to-speech --stop             # stop the running daemon and wait for it to exit
select-to-speech-gui --settings     # open the settings window
```

---

## Development

Requirements: [uv](https://docs.astral.sh/uv/) (Python 3.12+ is managed by it) and the
[Flutter SDK](https://docs.flutter.dev/get-started/install/linux) with its Linux desktop toolchain.

```bash
git clone https://github.com/francesco2727/select-to-speech.git
cd select-to-speech
./install-local.sh
```

`install-local.sh` installs the dependencies with `uv sync`, downloads the Kokoro model, builds the
Flutter GUI in release mode, links it as `~/.local/bin/select-to-speech-gui`, adds the desktop and
autostart entries and starts it. The GUI runs the backend from the repository's `.venv`, so Python
changes only need an app restart (quit from the tray, then relaunch); Dart changes need
`./install-local.sh` again. `./uninstall.sh` removes the development install.

On Windows the equivalent is `install-local.ps1` (`uninstall.ps1` removes it), from a clone on a
Windows disk, with uv, the [Flutter SDK](https://docs.flutter.dev/get-started/install/windows/desktop)
and the Visual Studio C++ build tools installed:

```powershell
powershell -ExecutionPolicy Bypass -File install-local.ps1
```

Useful commands:

```bash
uv run pytest                         # tests
uv run select-to-speech               # backend daemon only, in the foreground (Ctrl+C to exit)
uv run select-to-speech --check       # CLI subcommands, as above
(cd src/ui && flutter run -d linux)   # GUI in debug mode, with hot reload
```

### Building the packages

The release workflow (`.github/workflows/release.yml`) runs on Ubuntu 22.04 so the binaries also
work on the oldest supported distributions. The same scripts can be run locally:

```bash
PYTHON=.venv/bin/python packaging/build-lingua.sh   # slim lingua: only the languages the app can speak and detect
PYTHON=.venv/bin/python packaging/build-backend.sh  # Nuitka standalone -> dist/backend/
packaging/build-gui.sh                              # Flutter bundle -> dist/gui/
packaging/build-packages.sh                         # nfpm -> dist/packages/*.{deb,rpm,pkg.tar.zst}
packaging/test-packages.sh                          # install + smoke test in distro containers (docker)
```

### Building the Windows installer

The `build-windows` job of the same workflow runs on `windows-2022`. Locally it needs the Rust
toolchain (for the slim lingua), the Visual Studio C++ build tools, Flutter and
[Inno Setup 6](https://jrsoftware.org/isinfo.php) (6.3 or newer):

```powershell
uv sync --frozen --no-dev --no-editable
packaging\windows\build-lingua.ps1      # slim lingua, same languages as packaging/build-lingua.sh
packaging\windows\build-backend.ps1     # Nuitka standalone -> dist\backend\
packaging\windows\build-gui.ps1         # Flutter bundle -> dist\gui\
packaging\windows\build-installer.ps1   # Inno Setup -> dist\installer\select-to-speech-<version>-setup.exe
packaging\windows\test-installer.ps1    # silent install, smoke test, uninstall
```

`test-installer.ps1` installs for the current user and removes the app again, so it refuses to
run when Select to Speech is already installed or running. The installer is not code-signed.

---

## Default keyboard shortcuts

| Action | Shortcut |
|---|---|
| Read selected text | `Alt + Esc` (`Alt + Q` on GNOME) |
| Screen OCR & Read | `Alt + R` |
| Read under the pointer | `Alt + E` |
| Pause / Resume | `Alt + W` |
| Stop playback | `Alt + S` |

All shortcuts are configurable in the Keyboard tab of the settings, or in
`~/.config/select-to-speech/config.yaml`. Each one can have its own modifiers: in the settings,
press the whole combination (for example `Ctrl + Alt + R` for screen reading); a key pressed
alone keeps the modifier the shortcut had. In `config.yaml` they are `trigger_modifier`,
`pause_modifier`, `stop_modifier`, `ocr_modifier` and `pointer_modifier` (such as `ctrl+alt`);
an action without one uses `modifier_key`. On GNOME and KDE under Wayland the shortcuts are
changed in the desktop's settings instead (see above).

---

## Configuration

The configuration file is loaded from:

```
~/.config/select-to-speech/config.yaml
```

If the file does not exist, defaults are used. You can edit it manually or use the settings GUI.

### Configuration sections

| Section | Description |
|---|---|
| `voice` | TTS engine (`kokoro`, `piper` or `supertonic`), default language (on Linux, the language of the session when the voices speak it, else English), per-language voice mapping (`language_models` for Kokoro, `piper_language_models` for Piper, `supertonic_language_models` for Supertonic), Piper model precision (`piper_precision`) and Supertonic quality (`supertonic_steps`) |
| `audio` | Output device, speed (0.5–3×, the same pace with every engine), pitch, volume, even volume of the voices, pause between sentences, bass and treble |
| `keyboard` | Modifier and keys of the shortcuts (`modifier_key`, and per action `trigger_modifier`, `ocr_modifier`, …) |
| `debug` | Set to `true` to enable verbose logging |
| `gui_language` | Language for the settings GUI (`auto` follows the system locale) |

### Voice models

Choose the engine in **Settings → Voice**. The voice list only shows the languages the selected engine can speak. Models are stored in `~/.local/share/select-to-speech/voices/`, and the **Downloaded Voices** card lists them with their disk usage and lets you delete them.

**Kokoro**: one model (~130 MB INT8 or ~350 MB FP32) with 54 voices for English, Spanish, French, Hindi, Italian, Japanese, Portuguese and Chinese. It is downloaded on first use, from Settings, or with `select-to-speech --download`. Voice names follow the pattern `{lang_prefix}_{name}` (e.g. `if_sara` for Italian female, `af_heart` for American English female).

**Piper**: 184 voices in 42 languages ([sherpa-onnx `tts-models`](https://github.com/k2-fsa/sherpa-onnx/releases/tag/tts-models)). Every voice is a separate model of 13–115 MB, downloaded from Settings or the first time a language uses it. The **Model Precision** setting (`piper_precision`: `int8`, the default, `fp16` or `fp32`) applies to all Piper voices; voices published only in FP32 use that. Multi-speaker voices (e.g. `en_US-libritts_r-medium`, 904 speakers) let you pick the speaker; the config stores it as `voice_key#speaker_id`. Speed, pitch and volume work with both engines, but Piper voices respond less to the speed slider than Kokoro: 0.5×–2.0× gives roughly 0.6×–1.6× with Piper, because its models cannot shorten or stretch each sound indefinitely.

**Supertonic**: one model (~129 MB, [Supertonic 3](https://github.com/supertone-inc/supertonic)) that reads 31 languages with the same ten voices, five female (`F1`–`F5`) and five male (`M1`–`M5`): Arabic, Bulgarian, Croatian, Czech, Danish, Dutch, English, Estonian, Finnish, French, German, Greek, Hindi, Hungarian, Indonesian, Italian, Japanese, Korean, Latvian, Lithuanian, Polish, Portuguese, Romanian, Russian, Slovak, Slovenian, Spanish, Swedish, Turkish, Ukrainian and Vietnamese. It is about twice as fast as Kokoro on a CPU and its audio is 44.1 kHz. It is downloaded from Settings or at the first reading. A language is read, and detected, once it has a voice in `supertonic_language_models` (English and Italian by default). The **Quality** setting (`supertonic_steps`, 2–16, default 5) trades speed for a cleaner voice.

Kurdish, Luxembourgish, Malayalam and Nepali Piper voices work as the default language but are not detected automatically, because the language detector does not support them.

The Piper voice list ships with the app (`src/select_to_speech/data/piper_voices.json`). To pick up voices published later, regenerate it with `uv run python scripts/update_piper_catalog.py`.

---

## Logs

Application logs are written to:

```
~/.local/state/select-to-speech/app.log
```

---

## License

Select-to-Speech is free software, released under the [GNU General Public License v3.0 or later](LICENSE) (`GPL-3.0-or-later`).

The voice models are not part of this repository and keep their own licenses: the Kokoro models are released under Apache-2.0, each Piper voice has the license stated in its model card (see the [Piper voices](https://huggingface.co/rhasspy/piper-voices) catalog), and the Supertonic 3 model is released under the [OpenRAIL-M license](https://huggingface.co/Supertone/supertonic-3), which sets conditions on how the voices may be used.

Text is turned into phonemes for Kokoro and Piper by [espeak-ng](https://github.com/espeak-ng/espeak-ng) (GPL-3.0-or-later), shipped with the app. Numbers are written out in words for Supertonic by [num2words](https://github.com/savoirfairelinux/num2words) (LGPL-2.1).
