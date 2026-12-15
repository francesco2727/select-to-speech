"""System dependencies checker"""

import logging
import os
import shutil
import sys
from pathlib import Path

try:
    import pyaudio
except (ImportError, OSError):
    pyaudio = None

# Configure basic console logging for the system check
logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)


_CHECK_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "title": "SELECT-TO-SPEECH - SYSTEM DEPENDENCIES CHECK",
        "req_header": "--- System Dependencies (Required for core functionality) ---",
        "req_audio_header": "\n--- Audio System & TTS Models (Required for speech playback) ---",
        "opt_audio_header": "\n--- Audio Server & Volume Management (Optional) ---",
        "opt_ocr_header": "\n--- Optional Dependencies: Screen Text Recognition (OCR - Alt+R) ---",
        "install_header": "INSTALLATION INSTRUCTIONS ({distro})",
        "purpose_label": "Why needed:",
        "missing_req_tag": "[MISSING - REQUIRED]",
        "missing_opt_tag": "[MISSING - OPTIONAL]",
        "package_label": "package:",
        "packages_label": "packages:",
        "library_label": "system library",
        "model_label": "voice model:",
        "langs_detected_label": "detected languages:",
        "missing_req_summary": "[✗] Missing REQUIRED dependencies:",
        "missing_opt_summary": "[⚠] Missing OPTIONAL dependencies (reduced OCR or ducking functionality):",
        "req_cmd_hint": "👉 Installation command for required dependencies:",
        "opt_cmd_hint": "👉 Command to enable all optional features (OCR + ducking):",
        "model_cmd_hint": "👉 Download Kokoro TTS voice model files with:",
        "all_ok_msg": "\n✓ All required system dependencies and voice models are correctly installed!\n",
        "desc_wl": "Allows intercepting and reading selected or copied text in native Wayland environments.",
        "desc_portaudio": "C audio library required by PyAudio to output synthesized speech to your speakers/headphones.",
        "desc_kokoro_model": "Neural voice model files required by Sherpa-ONNX to generate speech audio offline.",
        "desc_pulse": "PulseAudio/PipeWire system library enabling automatic background audio ducking during speech.",
        "desc_tess": "Core OCR engine required to extract and read text directly from a screen area or screenshot.",
        "desc_langs": "Language packs and models (e.g. Italian and English) required by Tesseract OCR to recognize words and characters.",
        "desc_spectacle": "Primary screen capture tool on KDE Wayland environments to select the screen rectangle for OCR reading.",
        "desc_slurp_grim": "Fallback screen capture and selection tools on wlroots-based Wayland environments (e.g. Sway, Hyprland).",
        "desc_ocr_missing": "Required to draw and capture the rectangular screen region during OCR reading (Alt+R).",
        "desc_ocr_missing_summary": "Screen capture tools (KDE or wlroots).",
        "legacy_found": "[⚠] Leftovers of an old per-user installation were found:",
        "legacy_hint": "They can shadow the installed package and waste disk space. Remove them with:",
        "install_header_win": "INSTALLATION INSTRUCTIONS (WINDOWS)",
        "desc_win_clipboard": "Windows clipboard, used to read the text selected in the active application.",
        "desc_win_ducking": "Windows audio session control (pycaw), enabling automatic background audio ducking during speech.",
        "desc_win_capture": "The app's own selection overlay, used to select the screen rectangle for OCR reading.",
        "desc_pointer": "Reads the paragraph under the mouse pointer (Alt+E): text from accessibility on Windows, OCR of the screen around the pointer on KDE.",
        "pointer_needs_kde": "not available on this desktop: it needs KDE Plasma on Wayland",
        "builtin_label": "built into Windows",
        "builtin_app_label": "built into the app",
        "win_langs_hint": "Run the Tesseract installer again and select the additional language data (e.g. Italian).",
        "desc_win_voices": "Voices installed in Windows, used by the default speech engine; no download needed.",
        "win_voices_hint": "Add a voice in Settings > Time & language > Speech.",
    },
    "it": {
        "title": "SELECT-TO-SPEECH - CONTROLLO DIPENDENZE DI SISTEMA",
        "req_header": "--- Dipendenze di Sistema (Richieste per il funzionamento core) ---",
        "req_audio_header": "\n--- Sistema Audio & Modelli TTS (Richiesti per la riproduzione vocale) ---",
        "opt_audio_header": "\n--- Server Audio & Gestione Volume (Opzionale) ---",
        "opt_ocr_header": "\n--- Dipendenze Opzionali: Riconoscimento Testo da Schermo (OCR - Alt+R) ---",
        "install_header": "ISTRUZIONI PER L'INSTALLAZIONE ({distro})",
        "purpose_label": "A cosa serve:",
        "missing_req_tag": "[MANCANTE - RICHIESTO]",
        "missing_opt_tag": "[MANCANTE - OPZIONALE]",
        "package_label": "pacchetto:",
        "packages_label": "pacchetti:",
        "library_label": "libreria di sistema",
        "model_label": "modello vocale:",
        "langs_detected_label": "lingue rilevate:",
        "missing_req_summary": "[✗] Dipendenze RICHIESTE mancanti:",
        "missing_opt_summary": "[⚠] Dipendenze OPZIONALI mancanti (funzionalità OCR o ducking ridotte):",
        "req_cmd_hint": "👉 Comando di installazione per le dipendenze richieste:",
        "opt_cmd_hint": "👉 Comando per abilitare tutte le funzionalità opzionali (OCR + ducking):",
        "model_cmd_hint": "👉 Scarica i file del modello vocale Kokoro TTS con:",
        "all_ok_msg": "\n✓ Tutte le dipendenze di sistema richieste e i modelli vocali sono correttamente installati!\n",
        "desc_wl": "Permette l'intercettazione e la lettura del testo selezionato o copiato negli ambienti nativi Wayland.",
        "desc_portaudio": "Libreria audio C richiesta da PyAudio per riprodurre la voce sintetizzata attraverso gli altoparlanti/cuffie.",
        "desc_kokoro_model": "File del modello vocale neurale necessari a Sherpa-ONNX per generare la voce offline.",
        "desc_pulse": "Libreria di sistema PulseAudio/PipeWire che abilita l'abbassamento automatico del volume (audio ducking) durante la lettura.",
        "desc_tess": "Motore OCR di base necessario per estrarre e leggere il testo direttamente da un'area o screenshot dello schermo.",
        "desc_langs": "Pacchetti e modelli linguistici (es. italiano e inglese) necessari al motore OCR Tesseract per riconoscere le parole e i caratteri.",
        "desc_spectacle": "Strumento principale di cattura schermo su ambienti KDE Wayland per selezionare il rettangolo di schermo da leggere con l'OCR.",
        "desc_slurp_grim": "Strumenti di cattura schermo e selezione area di fallback su ambienti Wayland basati su wlroots (es. Sway, Hyprland).",
        "desc_ocr_missing": "Necessario per disegnare e catturare l'area rettangolare dello schermo durante la lettura OCR (Alt+R).",
        "desc_ocr_missing_summary": "Strumenti per la cattura dell'area di schermo (KDE o wlroots).",
        "legacy_found": "[⚠] Trovati residui di una vecchia installazione per utente:",
        "legacy_hint": "Possono prevalere sul pacchetto installato e occupano spazio. Rimuovili con:",
        "install_header_win": "ISTRUZIONI PER L'INSTALLAZIONE (WINDOWS)",
        "desc_win_clipboard": "Appunti di Windows, usati per leggere il testo selezionato nell'applicazione attiva.",
        "desc_win_ducking": "Controllo delle sessioni audio di Windows (pycaw), che abilita l'abbassamento automatico del volume (audio ducking) durante la lettura.",
        "desc_win_capture": "Selezione a schermo dell'app, usata per scegliere il rettangolo di schermo da leggere con l'OCR.",
        "desc_pointer": "Legge il paragrafo sotto il puntatore del mouse (Alt+E): testo dall'accessibilità su Windows, OCR dello schermo attorno al puntatore su KDE.",
        "pointer_needs_kde": "non disponibile su questo desktop: richiede KDE Plasma su Wayland",
        "builtin_label": "integrato in Windows",
        "builtin_app_label": "integrato nell'app",
        "win_langs_hint": "Esegui di nuovo l'installer di Tesseract e seleziona i dati linguistici aggiuntivi (es. italiano).",
        "desc_win_voices": "Voci installate in Windows, usate dal motore vocale predefinito; nessun download necessario.",
        "win_voices_hint": "Aggiungi una voce in Impostazioni > Data/ora e lingua > Riconoscimento vocale.",
    },
    "fr": {
        "title": "SELECT-TO-SPEECH - VÉRIFICATION DES DÉPENDANCES SYSTÈME",
        "req_header": "--- Dépendances Système (Requises pour le fonctionnement de base) ---",
        "req_audio_header": "\n--- Système Audio & Modèles TTS (Requis pour la synthèse vocale) ---",
        "opt_audio_header": "\n--- Serveur Audio & Gestion du Volume (Optionnel) ---",
        "opt_ocr_header": "\n--- Dépendances Optionnelles : Reconnaissance de texte à l'écran (OCR - Alt+R) ---",
        "install_header": "INSTRUCTIONS D'INSTALLATION ({distro})",
        "purpose_label": "À quoi ça sert :",
        "missing_req_tag": "[MANQUANT - REQUIS]",
        "missing_opt_tag": "[MANQUANT - OPTIONNEL]",
        "package_label": "paquet :",
        "packages_label": "paquets :",
        "library_label": "bibliothèque système",
        "model_label": "modèle vocal :",
        "langs_detected_label": "langues détectées :",
        "missing_req_summary": "[✗] Dépendances REQUISES manquantes :",
        "missing_opt_summary": "[⚠] Dépendances OPTIONNELLES manquantes (fonctionnalités OCR ou ducking réduites) :",
        "req_cmd_hint": "👉 Commande d'installation pour les dépendances requises :",
        "opt_cmd_hint": "👉 Commande pour activer toutes les fonctionnalités optionnelles (OCR + ducking) :",
        "model_cmd_hint": "👉 Téléchargez les fichiers de modèles vocaux Kokoro TTS avec :",
        "all_ok_msg": "\n✓ Toutes les dépendances système requises et les modèles vocaux sont correctement installés !\n",
        "desc_wl": "Permet d'intercepter et de lire le texte sélectionné ou copié dans les environnements Wayland natifs.",
        "desc_portaudio": "Bibliothèque audio C requise par PyAudio pour restituer la voix synthétisée sur vos haut-parleurs/écouteurs.",
        "desc_kokoro_model": "Fichiers de modèle vocal neuronal requis par Sherpa-ONNX pour générer la parole hors ligne.",
        "desc_pulse": "Bibliothèque système PulseAudio/PipeWire permettant l'atténuation automatique du son en arrière-plan pendant la lecture.",
        "desc_tess": "Moteur OCR de base requis pour extraire et lire le texte directement depuis une zone d'écran ou une capture.",
        "desc_langs": "Paquets et modèles linguistiques (ex. italien et anglais) requis par Tesseract OCR pour reconnaître les mots et caractères.",
        "desc_spectacle": "Outil de capture d'écran principal sur KDE Wayland pour sélectionner le rectangle d'écran à lire par OCR.",
        "desc_slurp_grim": "Outils de capture d'écran et de sélection de secours sur les environnements Wayland basés sur wlroots (ex. Sway, Hyprland).",
        "desc_ocr_missing": "Requis pour dessiner et capturer la zone rectangulaire de l'écran lors de la lecture OCR (Alt+R).",
        "desc_ocr_missing_summary": "Outils de capture d'écran (KDE ou wlroots).",
        "legacy_found": "[⚠] Des restes d'une ancienne installation par utilisateur ont été trouvés :",
        "legacy_hint": "Ils peuvent masquer le paquet installé et occupent de l'espace disque. Supprimez-les avec :",
        "install_header_win": "INSTRUCTIONS D'INSTALLATION (WINDOWS)",
        "desc_win_clipboard": "Presse-papiers de Windows, utilisé pour lire le texte sélectionné dans l'application active.",
        "desc_win_ducking": "Contrôle des sessions audio de Windows (pycaw), permettant l'atténuation automatique du son en arrière-plan pendant la lecture.",
        "desc_win_capture": "Sélection à l'écran de l'application, utilisée pour choisir le rectangle d'écran à lire par OCR.",
        "desc_pointer": "Lit le paragraphe sous le pointeur de la souris (Alt+E) : texte de l'accessibilité sous Windows, OCR de l'écran autour du pointeur sous KDE.",
        "pointer_needs_kde": "non disponible sur ce bureau : nécessite KDE Plasma sous Wayland",
        "builtin_label": "intégré à Windows",
        "builtin_app_label": "intégré à l'application",
        "win_langs_hint": "Relancez l'installateur de Tesseract et sélectionnez les données linguistiques supplémentaires (ex. italien).",
        "desc_win_voices": "Voix installées dans Windows, utilisées par le moteur vocal par défaut ; aucun téléchargement nécessaire.",
        "win_voices_hint": "Ajoutez une voix dans Paramètres > Heure et langue > Voix.",
    },
    "es": {
        "title": "SELECT-TO-SPEECH - VERIFICACIÓN DE DEPENDENCIAS DEL SISTEMA",
        "req_header": "--- Dependencias del Sistema (Requeridas para el funcionamiento principal) ---",
        "req_audio_header": "\n--- Sistema de Audio y Modelos TTS (Requeridos para la reproducción de voz) ---",
        "opt_audio_header": "\n--- Servidor de Audio y Gestión de Volumen (Opcional) ---",
        "opt_ocr_header": "\n--- Dependencias Opcionales: Reconocimiento de texto en pantalla (OCR - Alt+R) ---",
        "install_header": "INSTRUCCIONES DE INSTALACIÓN ({distro})",
        "purpose_label": "Para qué sirve:",
        "missing_req_tag": "[FALTANTE - REQUERIDO]",
        "missing_opt_tag": "[FALTANTE - OPCIONAL]",
        "package_label": "paquete:",
        "packages_label": "paquetes:",
        "library_label": "librería del sistema",
        "model_label": "modelo de voz:",
        "langs_detected_label": "idiomas detectados:",
        "missing_req_summary": "[✗] Dependencias REQUERIDAS faltantes:",
        "missing_opt_summary": "[⚠] Dependencias OPCIONALES faltantes (funcionalidades OCR o ducking reducidas):",
        "req_cmd_hint": "👉 Comando de instalación para las dependencias requeridas:",
        "opt_cmd_hint": "👉 Comando para habilitar todas las funcionalidades opcionales (OCR + ducking):",
        "model_cmd_hint": "👉 Descarga los archivos del modelo de voz Kokoro TTS con:",
        "all_ok_msg": "\n✓ ¡Todas las dependencias del sistema requeridas y modelos de voz están correctamente instalados!\n",
        "desc_wl": "Permite interceptar y leer el texto seleccionado o copiado en entornos nativos de Wayland.",
        "desc_portaudio": "Librería de audio en C requerida por PyAudio para reproducir la voz sintetizada en sus altavoces/auriculares.",
        "desc_kokoro_model": "Archivos del modelo de voz neuronal requeridos por Sherpa-ONNX para generar voz sin conexión.",
        "desc_pulse": "Librería de sistema PulseAudio/PipeWire que permite la atenuación automática de volumen durante la lectura.",
        "desc_tess": "Motor OCR básico requerido para extraer y leer texto directamente desde un área de pantalla o captura.",
        "desc_langs": "Paquetes y modelos lingüísticos (ej. italiano e inglés) requeridos por el motor OCR Tesseract para reconocer palabras y caracteres.",
        "desc_spectacle": "Herramienta principal de captura de pantalla en entornos KDE Wayland para seleccionar el rectángulo de pantalla para lectura OCR.",
        "desc_slurp_grim": "Herramientas de captura y selección de pantalla de respaldo en entornos Wayland basados en wlroots (ej. Sway, Hyprland).",
        "desc_ocr_missing": "Requerido para dibujar y capturar el área rectangular de la pantalla durante la lectura OCR (Alt+R).",
        "desc_ocr_missing_summary": "Herramientas para la captura del área de pantalla (KDE o wlroots).",
        "legacy_found": "[⚠] Se encontraron restos de una antigua instalación por usuario:",
        "legacy_hint": "Pueden ocultar el paquete instalado y ocupan espacio en disco. Elimínelos con:",
        "install_header_win": "INSTRUCCIONES DE INSTALACIÓN (WINDOWS)",
        "desc_win_clipboard": "Portapapeles de Windows, usado para leer el texto seleccionado en la aplicación activa.",
        "desc_win_ducking": "Control de sesiones de audio de Windows (pycaw), que permite la atenuación automática de volumen durante la lectura.",
        "desc_win_capture": "Selección en pantalla de la aplicación, usada para elegir el rectángulo de pantalla para lectura OCR.",
        "desc_pointer": "Lee el párrafo bajo el puntero del ratón (Alt+E): texto de la accesibilidad en Windows, OCR de la pantalla alrededor del puntero en KDE.",
        "pointer_needs_kde": "no disponible en este escritorio: necesita KDE Plasma en Wayland",
        "builtin_label": "integrado en Windows",
        "builtin_app_label": "integrado en la aplicación",
        "win_langs_hint": "Ejecute de nuevo el instalador de Tesseract y seleccione los datos de idioma adicionales (ej. italiano).",
        "desc_win_voices": "Voces instaladas en Windows, usadas por el motor de voz predeterminado; no requiere descarga.",
        "win_voices_hint": "Añada una voz en Configuración > Hora e idioma > Voz.",
    },
}


def _detect_language(lang_override: str | None = None) -> str:
    """Detect system language or return requested override, falling back to English."""
    if lang_override is not None:
        code = lang_override.split("_")[0].split(".")[0].lower()
        return code if code in _CHECK_MESSAGES else "en"
    for env_var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(env_var, "").strip()
        if val:
            prefix = val.split("_")[0].split(".")[0].lower()
            if prefix in _CHECK_MESSAGES:
                return prefix
    if sys.platform == "win32":
        # Windows sets none of those variables and names locales "Italian_Italy"
        try:
            import ctypes
            import locale

            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            prefix = locale.windows_locale.get(lcid, "").split("_")[0].lower()
            if prefix in _CHECK_MESSAGES:
                return prefix
        except Exception:
            pass
    try:
        import locale

        loc = locale.getlocale(locale.LC_MESSAGES)[0] or locale.getlocale()[0]
        if loc:
            prefix = loc.split("_")[0].split(".")[0].lower()
            if prefix in _CHECK_MESSAGES:
                return prefix
    except Exception:
        pass
    return "en"


def _check_portaudio() -> bool:
    """Check if PortAudio library is available in the system or PyAudio can be imported."""
    if pyaudio is not None:
        return True
    import ctypes.util

    if ctypes.util.find_library("portaudio"):
        return True
    for path in [
        "/usr/lib/libportaudio.so",
        "/usr/lib/libportaudio.so.2",
        "/lib/x86_64-linux-gnu/libportaudio.so.2",
    ]:
        if Path(path).exists():
            return True
    return False


def _check_windows_ducking() -> bool:
    """Check if the Windows audio session API bindings (pycaw) can be imported."""
    try:
        import pycaw  # noqa: F401
    except (ImportError, OSError):
        return False
    return True


def _windows_voice_names() -> list[str]:
    """Names of the voices installed in Windows (empty if SAPI cannot be reached)."""
    try:
        from .windows.sapi_engine import installed_voices

        return [voice.name for voice in installed_voices()]
    except Exception:
        return []


def _check_pulseaudio() -> bool:
    """Check if libpulse or a running PulseAudio/PipeWire pulse socket is available."""
    import ctypes.util

    if ctypes.util.find_library("pulse"):
        return True
    for path in [
        "/usr/lib/libpulse.so",
        "/usr/lib/libpulse.so.0",
        "/lib/x86_64-linux-gnu/libpulse.so.0",
    ]:
        if Path(path).exists():
            return True
    return False


_WINGET_TESSERACT = "UB-Mannheim.TesseractOCR"


def _pkgs_note(msg: dict[str, str], packages: str) -> str:
    """``(packages: a b) `` for a missing dependency, or nothing without package names."""
    return f"({msg['packages_label']} {packages}) " if packages else ""


# The check names packages as Arch does; these are the names that differ elsewhere
# (the same ones as in packaging/nfpm.yaml and in the README).
_PACKAGE_NAMES = {
    "apt": {
        "portaudio": "libportaudio2",
        "libpulse": "libpulse0",
        "tesseract": "tesseract-ocr",
        "tesseract-data-ita": "tesseract-ocr-ita",
        "tesseract-data-eng": "tesseract-ocr-eng",
        "spectacle": "kde-spectacle",
    },
    "dnf": {
        "libpulse": "pulseaudio-libs",
        "tesseract-data-ita": "tesseract-langpack-ita",
        "tesseract-data-eng": "tesseract-langpack-eng",
    },
}
_DISTRO_LABELS = {
    "pacman": "ARCH LINUX",
    "apt": "DEBIAN / UBUNTU",
    "dnf": "FEDORA",
}
_INSTALL_PREFIX = {
    "pacman": "sudo pacman -S",
    "apt": "sudo apt install",
    "dnf": "sudo dnf install",
}


def _package_manager() -> str:
    """The package manager the hints are written for: ``winget``, ``pacman``, ``apt`` or ``dnf``.

    On Linux it is found as install.sh does, by the command that is installed;
    with none of the three the Arch names are shown.
    """
    if sys.platform == "win32":
        return "winget"
    for manager, command in (("pacman", "pacman"), ("apt", "apt-get"), ("dnf", "dnf")):
        if shutil.which(command):
            return manager
    return "pacman"


def _distro_packages(packages: str, manager: str) -> str:
    """Translate space-separated Arch package names to those of ``manager``."""
    names = _PACKAGE_NAMES.get(manager, {})
    return " ".join(names.get(name, name) for name in packages.split())


def _install_commands(packages: list[str], manager: str) -> list[str]:
    """Shell commands that install ``packages`` with ``manager``."""
    if manager == "winget":
        return [f"winget install -e --id {pkg}" for pkg in packages]
    return [f"{_INSTALL_PREFIX[manager]} {' '.join(packages)}"]


LEGACY_UNINSTALL_URL = (
    "https://raw.githubusercontent.com/francesco2727/select-to-speech/main/uninstall.sh"
)


def find_legacy_install(home: Path | None = None) -> list[Path]:
    """Return leftovers of the pre-package per-user install (<= v0.5).

    The old install.sh put a onefile binary in ~/.local/share/select-to-speech/bin and a
    systemd user service in ~/.config, which take precedence over the native package, and
    every onefile version left a ~520 MB extraction cache in ~/.cache/select-to-speech/.
    """
    home = home or Path.home()
    candidates = [
        home / ".local/share/select-to-speech/bin",
        home / ".config/systemd/user/select-to-speech.service",
    ]
    found = [p for p in candidates if p.exists()]
    cache = home / ".cache/select-to-speech"
    if cache.is_dir():
        found.extend(sorted(cache.glob("v*")))
    return found


def check_system_dependencies(lang: str | None = None) -> bool:
    """
    Check for required and optional system dependencies with clear explanations of their purpose.

    Args:
        lang: Optional language code ('en', 'it', 'fr', 'es'). If None, detected from system environment.

    Returns:
        True if all *required* dependencies are found, False otherwise
    """
    lang_code = _detect_language(lang)
    msg = _CHECK_MESSAGES[lang_code]
    is_windows = sys.platform == "win32"
    manager = _package_manager()

    def pkg(names: str) -> str:
        return _distro_packages(names, manager)

    logger.info("\n==================================================================")
    logger.info(f"           {msg['title']}")
    logger.info("==================================================================\n")

    missing_required = []
    missing_optional = []
    missing_models = []

    # 1. Required Core Dependencies
    logger.info(msg["req_header"])

    if is_windows:
        logger.info(f"  ✓ clipboard ({msg['builtin_label']})")
        logger.info(f"    └─ {msg['purpose_label']} {msg['desc_win_clipboard']}")
    else:
        # wl-clipboard
        desc_wl = msg["desc_wl"]
        if shutil.which("wl-paste"):
            logger.info(f"  ✓ wl-paste ({msg['package_label']} wl-clipboard)")
            logger.info(f"    └─ {msg['purpose_label']} {desc_wl}")
        else:
            logger.error(
                f"  ✗ wl-paste ({msg['package_label']} wl-clipboard) {msg['missing_req_tag']}"
            )
            logger.error(f"    └─ {msg['purpose_label']} {desc_wl}")
            missing_required.append(("wl-paste", "wl-clipboard", desc_wl))

    # 2. Audio System & TTS Models (Required)
    logger.info(msg["req_audio_header"])

    # portaudio
    desc_portaudio = msg["desc_portaudio"]
    if _check_portaudio():
        portaudio_lib = "PyAudio" if is_windows else "libportaudio.so"
        logger.info(f"  ✓ portaudio ({msg['library_label']} {portaudio_lib})")
        logger.info(f"    └─ {msg['purpose_label']} {desc_portaudio}")
    else:
        logger.error(
            f"  ✗ portaudio ({msg['package_label']} {pkg('portaudio')}) {msg['missing_req_tag']}"
        )
        logger.error(f"    └─ {msg['purpose_label']} {desc_portaudio}")
        missing_required.append(("portaudio", pkg("portaudio"), desc_portaudio))

    # voices installed in Windows (the default engine there)
    if is_windows:
        voice_names = _windows_voice_names()
        if voice_names:
            logger.info(f"  ✓ Windows voices ({', '.join(voice_names)})")
            logger.info(f"    └─ {msg['purpose_label']} {msg['desc_win_voices']}")
        else:
            logger.warning(f"  ⚠ Windows voices {msg['missing_opt_tag']}")
            logger.warning(f"    └─ {msg['purpose_label']} {msg['desc_win_voices']}")
            logger.warning(f"    👉 {msg['win_voices_hint']}")

    # kokoro model check
    desc_kokoro_model = msg["desc_kokoro_model"]
    has_kokoro_model = False
    try:
        from .voice_manager import is_kokoro_installed

        has_kokoro_model = is_kokoro_installed("kokoro-multi-lang-v1_0")
    except Exception:
        has_kokoro_model = False

    if has_kokoro_model:
        logger.info(f"  ✓ Kokoro TTS ({msg['model_label']} kokoro-multi-lang-v1_0)")
        logger.info(f"    └─ {msg['purpose_label']} {desc_kokoro_model}")
    else:
        logger.warning(
            f"  ⚠ Kokoro TTS ({msg['model_label']} kokoro-multi-lang-v1_0) {msg['missing_opt_tag']}"
        )
        logger.warning(f"    └─ {msg['purpose_label']} {desc_kokoro_model}")
        missing_models.append(("kokoro-multi-lang-v1_0", desc_kokoro_model))

    # 3. Audio Server & Volume Management (Optional)
    logger.info(msg["opt_audio_header"])
    if is_windows:
        desc_ducking = msg["desc_win_ducking"]
        if _check_windows_ducking():
            logger.info(f"  ✓ pycaw ({msg['package_label']} pycaw)")
            logger.info(f"    └─ {msg['purpose_label']} {desc_ducking}")
        else:
            logger.warning(
                f"  ⚠ pycaw ({msg['package_label']} pycaw) {msg['missing_opt_tag']}"
            )
            logger.warning(f"    └─ {msg['purpose_label']} {desc_ducking}")
    else:
        desc_pulse = msg["desc_pulse"]
        if _check_pulseaudio():
            logger.info(f"  ✓ libpulse / PulseAudio ({msg['library_label']})")
            logger.info(f"    └─ {msg['purpose_label']} {desc_pulse}")
        else:
            logger.warning(
                f"  ⚠ libpulse ({msg['package_label']} {pkg('libpulse')}) {msg['missing_opt_tag']}"
            )
            logger.warning(f"    └─ {msg['purpose_label']} {desc_pulse}")
            missing_optional.append(("libpulse", pkg("libpulse"), desc_pulse))

    # 4. Optional OCR & Screen Capture Dependencies
    logger.info(msg["opt_ocr_header"])

    # tesseract binary
    desc_tess = msg["desc_tess"]
    tess_pkg = _WINGET_TESSERACT if is_windows else pkg("tesseract")
    # On Windows the language data comes with the Tesseract installer itself
    tess_lang_pkgs = "" if is_windows else pkg("tesseract-data-ita tesseract-data-eng")
    from .ocr_engine import find_tesseract, run_tesseract

    has_tess = find_tesseract() is not None
    if has_tess:
        logger.info(f"  ✓ tesseract ({msg['package_label']} {tess_pkg})")
        logger.info(f"    └─ {msg['purpose_label']} {desc_tess}")
    else:
        logger.warning(
            f"  ⚠ tesseract ({msg['package_label']} {tess_pkg}) {msg['missing_opt_tag']}"
        )
        logger.warning(f"    └─ {msg['purpose_label']} {desc_tess}")
        missing_optional.append(("tesseract", tess_pkg, desc_tess))

    # tesseract language packs
    desc_langs = msg["desc_langs"]
    if has_tess:
        try:
            res = run_tesseract(["--list-langs"], timeout=3)
            if res.returncode == 0:
                lines = [
                    line.strip() for line in res.stdout.splitlines() if line.strip()
                ]
                langs = {
                    line
                    for line in lines
                    if not line.lower().startswith("list of") and line.lower() != "osd"
                }
                if "ita" in langs or "eng" in langs:
                    logger.info(
                        f"  ✓ tesseract language packs ({msg['langs_detected_label']} {', '.join(sorted(langs))})"
                    )
                    logger.info(f"    └─ {msg['purpose_label']} {desc_langs}")
                else:
                    logger.warning(
                        f"  ⚠ tesseract language packs {_pkgs_note(msg, tess_lang_pkgs)}{msg['missing_opt_tag']}"
                    )
                    logger.warning(f"    └─ {msg['purpose_label']} {desc_langs}")
                    missing_optional.append(
                        (
                            "tesseract language packs",
                            tess_lang_pkgs,
                            desc_langs,
                        )
                    )
        except Exception:
            pass
    else:
        logger.warning(
            f"  ⚠ tesseract language packs {_pkgs_note(msg, tess_lang_pkgs)}{msg['missing_opt_tag']}"
        )
        logger.warning(f"    └─ {msg['purpose_label']} {desc_langs}")
        missing_optional.append(
            (
                "tesseract language packs",
                tess_lang_pkgs,
                desc_langs,
            )
        )

    # screen region capture: the app's own overlay on Windows, spectacle (or slurp+grim) on Linux
    if is_windows:
        logger.info(f"  ✓ screen region selection ({msg['builtin_app_label']})")
        logger.info(f"    └─ {msg['purpose_label']} {msg['desc_win_capture']}")
    else:
        has_spectacle = shutil.which("spectacle") is not None
        has_grim_slurp = (
            shutil.which("grim") is not None and shutil.which("slurp") is not None
        )
        desc_spectacle = msg["desc_spectacle"]
        desc_slurp_grim = msg["desc_slurp_grim"]

        if has_spectacle:
            logger.info(f"  ✓ spectacle ({msg['package_label']} {pkg('spectacle')})")
            logger.info(f"    └─ {msg['purpose_label']} {desc_spectacle}")
        elif has_grim_slurp:
            logger.info(f"  ✓ slurp & grim ({msg['packages_label']} slurp grim)")
            logger.info(f"    └─ {msg['purpose_label']} {desc_slurp_grim}")
        else:
            logger.warning(
                f"  ⚠ spectacle (slurp + grim) ({msg['packages_label']} {pkg('spectacle slurp grim')}) {msg['missing_opt_tag']}"
            )
            logger.warning(f"    └─ {msg['purpose_label']} {msg['desc_ocr_missing']}")
            missing_optional.append(
                (
                    "spectacle (slurp+grim)",
                    pkg("spectacle slurp grim"),
                    msg["desc_ocr_missing_summary"],
                )
            )

    # reading under the pointer: UI Automation on Windows, KWin + Spectacle on KDE Plasma
    if is_windows:
        logger.info(f"  ✓ read under the pointer ({msg['builtin_label']})")
        logger.info(f"    └─ {msg['purpose_label']} {msg['desc_pointer']}")
    else:
        from .kde_pointer import KWinPointerLocator

        if KWinPointerLocator().available():
            logger.info("  ✓ read under the pointer (KWin)")
        else:
            logger.info(f"  ⚠ read under the pointer: {msg['pointer_needs_kde']}")
        logger.info(f"    └─ {msg['purpose_label']} {msg['desc_pointer']}")

    # Summary & Installation instructions
    if missing_required or missing_optional or missing_models:
        logger.info(
            "\n=================================================================="
        )
        if is_windows:
            header = msg["install_header_win"]
        else:
            header = msg["install_header"].format(distro=_DISTRO_LABELS[manager])
        logger.info(f"           {header}")
        logger.info(
            "=================================================================="
        )

        if missing_required:
            req_pkgs = sorted({pkg for _, pkg, _ in missing_required})
            logger.error(f"\n{msg['missing_req_summary']}")
            for cmd, pkg, desc in missing_required:
                logger.error(f"  • {cmd} ({pkg})")
                logger.error(f"    └─ {msg['purpose_label']} {desc}")
            logger.error(f"\n  {msg['req_cmd_hint']}")
            for line in _install_commands(req_pkgs, manager):
                logger.error(f"     {line}")

        if missing_models:
            for model_id, desc in missing_models:
                logger.warning(f"\n[⚠] {msg['model_label']} {model_id}")
                logger.warning(f"    └─ {msg['purpose_label']} {desc}")
                logger.warning(f"  {msg['model_cmd_hint']}")
                logger.warning(f"     select-to-speech --download --model {model_id}")

        if missing_optional:
            all_opt = sorted(
                {name for _, pkg, _ in missing_optional for name in pkg.split()}
            )
            logger.warning(f"\n{msg['missing_opt_summary']}")
            for cmd, pkg, desc in missing_optional:
                logger.warning(f"  • {cmd} ({pkg})" if pkg else f"  • {cmd}")
                logger.warning(f"    └─ {msg['purpose_label']} {desc}")
            if all_opt:
                logger.warning(f"\n  {msg['opt_cmd_hint']}")
                for line in _install_commands(all_opt, manager):
                    logger.warning(f"     {line}")
            if is_windows and any(not pkg for _, pkg, _ in missing_optional):
                logger.warning(f"\n  👉 {msg['win_langs_hint']}")
        logger.info("")

    legacy = [] if is_windows else find_legacy_install()
    if legacy:
        logger.warning(f"\n{msg['legacy_found']}")
        for path in legacy:
            logger.warning(f"  • {path}")
        logger.warning(f"  {msg['legacy_hint']}")
        logger.warning(
            f"     curl -fsSL {LEGACY_UNINSTALL_URL} | bash -s -- --user-only"
        )

    if missing_required:
        return False

    logger.info(msg["all_ok_msg"])
    return True


def get_audio_devices() -> list[dict]:
    """Return structured list of audio output devices.

    Returns:
        List of dicts with keys: id, name, channels, sample_rate, is_default
    """
    devices: list[dict] = []
    if not pyaudio:
        return devices

    try:
        p = pyaudio.PyAudio()
    except OSError:
        return devices

    try:
        try:
            default_info = p.get_default_output_device_info()
            default_name = default_info["name"] if default_info else None
        except OSError:
            default_name = None

        for i in range(p.get_device_count()):
            try:
                info = p.get_device_info_by_index(i)
            except OSError:
                continue

            if info["maxOutputChannels"] > 0:
                devices.append(
                    {
                        "id": i,
                        "name": info["name"],
                        "channels": info["maxOutputChannels"],
                        "sample_rate": int(info["defaultSampleRate"]),
                        "is_default": info["name"] == default_name,
                    }
                )
    finally:
        p.terminate()

    return devices


def list_audio_devices() -> None:
    """List all available audio output devices"""
    devices = get_audio_devices()
    if not devices:
        logger.error("PyAudio not available or no output devices found")
        return

    logger.info("\n=== Available Audio Output Devices ===\n")

    for dev in devices:
        default_tag = " [DEFAULT]" if dev["is_default"] else ""
        logger.info(f"Device {dev['id']}: {dev['name']}{default_tag}")
        logger.info(f"  Channels: {dev['channels']}")
        logger.info(f"  Sample Rate: {dev['sample_rate']} Hz\n")

    from .config import get_config_dir

    logger.info(f"To use a specific device, edit {get_config_dir() / 'config.yaml'}:")
    logger.info("  audio:")
    logger.info("    device_id: <device_number>\n")


def get_hardware_info() -> dict:
    """Detect CPU model and calculate optimal threads for neural inference."""
    model_name = "Unknown CPU"
    try:
        if sys.platform == "win32":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                model_name = str(
                    winreg.QueryValueEx(key, "ProcessorNameString")[0]
                ).strip()
        else:
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if "model name" in line:
                        model_name = line.split(":", 1)[1].strip()
                        break
    except Exception:
        pass

    total_threads = os.cpu_count() or 1
    # Optimal calculation: up to 6-8 threads, reserving cores for desktop/UI
    optimal_threads = max(
        1, min(6, total_threads // 2 if total_threads > 4 else total_threads)
    )

    return {
        "cpu_model": model_name,
        "total_threads": total_threads,
        "optimal_threads": optimal_threads,
    }


def main_audio_devices(argv: list[str] | None = None) -> int:
    """CLI entry point for ``select-to-speech --audio-devices``."""
    import argparse

    parser = argparse.ArgumentParser(
        description="List Select-to-Speech audio output devices"
    )
    parser.parse_args(argv)
    list_audio_devices()
    return 0


def main_check(lang: str | None = None, argv: list[str] | None = None) -> int:
    """CLI entry point for ``select-to-speech --check``.

    ``argv`` defaults to ``sys.argv[1:]`` (console-script usage).
    """
    if lang is None:
        import argparse

        parser = argparse.ArgumentParser(description="Select-to-Speech system checker")
        parser.add_argument(
            "--lang",
            choices=["en", "it", "fr", "es"],
            help="Override language for system check output (default: system locale or en)",
        )
        args, _ = parser.parse_known_args(argv)
        lang = args.lang
    is_ok = check_system_dependencies(lang=lang)
    return 0 if is_ok else 1


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Select-to-Speech system checker")
    parser.add_argument(
        "--audio-devices", action="store_true", help="List audio devices"
    )
    parser.add_argument(
        "--lang",
        choices=["en", "it", "fr", "es"],
        help="Override language for system check output (default: system locale or en)",
    )

    args, _ = parser.parse_known_args()

    if args.audio_devices:
        list_audio_devices()
    else:
        sys.exit(main_check(lang=args.lang))
