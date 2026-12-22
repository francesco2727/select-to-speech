import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:dynamic_color/dynamic_color.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:http/http.dart' as http;
import 'package:http/io_client.dart';
import 'package:tray_manager/tray_manager.dart' as tray;

import 'language_names.dart';

final ValueNotifier<ThemeMode> themeModeNotifier =
    ValueNotifier(ThemeMode.system);
final ValueNotifier<Color?> systemAccentColorNotifier = ValueNotifier(null);

/// Language of the interface (the "GUI language" setting): it also picks the
/// texts that Material gives screen readers ("Tab 1 of 5", "Menu", ...).
final ValueNotifier<Locale?> localeNotifier = ValueNotifier(null);

/// The languages the interface is translated into.
const List<Locale> kSupportedLocales = [
  Locale('en'),
  Locale('it'),
  Locale('es'),
  Locale('fr'),
];

const Color kDefaultSeedColor = Color(0xFF7B61FF);

void main() async {
  WidgetsFlutterBinding.ensureInitialized();
  unawaited(_initLinuxAccentColorWatcher());
  await startPythonBackend();
  runApp(const SelectToSpeechApp());
}

/// Detects the system accent color on Linux desktops (XDG Desktop Portal / KDE Plasma kdeglobals)
/// as a complement to `DynamicColorBuilder` (which reads GTK / Windows / macOS accent colors).
Future<void> _initLinuxAccentColorWatcher() async {
  if (!Platform.isLinux) return;

  Future<void> refreshAccent() async {
    final color = await _detectLinuxSystemAccentColor();
    if (color != null && systemAccentColorNotifier.value != color) {
      systemAccentColorNotifier.value = color;
    }
  }

  await refreshAccent();

  // Watch ~/.config/kdeglobals if present so live KDE Plasma accent color changes apply immediately
  try {
    final homeDir = Platform.environment['HOME'] ?? '';
    if (homeDir.isNotEmpty) {
      final configDir = Directory('$homeDir/.config');
      if (configDir.existsSync()) {
        configDir
            .watch(
                events: FileSystemEvent.modify |
                    FileSystemEvent.move |
                    FileSystemEvent.create)
            .listen((event) {
          if (event.path.endsWith('kdeglobals') ||
              event.path.endsWith('gtk.css')) {
            refreshAccent();
          }
        });
      }
    }
  } catch (_) {}
}

Future<Color?> _detectLinuxSystemAccentColor() async {
  // 1. Try XDG Desktop Portal (supported by GNOME 42+, KDE Plasma 5.25+, Cosmic, etc.)
  try {
    final result = await Process.run(
      'gdbus',
      [
        'call',
        '--session',
        '--dest',
        'org.freedesktop.portal.Desktop',
        '--object-path',
        '/org/freedesktop/portal/desktop',
        '--method',
        'org.freedesktop.portal.Settings.Read',
        'org.freedesktop.appearance',
        'accent-color',
      ],
    ).timeout(const Duration(milliseconds: 800));

    if (result.exitCode == 0) {
      final out = result.stdout.toString();
      final match =
          RegExp(r'\(\s*([0-9.]+)\s*,\s*([0-9.]+)\s*,\s*([0-9.]+)\s*\)')
              .firstMatch(out);
      if (match != null) {
        final r = double.tryParse(match.group(1)!);
        final g = double.tryParse(match.group(2)!);
        final b = double.tryParse(match.group(3)!);
        if (r != null &&
            g != null &&
            b != null &&
            r >= 0.0 &&
            r <= 1.0 &&
            g >= 0.0 &&
            g <= 1.0 &&
            b >= 0.0 &&
            b <= 1.0) {
          return Color.fromARGB(
            255,
            (r * 255).round().clamp(0, 255),
            (g * 255).round().clamp(0, 255),
            (b * 255).round().clamp(0, 255),
          );
        }
      }
    }
  } catch (_) {}

  // 2. Fallback: read ~/.config/kdeglobals for KDE Plasma
  try {
    final homeDir = Platform.environment['HOME'] ?? '';
    if (homeDir.isNotEmpty) {
      final kdeFile = File('$homeDir/.config/kdeglobals');
      if (kdeFile.existsSync()) {
        final lines = await kdeFile.readAsLines();
        for (final key in ['AccentColor=', 'DecorationFocus=']) {
          for (final line in lines) {
            final trimmed = line.trim();
            if (trimmed.startsWith(key)) {
              final parts = trimmed.substring(key.length).split(',');
              if (parts.length >= 3) {
                final r = int.tryParse(parts[0].trim());
                final g = int.tryParse(parts[1].trim());
                final b = int.tryParse(parts[2].trim());
                if (r != null && g != null && b != null) {
                  return Color.fromARGB(
                      255, r.clamp(0, 255), g.clamp(0, 255), b.clamp(0, 255));
                }
              }
            }
          }
        }
      }
    }
  } catch (_) {}

  return null;
}

Process? pythonBackend;
bool _shuttingDown = false;

/// True in a GNOME session (`XDG_CURRENT_DESKTOP` such as `ubuntu:GNOME`).
bool _isGnomeDesktop() {
  final desktops = Platform.environment['XDG_CURRENT_DESKTOP'] ?? '';
  return desktops.split(':').any((d) => d.trim().toLowerCase() == 'gnome');
}

String? _backendPath;
int _restartCount = 0;
DateTime? _firstRestartTime;
const int _maxRestartsInWindow = 5;
const Duration _restartWindow = Duration(seconds: 60);
const Duration _restartDelay = Duration(seconds: 3);

Future<void> startPythonBackend() async {
  // The backend creates its socket (on Windows, its connection file) only once it
  // is listening: if the file is missing no backend is running, so skip the probe
  // and launch it right away.
  // If it exists, probe it (it may be a stale one left by a crashed backend).
  final client = createUdsClient();
  try {
    for (int i = 0; File(ipcEndpointPath()).existsSync() && i < 3; i++) {
      try {
        final res = await client
            .get(Uri.parse('http://localhost/status'))
            .timeout(const Duration(milliseconds: 1000));
        if (res.statusCode == 200) {
          debugPrint('Python backend is already running.');
          return;
        }
      } on TimeoutException {
        // Something accepted the connection but is slow to answer: retry.
        if (i < 2) {
          await Future.delayed(const Duration(milliseconds: 500));
        }
      } catch (_) {
        // Connection refused (wrapped in http.ClientException): stale socket,
        // nobody is listening.
        break;
      }
    }
  } finally {
    client.close();
  }

  if (_backendPath == null) {
    // resolvedExecutable has symlinks resolved, so this also works when the GUI is
    // started via /usr/bin/select-to-speech-gui.
    final String executablePath = Platform.resolvedExecutable;
    final String exeDir = File(executablePath).parent.path;
    final String sep = Platform.pathSeparator;
    final String backendName =
        Platform.isWindows ? 'select-to-speech.exe' : 'select-to-speech';
    final String venvBinDir = Platform.isWindows ? 'Scripts' : 'bin';

    // Native packages: /usr/lib/select-to-speech/{gui,backend}/
    // (on Windows the installer uses the same two folders).
    final packagedBackend =
        '${File(exeDir).parent.path}${sep}backend$sep$backendName';
    if (File(packagedBackend).existsSync()) {
      _backendPath = packagedBackend;
    }

    // Traverse upwards to look for .venv or local binary. The root is its own
    // parent ("/" on Linux, "C:\" on Windows).
    if (_backendPath == null) {
      Directory current = Directory(executablePath).parent;
      while (current.parent.path != current.path) {
        final venvBin =
            '${current.path}$sep.venv$sep$venvBinDir$sep$backendName';
        if (File(venvBin).existsSync()) {
          _backendPath = venvBin;
          break;
        }
        if (Directory('${current.path}$sep.venv').existsSync()) {
          _backendPath = venvBin;
          break;
        }
        current = current.parent;
      }
    }
  }

  if (_backendPath != null) {
    await _launchAndMonitorBackend();
  } else {
    debugPrint(
        'Warning: could not find select-to-speech backend binary or .venv');
  }
}

Future<void> _launchAndMonitorBackend() async {
  try {
    pythonBackend = await Process.start(_backendPath!, []);
    debugPrint('Python backend started with PID: ${pythonBackend?.pid}');

    // Drain stdout and stderr so that child writes never block on full pipe buffers
    pythonBackend?.stdout
        .transform(utf8.decoder)
        .transform(const LineSplitter())
        .listen((line) {
      debugPrint('[Backend] $line');
    }, onError: (e) {
      debugPrint('Backend stdout stream error: $e');
    });

    pythonBackend?.stderr
        .transform(utf8.decoder)
        .transform(const LineSplitter())
        .listen((line) {
      debugPrint('[Backend Error] $line');
    }, onError: (e) {
      debugPrint('Backend stderr stream error: $e');
    });

    // Monitor the process and auto-restart on unexpected exit
    pythonBackend?.exitCode.then((exitCode) async {
      debugPrint('Python backend exited with code: $exitCode');
      if (_shuttingDown) return;

      // Rate-limit restarts to avoid infinite crash loops
      final now = DateTime.now();
      if (_firstRestartTime == null ||
          now.difference(_firstRestartTime!) > _restartWindow) {
        _restartCount = 0;
        _firstRestartTime = now;
      }
      _restartCount++;

      if (_restartCount > _maxRestartsInWindow) {
        debugPrint(
            'Backend crashed $_restartCount times in ${_restartWindow.inSeconds}s. Giving up auto-restart.');
        return;
      }

      debugPrint(
          'Restarting backend in ${_restartDelay.inSeconds}s (attempt $_restartCount/$_maxRestartsInWindow)...');
      await Future.delayed(_restartDelay);
      if (!_shuttingDown) {
        await _launchAndMonitorBackend();
      }
    });
  } catch (e) {
    debugPrint('Error starting python backend: $e');
  }
}

String udsSocketPath() {
  final String homeDir = Platform.environment['HOME'] ?? '';
  return '$homeDir/.local/state/select-to-speech/ipc.sock';
}

/// Windows: file in which the backend publishes the loopback port it listens
/// on and the token every request must carry (`get_state_dir()` in config.py).
String ipcInfoPath() {
  final String base = Platform.environment['LOCALAPPDATA'] ??
      '${Platform.environment['USERPROFILE'] ?? ''}\\AppData\\Local';
  return '$base\\select-to-speech\\state\\ipc.json';
}

/// File that exists while a backend is listening.
String ipcEndpointPath() =>
    Platform.isWindows ? ipcInfoPath() : udsSocketPath();

/// Where the backend writes its log, as shown to the user.
String logPathForDisplay() => Platform.isWindows
    ? '%LOCALAPPDATA%\\select-to-speech\\state\\app.log'
    : '~/.local/state/select-to-speech/app.log';

/// HTTP client for the backend on Windows, where it listens on a loopback TCP
/// port instead of a Unix socket.
///
/// Requests are written for `http://localhost/...` as on Linux: each one is
/// redirected to the published port and given the token. The connection file
/// is read at every request, because a restarted backend has a new port and a
/// new token.
class TcpIpcClient extends http.BaseClient {
  static const String tokenHeader = 'X-STS-Token';

  final http.Client _inner = IOClient(HttpClient());

  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) {
    final info = _readInfo();
    if (info == null) {
      throw http.ClientException('The backend is not running', request.url);
    }
    final forwarded = http.StreamedRequest(
        request.method,
        request.url.replace(
            scheme: 'http',
            host: (info['host'] as String?) ?? '127.0.0.1',
            port: info['port'] as int))
      ..headers.addAll(request.headers)
      ..headers[tokenHeader] = info['token'] as String
      ..contentLength = request.contentLength
      ..followRedirects = request.followRedirects
      ..maxRedirects = request.maxRedirects
      ..persistentConnection = request.persistentConnection;
    unawaited(request.finalize().pipe(forwarded.sink));
    return _inner.send(forwarded);
  }

  Map<String, dynamic>? _readInfo() {
    try {
      final info = jsonDecode(File(ipcInfoPath()).readAsStringSync());
      if (info is Map<String, dynamic> &&
          info['port'] is int &&
          info['token'] is String) {
        return info;
      }
    } catch (_) {
      // Missing, or being replaced right now by a backend that is starting.
    }
    return null;
  }

  @override
  void close() => _inner.close();
}

http.Client createUdsClient() {
  if (Platform.isWindows) return TcpIpcClient();
  final String socketPath = udsSocketPath();
  var ioClient = HttpClient()
    ..connectionFactory = (uri, proxyHost, proxyPort) {
      return Socket.startConnect(
          InternetAddress(socketPath, type: InternetAddressType.unix), 0);
    };
  return IOClient(ioClient);
}

ThemeData _buildMaterial3Theme(ColorScheme colorScheme) {
  return ThemeData(
    useMaterial3: true,
    colorScheme: colorScheme,
    fontFamily: 'Inter',
    scaffoldBackgroundColor: colorScheme.surface,
    cardTheme: CardThemeData(
      elevation: 0,
      color: colorScheme.surfaceContainerLow,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(24),
        side: BorderSide(
          color: colorScheme.outlineVariant.withValues(alpha: 0.5),
          width: 1,
        ),
      ),
    ),
    navigationDrawerTheme: NavigationDrawerThemeData(
      backgroundColor: colorScheme.surfaceContainerLow,
      indicatorColor: colorScheme.secondaryContainer,
      indicatorShape: const StadiumBorder(),
      tileHeight: 52,
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: colorScheme.surfaceContainerHighest.withValues(alpha: 0.45),
      contentPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(color: colorScheme.outlineVariant),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(
            color: colorScheme.outlineVariant.withValues(alpha: 0.7)),
      ),
      focusedBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(14),
        borderSide: BorderSide(color: colorScheme.primary, width: 2),
      ),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 14),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      ),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
    ),
    dividerTheme: DividerThemeData(
      color: colorScheme.outlineVariant.withValues(alpha: 0.5),
      thickness: 1,
      space: 24,
    ),
    sliderTheme: const SliderThemeData(
      trackHeight: 6,
    ),
  );
}

class SelectToSpeechApp extends StatelessWidget {
  const SelectToSpeechApp({super.key});

  @override
  Widget build(BuildContext context) {
    return DynamicColorBuilder(
      builder: (ColorScheme? lightDynamic, ColorScheme? darkDynamic) {
        return ValueListenableBuilder<Color?>(
          valueListenable: systemAccentColorNotifier,
          builder: (context, linuxAccent, _) {
            final Color effectiveSeed = linuxAccent ??
                lightDynamic?.primary ??
                darkDynamic?.primary ??
                kDefaultSeedColor;

            final ColorScheme lightScheme = ColorScheme.fromSeed(
              seedColor: effectiveSeed,
              brightness: Brightness.light,
              dynamicSchemeVariant: DynamicSchemeVariant.content,
            );
            final ColorScheme darkScheme = ColorScheme.fromSeed(
              seedColor: effectiveSeed,
              brightness: Brightness.dark,
              dynamicSchemeVariant: DynamicSchemeVariant.content,
            );

            return ValueListenableBuilder<ThemeMode>(
              valueListenable: themeModeNotifier,
              builder: (context, currentThemeMode, _) {
                return ValueListenableBuilder<Locale?>(
                  valueListenable: localeNotifier,
                  builder: (context, locale, _) => MaterialApp(
                    title: 'Select to Speech',
                    debugShowCheckedModeBanner: false,
                    locale: locale,
                    supportedLocales: kSupportedLocales,
                    localizationsDelegates:
                        GlobalMaterialLocalizations.delegates,
                    themeMode: currentThemeMode,
                    themeAnimationDuration: const Duration(milliseconds: 350),
                    themeAnimationCurve: Curves.easeOutCubic,
                    theme: _buildMaterial3Theme(lightScheme),
                    darkTheme: _buildMaterial3Theme(darkScheme),
                    home: const SettingsScreen(),
                  ),
                );
              },
            );
          },
        );
      },
    );
  }
}

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key});

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen>
    with WidgetsBindingObserver {
  late http.Client apiClient;

  // Tray objects are kept alive here: nativeapi frees them when they are
  // garbage collected.
  tray.TrayIcon? _trayIcon;
  tray.Menu? _trayMenu;
  tray.MenuItem? _traySettingsItem;
  tray.MenuItem? _trayQuitItem;
  DateTime? _lastSettingsOpen;

  // Windows only: channel to the runner, and the theme of the taskbar it reports
  // (null elsewhere, and until the first answer).
  static const MethodChannel _systemChannel =
      MethodChannel('select_to_speech/system');
  bool? _taskbarUsesLightTheme;
  int _selectedIndex = 0;

  bool isLoading = true;
  Map<String, dynamic>? config;
  List<dynamic> audioDevices = [];

  /// Voices of the active engine: language code → voice entries from `/voices`.
  Map<String, List<Map<String, dynamic>>> availableVoices = {};
  List<Map<String, dynamic>> installedModels = [];
  List<String> ocrLanguages = [];
  bool ocrInstalled = true;

  /// Shortcuts the backend could not register: action (`play`, `pause`, `stop`,
  /// `ocr`) -> reason (`in_use`, `unsupported`, `error`). Only Windows reports any.
  Map<String, String> hotkeyErrors = {};

  /// Shortcuts held by the desktop (GNOME/KDE on Wayland), changed in its
  /// settings: {configurable: bool, keys: {play: [Alt, T], ...}}, or null.
  Map<String, dynamic>? desktopShortcuts;
  List<Map<String, dynamic>> availableModels = [];
  Map<String, dynamic>? hardwareInfo;

  // Download state variables
  bool isDownloading = false;
  bool isModelInstalled = true;

  /// True while the voices of a newly selected engine are being read.
  bool voicesLoading = false;
  double downloadProgress = 0.0;
  String downloadStatus = 'idle';
  String? downloadError;
  // What is being downloaded: a Kokoro model or a Piper voice
  String? downloadEngine;
  String? downloadModelId;

  // Neural punctuation state
  bool isPunctInstalled = false;
  bool isPunctDownloading = false;
  double punctDownloadProgress = 0.0;
  String punctDownloadStatus = 'idle';

  Timer? _saveTimer;
  // Watches for voice downloads that the settings did not start (a reading
  // whose voice is missing downloads it), so that their progress shows here too
  Timer? _downloadWatchTimer;

  static const Map<String, Map<String, String>> translations = {
    'en': {
      'app_title': 'Select to Speech',
      'settings': 'Settings',
      'quit': 'Quit',
      'failed_connect': 'Failed to connect to backend',
      'retry': 'Retry',
      'tab_voice': 'Voice',
      'tab_audio': 'Audio',
      'tab_ocr': 'OCR',
      'tab_shortcuts': 'Shortcuts',
      'tab_general': 'General',
      'save_settings': 'Save Settings',
      'voice_config': 'Voice Configuration',
      'voice_model': 'Voice Model',
      'default_language': 'Default Language',
      'download': 'Download',
      'downloading': 'Downloading...',
      'preparing_download': 'Preparing download...',
      'error': 'Error',
      'language_voices': 'Language Voices',
      'audio_settings': 'Audio Settings',
      'output_device': 'Output Device',
      'default_device': 'Default System Device',
      'speed': 'Speed',
      'pitch': 'Pitch',
      'volume': 'Volume',
      'keyboard_shortcuts': 'Keyboard Shortcuts',
      'ocr_settings': 'OCR Settings',
      'ocr_language': 'Tesseract Language',
      'modifier_key': 'Modifier Key',
      'trigger_key': 'Trigger Key (e.g. esc)',
      'pause_key': 'Pause/Resume Key (e.g. w)',
      'stop_key': 'Stop Key (e.g. s)',
      'ocr_key': 'OCR Key',
      'pointer_key': 'Read Under the Pointer Key (e.g. e)',
      'hotkey_in_use':
          'Already used by Windows or another program: the shortcut does not work. Choose another key, or close that program.',
      'hotkey_unsupported':
          'This key cannot be used as a shortcut. Choose another one.',
      'hotkey_error':
          'The shortcut could not be registered, so it does not work. Choose another key.',
      'hotkey_needs_portal':
          'This version of GNOME lets applications have global shortcuts only from GNOME 48 on: here the shortcut works only in X11 applications.',
      'hotkey_rejected':
          'The shortcut was not allowed by the desktop, so it does not work. Allow it in GNOME Settings → Apps → Select to Speech, or on KDE in System Settings → Keyboard → Shortcuts.',
      'hotkey_desktop_key':
          'The desktop keeps another key for this shortcut, so the one set here does not work. Change it in GNOME Settings → Apps → Select to Speech, or on KDE in System Settings → Keyboard → Shortcuts.',
      'general_settings': 'General Settings',
      'appearance': 'Appearance',
      'performance': 'Performance',
      'text_processing': 'Text Processing',
      'diagnostics': 'Diagnostics',
      'gui_language': 'GUI Language',
      'reset_default': 'Reset to the default value ({value})',
      'shortcut_change_hint': 'Activate, then press the new key combination',
      'enable_debug': 'Enable Debug Logging',
      'check_logs': 'Check logs at {path}',
      'save_success': 'Settings saved successfully!',
      'save_failed': 'Failed to save settings',
      'download_success': 'Model downloaded successfully!',
      'download_failed': 'Download failed',
      'none_disabled': 'None / Disabled',
      'lang_auto': 'System Default',
      'lang_en': 'English',
      'lang_it': 'Italian',
      'lang_es': 'Spanish',
      'lang_fr': 'French',
      'lang_pt': 'Portuguese',
      'lang_hi': 'Hindi',
      'lang_ja': 'Japanese',
      'lang_zh': 'Chinese',
      'voice_lang_template': '{lang} Voice',
      'tts_engine': 'Speech Engine',
      'engine_windows_desc':
          'Voices installed in Windows: nothing to download. Quality and languages depend on the voices you have installed.',
      'windows_add_voices': 'Add voices in Windows settings',
      'windows_no_voices':
          'No voice is installed in Windows. Add one in the Windows settings.',
      'kokoro_voices_need_model': 'Download the model to choose the voices.',
      'ocr_not_installed_windows':
          'Tesseract is not installed. To read text from the screen (OCR), install it by running "winget install -e --id UB-Mannheim.TesseractOCR" in a terminal and select the language data you need in its installer, then restart Select to Speech.',
      'engine_kokoro_desc':
          'One model (~130–350 MB) with natural voices for 8 languages.',
      'engine_piper_desc':
          'Light voices for over 40 languages: each voice is downloaded separately.',
      'engine_supertonic_desc':
          'One model (~130 MB) that reads 31 languages with the same ten voices, fast.',
      'supertonic_model': 'Voice Model',
      'supertonic_quality': 'Quality',
      'supertonic_quality_desc':
          'More synthesis steps give a cleaner voice and take longer.',
      'supertonic_steps_fast': 'Fast',
      'supertonic_steps_balanced': 'Balanced',
      'supertonic_steps_high': 'High',
      'supertonic_steps_custom': '{n} steps',
      'voice_female': 'Female voice {n}',
      'voice_male': 'Male voice {n}',
      'piper_precision': 'Model Precision',
      'piper_precision_desc':
          'Applies to every Piper voice. Changing it requires downloading the voices again.',
      'quality_x_low': 'Very low quality',
      'quality_low': 'Low quality',
      'quality_medium': 'Medium quality',
      'quality_high': 'High quality',
      'speaker': 'Speaker ({count} available)',
      'downloaded_voices': 'Downloaded Voices',
      'no_downloaded_voices': 'No voice has been downloaded yet.',
      'disk_usage': 'Disk space used: {size}',
      'in_use': 'In use',
      'delete': 'Delete',
      'cancel': 'Cancel',
      'delete_model_title': 'Delete voice?',
      'delete_model_body':
          '"{name}" will be removed from disk. If a language still uses it, it will be downloaded again the next time it speaks.',
      'theme': 'Theme',
      'theme_dark': 'Dark',
      'theme_light': 'Light',
      'theme_system': 'System Default',
      'press_a_key': 'Press the shortcut (e.g. Ctrl+Alt+R)...',
      'desktop_shortcuts_info':
          'On this desktop the shortcuts are held by the system, which keeps its own keys: these are the ones it uses. Change them in the system settings.',
      'open_system_shortcuts': 'Open system settings',
      'desktop_shortcuts_where':
          'Change them in GNOME Settings → Apps → Select to Speech, or on KDE in System Settings → Keyboard → Shortcuts.',
      'shortcut_not_set': 'No key',
      'no_ocr_langs':
          'No Tesseract languages found. Please install language packages.',
      'ocr_not_installed':
          'Tesseract is not installed. To read text from the screen (OCR), install Tesseract and the language packs you need. Run "select-to-speech --check" to see the install command.',
      'ducking': 'Audio Ducking',
      'ducking_desc': 'Lower background volume while reading',
      'sentence_pause': 'Pause Between Sentences',
      'bass': 'Bass',
      'treble': 'Treble',
      'normalize_volume': 'Even Voice Volume',
      'normalize_volume_desc': 'Bring every voice to the same loudness',
      'piper_expressiveness': 'Expressiveness',
      'piper_expressiveness_desc':
          'How much the voice and its rhythm vary. At 0 the reading is flat and always the same.',
      'hardware_threads': 'Inference Threads',
      'threads_auto': 'Auto ({count} threads)',
      'hardware_cpu_info': 'Detected CPU: {cpu}',
      'text_normalization': 'Smart Text Formatting & Line Unwrap',
      'text_normalization_desc':
          'Rejoin hyphenated words, fix soft line wraps, and format list pauses',
      'neural_punctuation': 'Neural Punctuation Restoration',
      'neural_punctuation_desc':
          'Model: Sherpa-ONNX CT-Transformer INT8. Supported languages: English (en) and Chinese (zh).',
      'punct_download_btn': 'Download Punctuation Model (~62 MB)',
      'punct_downloading': 'Downloading Punctuation Model...',
      'punct_installed_badge': 'Model installed',
    },
    'it': {
      'app_title': 'Select to Speech',
      'settings': 'Impostazioni',
      'quit': 'Esci',
      'failed_connect': 'Impossibile connettersi al backend',
      'retry': 'Riprova',
      'tab_voice': 'Voce',
      'tab_audio': 'Audio',
      'tab_ocr': 'OCR',
      'tab_shortcuts': 'Scorciatoie',
      'tab_general': 'Generale',
      'save_settings': 'Salva Impostazioni',
      'voice_config': 'Configurazione Voce',
      'voice_model': 'Modello Vocale',
      'default_language': 'Lingua Predefinita',
      'download': 'Scarica',
      'downloading': 'Download in corso...',
      'preparing_download': 'Preparazione download...',
      'error': 'Errore',
      'language_voices': 'Voci delle Lingue',
      'audio_settings': 'Impostazioni Audio',
      'output_device': 'Dispositivo di Output',
      'default_device': 'Dispositivo di Sistema Predefinito',
      'speed': 'Velocità',
      'pitch': 'Tonalità',
      'volume': 'Volume',
      'keyboard_shortcuts': 'Scorciatoie da Tastiera',
      'ocr_settings': 'Impostazioni OCR',
      'ocr_language': 'Lingua Tesseract',
      'modifier_key': 'Tasto Modificatore',
      'trigger_key': 'Tasto di Attivazione (es. esc)',
      'pause_key': 'Tasto Pausa/Riprendi (es. w)',
      'stop_key': 'Tasto Interrompi (es. s)',
      'ocr_key': 'Tasto OCR',
      'pointer_key': 'Tasto lettura sotto il puntatore (es. e)',
      'hotkey_in_use':
          'Già usata da Windows o da un altro programma: la scorciatoia non funziona. Scegli un altro tasto, oppure chiudi quel programma.',
      'hotkey_unsupported':
          'Questo tasto non può essere usato come scorciatoia. Scegline un altro.',
      'hotkey_error':
          'Non è stato possibile registrare la scorciatoia, che quindi non funziona. Scegli un altro tasto.',
      'hotkey_needs_portal':
          'Questa versione di GNOME permette alle applicazioni le scorciatoie globali solo da GNOME 48: qui la scorciatoia funziona solo nelle applicazioni X11.',
      'hotkey_rejected':
          'La scorciatoia non è stata permessa dal desktop, quindi non funziona. Permettila in Impostazioni di GNOME → App → Select to Speech, oppure su KDE in Impostazioni di sistema → Tastiera → Scorciatoie.',
      'hotkey_desktop_key':
          'Il desktop tiene un altro tasto per questa scorciatoia, quindi quello impostato qui non funziona. Cambialo in Impostazioni di GNOME → App → Select to Speech, oppure su KDE in Impostazioni di sistema → Tastiera → Scorciatoie.',
      'general_settings': 'Impostazioni Generali',
      'appearance': 'Aspetto',
      'performance': 'Prestazioni',
      'text_processing': 'Elaborazione del Testo',
      'diagnostics': 'Diagnostica',
      'gui_language': 'Lingua dell\'Interfaccia',
      'reset_default': 'Ripristina il valore predefinito ({value})',
      'shortcut_change_hint':
          'Attiva e poi premi la nuova combinazione di tasti',
      'enable_debug': 'Abilita Log di Debug',
      'check_logs': 'Controlla i log in {path}',
      'save_success': 'Impostazioni salvate con successo!',
      'save_failed': 'Salvataggio delle impostazioni fallito',
      'download_success': 'Modello scaricato con successo!',
      'download_failed': 'Download fallito',
      'none_disabled': 'Nessuna / Disabilitata',
      'lang_auto': 'Predefinito di Sistema',
      'lang_en': 'Inglese',
      'lang_it': 'Italiano',
      'lang_es': 'Spagnolo',
      'lang_fr': 'Francese',
      'lang_pt': 'Portoghese',
      'lang_hi': 'Hindi',
      'lang_ja': 'Giapponese',
      'lang_zh': 'Cinese',
      'voice_lang_template': 'Voce {lang}',
      'tts_engine': 'Motore di Sintesi',
      'engine_windows_desc':
          'Voci installate in Windows: nessun download. Qualità e lingue dipendono dalle voci che hai installato.',
      'windows_add_voices': 'Aggiungi voci nelle impostazioni di Windows',
      'windows_no_voices':
          'Nessuna voce installata in Windows. Aggiungine una dalle impostazioni di Windows.',
      'kokoro_voices_need_model': 'Scarica il modello per scegliere le voci.',
      'ocr_not_installed_windows':
          'Tesseract non è installato. Per leggere il testo dallo schermo (OCR), installalo eseguendo "winget install -e --id UB-Mannheim.TesseractOCR" in un terminale e seleziona nel suo installer i dati delle lingue che ti servono, poi riavvia Select to Speech.',
      'engine_kokoro_desc':
          'Un unico modello (~130–350 MB) con voci naturali per 8 lingue.',
      'engine_piper_desc':
          'Voci leggere per oltre 40 lingue: ogni voce si scarica separatamente.',
      'engine_supertonic_desc':
          'Un solo modello (~130 MB) che legge 31 lingue con le stesse dieci voci, veloce.',
      'supertonic_model': 'Modello Vocale',
      'supertonic_quality': 'Qualità',
      'supertonic_quality_desc':
          'Più passi di sintesi danno una voce più pulita e richiedono più tempo.',
      'supertonic_steps_fast': 'Veloce',
      'supertonic_steps_balanced': 'Bilanciata',
      'supertonic_steps_high': 'Alta',
      'supertonic_steps_custom': '{n} passi',
      'voice_female': 'Voce femminile {n}',
      'voice_male': 'Voce maschile {n}',
      'piper_precision': 'Precisione del Modello',
      'piper_precision_desc':
          'Vale per tutte le voci Piper. Se la cambi, le voci vanno scaricate di nuovo.',
      'quality_x_low': 'Qualità molto bassa',
      'quality_low': 'Qualità bassa',
      'quality_medium': 'Qualità media',
      'quality_high': 'Qualità alta',
      'speaker': 'Speaker ({count} disponibili)',
      'downloaded_voices': 'Voci Scaricate',
      'no_downloaded_voices': 'Non hai ancora scaricato nessuna voce.',
      'disk_usage': 'Spazio occupato: {size}',
      'in_use': 'In uso',
      'delete': 'Elimina',
      'cancel': 'Annulla',
      'delete_model_title': 'Eliminare la voce?',
      'delete_model_body':
          '"{name}" verrà rimossa dal disco. Se una lingua la usa ancora, verrà scaricata di nuovo alla prossima lettura.',
      'theme': 'Tema',
      'theme_dark': 'Scuro',
      'theme_light': 'Chiaro',
      'theme_system': 'Predefinito di Sistema',
      'press_a_key': 'Premi la scorciatoia (es. Ctrl+Alt+R)...',
      'desktop_shortcuts_info':
          'Su questo desktop le scorciatoie sono gestite dal sistema, che tiene i suoi tasti: questi sono quelli che usa. Cambiali nelle impostazioni di sistema.',
      'open_system_shortcuts': 'Apri le impostazioni di sistema',
      'desktop_shortcuts_where':
          'Cambiale in Impostazioni di GNOME → App → Select to Speech, oppure su KDE in Impostazioni di sistema → Tastiera → Scorciatoie.',
      'shortcut_not_set': 'Nessun tasto',
      'no_ocr_langs':
          'Nessuna lingua trovata per Tesseract. Installa i pacchetti lingua.',
      'ocr_not_installed':
          'Tesseract non è installato. Per leggere il testo dallo schermo (OCR) installa Tesseract e i pacchetti lingua che ti servono. Esegui "select-to-speech --check" per vedere il comando di installazione.',
      'ducking': 'Ducking Audio',
      'ducking_desc': 'Abbassa il volume di sottofondo durante la lettura',
      'sentence_pause': 'Pausa tra le Frasi',
      'bass': 'Bassi',
      'treble': 'Alti',
      'normalize_volume': 'Volume Uniforme delle Voci',
      'normalize_volume_desc': 'Porta tutte le voci allo stesso volume',
      'piper_expressiveness': 'Espressività',
      'piper_expressiveness_desc':
          'Quanto variano la voce e il suo ritmo. A 0 la lettura è piatta e sempre uguale.',
      'hardware_threads': 'Thread di Calcolo',
      'threads_auto': 'Automatico ({count} thread)',
      'hardware_cpu_info': 'Processore Rilevato: {cpu}',
      'text_normalization': 'Formattazione Intelligente del Testo',
      'text_normalization_desc':
          'Ricompone parole sillabate (a capo), unisce righe spezzate e imposta pause negli elenchi',
      'neural_punctuation': 'Ripristino Punteggiatura Neurale',
      'neural_punctuation_desc':
          'Modello: Sherpa-ONNX CT-Transformer INT8. Lingue supportate: Inglese (en) e Cinese (zh).',
      'punct_download_btn': 'Scarica Modello Punteggiatura (~62 MB)',
      'punct_downloading': 'Download modello di punteggiatura in corso...',
      'punct_installed_badge': 'Modello installato',
    },
    'es': {
      'app_title': 'Select to Speech',
      'settings': 'Ajustes',
      'quit': 'Salir',
      'failed_connect': 'Error al conectar con el backend',
      'retry': 'Reintentar',
      'tab_voice': 'Voz',
      'tab_audio': 'Audio',
      'tab_ocr': 'OCR',
      'tab_shortcuts': 'Atajos',
      'tab_general': 'General',
      'save_settings': 'Guardar Ajustes',
      'voice_config': 'Configuración de Voz',
      'voice_model': 'Modelo de Voz',
      'default_language': 'Idioma Predeterminado',
      'download': 'Descargar',
      'downloading': 'Descargando...',
      'preparing_download': 'Preparando descarga...',
      'error': 'Error',
      'language_voices': 'Voces de los Idiomas',
      'audio_settings': 'Ajustes de Audio',
      'output_device': 'Dispositivo de Salida',
      'default_device': 'Dispositivo de Sistema Predeterminado',
      'speed': 'Velocidad',
      'pitch': 'Tono',
      'volume': 'Volumen',
      'keyboard_shortcuts': 'Atajos de Teclado',
      'ocr_settings': 'Ajustes de OCR',
      'ocr_language': 'Idioma de Tesseract',
      'modifier_key': 'Tecla Modificadora',
      'trigger_key': 'Tecla de Activación (ej. esc)',
      'pause_key': 'Tecla Pausa/Reanudar (ej. w)',
      'stop_key': 'Tecla Detener (ej. s)',
      'ocr_key': 'Tecla OCR',
      'pointer_key': 'Tecla de lectura bajo el puntero (ej. e)',
      'hotkey_in_use':
          'Ya la usa Windows u otro programa: el atajo no funciona. Elige otra tecla o cierra ese programa.',
      'hotkey_unsupported':
          'Esta tecla no se puede usar como atajo. Elige otra.',
      'hotkey_error':
          'No se pudo registrar el atajo, por lo que no funciona. Elige otra tecla.',
      'hotkey_needs_portal':
          'Esta versión de GNOME solo permite atajos globales a las aplicaciones a partir de GNOME 48: aquí el atajo solo funciona en aplicaciones X11.',
      'hotkey_rejected':
          'El escritorio no permitió el atajo, así que no funciona. Permítelo en Configuración de GNOME → Aplicaciones → Select to Speech, o en KDE en Preferencias del sistema → Teclado → Atajos de teclado.',
      'hotkey_desktop_key':
          'El escritorio mantiene otra tecla para este atajo, así que la configurada aquí no funciona. Cámbiala en Configuración de GNOME → Aplicaciones → Select to Speech, o en KDE en Preferencias del sistema → Teclado → Atajos de teclado.',
      'general_settings': 'Ajustes Generales',
      'appearance': 'Apariencia',
      'performance': 'Rendimiento',
      'text_processing': 'Procesamiento de Texto',
      'diagnostics': 'Diagnóstico',
      'gui_language': 'Idioma de la Interfaz',
      'reset_default': 'Restablecer el valor predeterminado ({value})',
      'shortcut_change_hint': 'Actívalo y pulsa la nueva combinación de teclas',
      'enable_debug': 'Habilitar Registro de Depuración',
      'check_logs': 'Revisa los registros en {path}',
      'save_success': '¡Ajustes guardados con éxito!',
      'save_failed': 'Error al guardar los ajustes',
      'download_success': '¡Modelo descargado con éxito!',
      'download_failed': 'Descarga fallida',
      'none_disabled': 'Ninguna / Desactivada',
      'lang_auto': 'Predeterminado del Sistema',
      'lang_en': 'Inglés',
      'lang_it': 'Italiano',
      'lang_es': 'Español',
      'lang_fr': 'Francés',
      'lang_pt': 'Portugués',
      'lang_hi': 'Hindi',
      'lang_ja': 'Japonés',
      'lang_zh': 'Chino',
      'voice_lang_template': 'Voz {lang}',
      'tts_engine': 'Motor de Síntesis',
      'engine_windows_desc':
          'Voces instaladas en Windows: sin descargas. La calidad y los idiomas dependen de las voces que tengas instaladas.',
      'windows_add_voices': 'Añadir voces en la configuración de Windows',
      'windows_no_voices':
          'No hay ninguna voz instalada en Windows. Añade una desde la configuración de Windows.',
      'kokoro_voices_need_model': 'Descarga el modelo para elegir las voces.',
      'ocr_not_installed_windows':
          'Tesseract no está instalado. Para leer texto de la pantalla (OCR), instálalo ejecutando "winget install -e --id UB-Mannheim.TesseractOCR" en una terminal y selecciona en su instalador los datos de los idiomas que necesites; después reinicia Select to Speech.',
      'engine_kokoro_desc':
          'Un único modelo (~130–350 MB) con voces naturales para 8 idiomas.',
      'engine_piper_desc':
          'Voces ligeras para más de 40 idiomas: cada voz se descarga por separado.',
      'engine_supertonic_desc':
          'Un solo modelo (~130 MB) que lee 31 idiomas con las mismas diez voces, rápido.',
      'supertonic_model': 'Modelo de Voz',
      'supertonic_quality': 'Calidad',
      'supertonic_quality_desc':
          'Más pasos de síntesis dan una voz más limpia y tardan más.',
      'supertonic_steps_fast': 'Rápida',
      'supertonic_steps_balanced': 'Equilibrada',
      'supertonic_steps_high': 'Alta',
      'supertonic_steps_custom': '{n} pasos',
      'voice_female': 'Voz femenina {n}',
      'voice_male': 'Voz masculina {n}',
      'piper_precision': 'Precisión del Modelo',
      'piper_precision_desc':
          'Se aplica a todas las voces Piper. Si la cambias, hay que volver a descargar las voces.',
      'quality_x_low': 'Calidad muy baja',
      'quality_low': 'Calidad baja',
      'quality_medium': 'Calidad media',
      'quality_high': 'Calidad alta',
      'speaker': 'Hablante ({count} disponibles)',
      'downloaded_voices': 'Voces Descargadas',
      'no_downloaded_voices': 'Todavía no has descargado ninguna voz.',
      'disk_usage': 'Espacio ocupado: {size}',
      'in_use': 'En uso',
      'delete': 'Eliminar',
      'cancel': 'Cancelar',
      'delete_model_title': '¿Eliminar la voz?',
      'delete_model_body':
          '"{name}" se eliminará del disco. Si un idioma todavía la usa, se volverá a descargar la próxima vez que hable.',
      'theme': 'Tema',
      'theme_dark': 'Oscuro',
      'theme_light': 'Claro',
      'theme_system': 'Predeterminado del Sistema',
      'press_a_key': 'Pulsa el atajo (p. ej. Ctrl+Alt+R)...',
      'desktop_shortcuts_info':
          'En este escritorio los atajos los gestiona el sistema, que mantiene sus propias teclas: estas son las que usa. Cámbialas en la configuración del sistema.',
      'open_system_shortcuts': 'Abrir la configuración del sistema',
      'desktop_shortcuts_where':
          'Cámbialos en Configuración de GNOME → Aplicaciones → Select to Speech, o en KDE en Preferencias del sistema → Teclado → Atajos de teclado.',
      'shortcut_not_set': 'Sin tecla',
      'no_ocr_langs':
          'No se encontraron idiomas de Tesseract. Por favor instala los paquetes de idioma.',
      'ocr_not_installed':
          'Tesseract no está instalado. Para leer texto de la pantalla (OCR), instala Tesseract y los paquetes de idioma que necesites. Ejecuta "select-to-speech --check" para ver el comando de instalación.',
      'ducking': 'Atenuación de Audio',
      'ducking_desc': 'Bajar el volumen de fondo durante la lectura',
      'sentence_pause': 'Pausa entre Frases',
      'bass': 'Graves',
      'treble': 'Agudos',
      'normalize_volume': 'Volumen Uniforme de las Voces',
      'normalize_volume_desc': 'Lleva todas las voces al mismo volumen',
      'piper_expressiveness': 'Expresividad',
      'piper_expressiveness_desc':
          'Cuánto varían la voz y su ritmo. En 0 la lectura es plana y siempre igual.',
      'hardware_threads': 'Hilos de Inferencia',
      'threads_auto': 'Automático ({count} hilos)',
      'hardware_cpu_info': 'CPU Detectada: {cpu}',
      'text_normalization': 'Formato Inteligente y Ajuste de Líneas',
      'text_normalization_desc':
          'Recompone palabras cortadas por guiones, une saltos suaves y formatea pausas en listas',
      'neural_punctuation': 'Restauración de Puntuación Neuronal',
      'neural_punctuation_desc':
          'Modelo: Sherpa-ONNX CT-Transformer INT8. Idiomas compatibles: Inglés (en) y Chino (zh).',
      'punct_download_btn': 'Descargar Modelo de Puntuación (~62 MB)',
      'punct_downloading': 'Descargando modelo de puntuación...',
      'punct_installed_badge': 'Modelo instalado',
    },
    'fr': {
      'app_title': 'Select to Speech',
      'settings': 'Paramètres',
      'quit': 'Quitter',
      'failed_connect': 'Échec de connexion au serveur',
      'retry': 'Réessayer',
      'tab_voice': 'Voix',
      'tab_audio': 'Audio',
      'tab_ocr': 'OCR',
      'tab_shortcuts': 'Raccourcis',
      'tab_general': 'Général',
      'save_settings': 'Enregistrer les paramètres',
      'voice_config': 'Configuration de la Voix',
      'voice_model': 'Modèle de Voix',
      'default_language': 'Langue par Défaut',
      'download': 'Télécharger',
      'downloading': 'Téléchargement...',
      'preparing_download': 'Préparation du téléchargement...',
      'error': 'Erreur',
      'language_voices': 'Voix des Langues',
      'audio_settings': 'Paramètres Audio',
      'output_device': 'Périphérique de Sortie',
      'default_device': 'Périphérique Système par Défaut',
      'speed': 'Vitesse',
      'pitch': 'Hauteur',
      'volume': 'Volume',
      'keyboard_shortcuts': 'Raccourcis Clavier',
      'ocr_settings': 'Paramètres OCR',
      'ocr_language': 'Langue Tesseract',
      'modifier_key': 'Touche Modificatrice',
      'trigger_key': 'Touche de Déclenchement (ex. esc)',
      'pause_key': 'Touche Pause/Reprise (ex. w)',
      'stop_key': 'Touche d\'Arrêt (ex. s)',
      'ocr_key': 'Touche OCR',
      'pointer_key': 'Touche de lecture sous le pointeur (ex. e)',
      'hotkey_in_use':
          'Déjà utilisé par Windows ou par un autre programme : le raccourci ne fonctionne pas. Choisissez une autre touche ou fermez ce programme.',
      'hotkey_unsupported':
          'Cette touche ne peut pas servir de raccourci. Choisissez-en une autre.',
      'hotkey_error':
          'Le raccourci n\'a pas pu être enregistré et ne fonctionne donc pas. Choisissez une autre touche.',
      'hotkey_needs_portal':
          'Cette version de GNOME ne permet les raccourcis globaux aux applications qu\'à partir de GNOME 48 : ici le raccourci ne fonctionne que dans les applications X11.',
      'hotkey_rejected':
          'Le raccourci n\'a pas été autorisé par le bureau, il ne fonctionne donc pas. Autorisez-le dans Paramètres de GNOME → Applications → Select to Speech, ou sous KDE dans Configuration du système → Clavier → Raccourcis.',
      'hotkey_desktop_key':
          'Le bureau garde une autre touche pour ce raccourci, celle définie ici ne fonctionne donc pas. Changez-la dans Paramètres de GNOME → Applications → Select to Speech, ou sous KDE dans Configuration du système → Clavier → Raccourcis.',
      'general_settings': 'Paramètres Généraux',
      'appearance': 'Apparence',
      'performance': 'Performances',
      'text_processing': 'Traitement du Texte',
      'diagnostics': 'Diagnostic',
      'gui_language': 'Langue de l\'Interface',
      'reset_default': 'Rétablir la valeur par défaut ({value})',
      'shortcut_change_hint':
          'Activez, puis appuyez sur la nouvelle combinaison de touches',
      'enable_debug': 'Activer le Journal de Débogage',
      'check_logs': 'Vérifiez les journaux dans {path}',
      'save_success': 'Paramètres enregistrés avec succès !',
      'save_failed': 'Échec de l\'enregistrement des paramètres',
      'download_success': 'Modèle téléchargé avec succès !',
      'download_failed': 'Échec du téléchargement',
      'none_disabled': 'Aucune / Désactivée',
      'lang_auto': 'Par Défaut du Système',
      'lang_en': 'Anglais',
      'lang_it': 'Italien',
      'lang_es': 'Espagnol',
      'lang_fr': 'Français',
      'lang_pt': 'Portugais',
      'lang_hi': 'Hindi',
      'lang_ja': 'Japonais',
      'lang_zh': 'Chinois',
      'voice_lang_template': 'Voix {lang}',
      'tts_engine': 'Moteur de Synthèse',
      'engine_windows_desc':
          'Voix installées dans Windows : aucun téléchargement. La qualité et les langues dépendent des voix que vous avez installées.',
      'windows_add_voices': 'Ajouter des voix dans les paramètres de Windows',
      'windows_no_voices':
          'Aucune voix n\'est installée dans Windows. Ajoutez-en une dans les paramètres de Windows.',
      'kokoro_voices_need_model':
          'Téléchargez le modèle pour choisir les voix.',
      'ocr_not_installed_windows':
          'Tesseract n\'est pas installé. Pour lire le texte à l\'écran (OCR), installez-le en exécutant "winget install -e --id UB-Mannheim.TesseractOCR" dans un terminal et sélectionnez dans son installeur les données des langues nécessaires, puis redémarrez Select to Speech.',
      'engine_kokoro_desc':
          'Un seul modèle (~130–350 Mo) avec des voix naturelles pour 8 langues.',
      'engine_piper_desc':
          'Des voix légères pour plus de 40 langues : chaque voix se télécharge séparément.',
      'engine_supertonic_desc':
          'Un seul modèle (~130 Mo) qui lit 31 langues avec les mêmes dix voix, rapide.',
      'supertonic_model': 'Modèle Vocal',
      'supertonic_quality': 'Qualité',
      'supertonic_quality_desc':
          'Plus d\'étapes de synthèse donnent une voix plus nette et prennent plus de temps.',
      'supertonic_steps_fast': 'Rapide',
      'supertonic_steps_balanced': 'Équilibrée',
      'supertonic_steps_high': 'Haute',
      'supertonic_steps_custom': '{n} étapes',
      'voice_female': 'Voix féminine {n}',
      'voice_male': 'Voix masculine {n}',
      'piper_precision': 'Précision du Modèle',
      'piper_precision_desc':
          'S\'applique à toutes les voix Piper. Si vous la changez, les voix doivent être retéléchargées.',
      'quality_x_low': 'Qualité très basse',
      'quality_low': 'Qualité basse',
      'quality_medium': 'Qualité moyenne',
      'quality_high': 'Haute qualité',
      'speaker': 'Locuteur ({count} disponibles)',
      'downloaded_voices': 'Voix Téléchargées',
      'no_downloaded_voices': 'Aucune voix n\'a encore été téléchargée.',
      'disk_usage': 'Espace utilisé : {size}',
      'in_use': 'Utilisée',
      'delete': 'Supprimer',
      'cancel': 'Annuler',
      'delete_model_title': 'Supprimer la voix ?',
      'delete_model_body':
          '« {name} » sera supprimée du disque. Si une langue l\'utilise encore, elle sera retéléchargée à la prochaine lecture.',
      'theme': 'Thème',
      'theme_dark': 'Sombre',
      'theme_light': 'Clair',
      'theme_system': 'Par Défaut du Système',
      'press_a_key': 'Appuyez sur le raccourci (ex. Ctrl+Alt+R)...',
      'desktop_shortcuts_info':
          'Sur ce bureau, les raccourcis sont gérés par le système, qui garde ses propres touches : voici celles qu\'il utilise. Changez-les dans les paramètres du système.',
      'open_system_shortcuts': 'Ouvrir les paramètres du système',
      'desktop_shortcuts_where':
          'Changez-les dans Paramètres de GNOME → Applications → Select to Speech, ou sous KDE dans Configuration du système → Clavier → Raccourcis.',
      'shortcut_not_set': 'Aucune touche',
      'no_ocr_langs':
          'Aucune langue Tesseract trouvée. Veuillez installer les paquets de langue.',
      'ocr_not_installed':
          'Tesseract n\'est pas installé. Pour lire le texte à l\'écran (OCR), installez Tesseract et les paquets de langue nécessaires. Exécutez « select-to-speech --check » pour voir la commande d\'installation.',
      'ducking': 'Atténuation Audio',
      'ducking_desc': 'Baisser le volume d\'arrière-plan pendant la lecture',
      'sentence_pause': 'Pause entre les Phrases',
      'bass': 'Graves',
      'treble': 'Aigus',
      'normalize_volume': 'Volume Uniforme des Voix',
      'normalize_volume_desc': 'Amène toutes les voix au même volume',
      'piper_expressiveness': 'Expressivité',
      'piper_expressiveness_desc':
          'À quel point la voix et son rythme varient. À 0 la lecture est plate et toujours identique.',
      'hardware_threads': 'Threads d\'Inférence',
      'threads_auto': 'Automatique ({count} threads)',
      'hardware_cpu_info': 'Processeur Détecté : {cpu}',
      'text_normalization': 'Formatage Intelligent et Ajustement de Ligne',
      'text_normalization_desc':
          'Recompose les mots coupés par des traits d\'union et insère des pauses logiques',
      'neural_punctuation': 'Restauration de la Ponctuation Neuronale',
      'neural_punctuation_desc':
          'Modèle : Sherpa-ONNX CT-Transformer INT8. Langues supportées : Anglais (en) et Chinois (zh).',
      'punct_download_btn': 'Télécharger le Modèle de Ponctuation (~62 Mo)',
      'punct_downloading': 'Téléchargement du modèle de ponctuation...',
      'punct_installed_badge': 'Modèle installé',
    }
  };

  String getCurrentLanguageCode() {
    final userLang = config?['gui_language'] ?? 'auto';
    if (userLang == 'auto') {
      // "it_IT.UTF-8" on Linux, "it-IT" on Windows
      final systemLocale =
          Platform.localeName.split(RegExp('[_-]')).first.toLowerCase();
      if (translations.containsKey(systemLocale)) {
        return systemLocale;
      }
      return 'en';
    }
    if (translations.containsKey(userLang)) {
      return userLang;
    }
    return 'en';
  }

  String t(String key) {
    final lang = getCurrentLanguageCode();
    return translations[lang]?[key] ?? translations['en']?[key] ?? key;
  }

  @override
  void initState() {
    super.initState();
    apiClient = createUdsClient();
    WidgetsBinding.instance.addObserver(this);
    _initTray();
    _initTaskbarThemeWatcher();
    _fetchData();
    _downloadWatchTimer = Timer.periodic(
        const Duration(seconds: 2), (_) => _adoptRunningDownload());
  }

  /// Follows a download started elsewhere (by a reading): progress bar and the
  /// final message then work as for a download started from here.
  Future<void> _adoptRunningDownload() async {
    if (isDownloading || config == null) return;
    try {
      final res =
          await apiClient.get(Uri.parse('http://localhost/download_status'));
      if (!mounted || isDownloading || res.statusCode != 200) return;
      final data = jsonDecode(res.body);
      if (data['status'] != 'downloading') return;
      setState(() {
        isDownloading = true;
        downloadStatus = 'downloading';
        downloadError = null;
        downloadEngine = data['engine'] as String?;
        downloadModelId = data['model_id'] as String?;
        downloadProgress = (data['progress'] as num? ?? 0).toDouble() / 100.0;
      });
      _pollDownloadStatus();
    } catch (_) {
      // Backend not reachable right now: try again at the next tick
    }
  }

  /// Re-reads whether the selected model is installed and the downloaded
  /// models: they change behind the window's back (a reading downloads its
  /// voice, `select-to-speech --download`).
  Future<void> _refreshModelState() async {
    if (config == null || isDownloading) return;
    final selectedModel =
        config!['voice']?['model'] ?? 'kokoro-multi-lang-v1_0';
    try {
      final res = await apiClient.get(Uri.parse(
          'http://localhost/model_installed?model_id=$selectedModel'));
      if (!mounted || res.statusCode != 200) return;
      final installed = jsonDecode(res.body)['installed'] ?? true;
      if (installed != isModelInstalled) {
        setState(() => isModelInstalled = installed);
      }
    } catch (e) {
      debugPrint('Error reading the model state: $e');
    }
    await _refreshVoices();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    super.didChangeAppLifecycleState(state);
    // The window is shown again (from the tray or `--settings`)
    if (state == AppLifecycleState.resumed) _refreshModelState();
  }

  /// Tray icon asset: white on a dark panel, black on a light one.
  ///
  /// A 128 px PNG rendered from the matching SVG: on Linux the icon is sent to
  /// the panel as a StatusNotifierItem pixmap and the panel scales it.
  String _trayIconAsset() {
    // GNOME's top bar is dark whatever the theme of the applications.
    if (Platform.isLinux && _isGnomeDesktop()) {
      return 'images/select_to_speech_tray_icon_light.png';
    }
    // Windows has a theme for the taskbar apart from the one of the
    // applications, which is what the platform brightness reports.
    final dark = _taskbarUsesLightTheme != null
        ? !_taskbarUsesLightTheme!
        : WidgetsBinding.instance.platformDispatcher.platformBrightness ==
            Brightness.dark;
    return dark
        ? 'images/select_to_speech_tray_icon_light.png'
        : 'images/select_to_speech_tray_icon_dark.png';
  }

  @override
  void didChangePlatformBrightness() {
    super.didChangePlatformBrightness();
    _applyTrayIcon();
  }

  /// Windows: follows the theme of the taskbar, as reported by the runner
  /// (`windows/runner/flutter_window.cpp`).
  void _initTaskbarThemeWatcher() {
    if (!Platform.isWindows) return;
    _systemChannel.setMethodCallHandler((call) async {
      if (call.method == 'taskbarThemeChanged') await _readTaskbarTheme();
    });
    unawaited(_readTaskbarTheme());
  }

  Future<void> _readTaskbarTheme() async {
    try {
      _taskbarUsesLightTheme =
          await _systemChannel.invokeMethod<bool>('taskbarUsesLightTheme');
      _applyTrayIcon();
    } catch (_) {
      // No runner channel (widget tests): keep following the platform brightness
    }
  }

  void _applyTrayIcon() {
    try {
      _trayIcon?.icon = tray.ImageAsset.fromAsset(_trayIconAsset());
    } catch (_) {}
  }

  void _initTray() {
    try {
      final icon = tray.TrayIcon.create();
      final menu = tray.Menu.create();
      final settingsItem = tray.MenuItem.createWithLabelAndType(
          t('settings'), tray.MenuItemType.normal);
      final quitItem = tray.MenuItem.createWithLabelAndType(
          t('quit'), tray.MenuItemType.normal);
      if (icon == null ||
          menu == null ||
          settingsItem == null ||
          quitItem == null) {
        return;
      }
      settingsItem.addListener((event) {
        if (event is tray.MenuItemClickedEvent) _openSettingsWindow();
      });
      quitItem.addListener((event) {
        if (event is tray.MenuItemClickedEvent) _quit();
      });
      menu.addItem(settingsItem);
      menu.addSeparator();
      menu.addItem(quitItem);

      // KDE reports a left click as TrayIconClickedEvent; GNOME's AppIndicator
      // extension opens the menu on a single click and reports a double click.
      icon.addListener((event) {
        if (event is tray.TrayIconClickedEvent ||
            event is tray.TrayIconDoubleClickedEvent) {
          _openSettingsWindow();
        }
      });
      icon.setTooltip('Select to Speech');
      icon.setContextMenu(menu);
      icon.setContextMenuTrigger(tray.ContextMenuTrigger.rightClicked);

      _trayIcon = icon;
      _trayMenu = menu;
      _traySettingsItem = settingsItem;
      _trayQuitItem = quitItem;
      _applyTrayIcon();
      icon.setVisible(true);
    } catch (_) {
      // Ignore tray initialization errors in headless / widget test environments
    }
  }

  /// Re-labels the tray menu after a GUI language change.
  void _updateTrayMenu() {
    try {
      _traySettingsItem?.label = t('settings');
      _trayQuitItem?.label = t('quit');
    } catch (_) {}
  }

  /// Opens the settings window. A double click on KDE arrives as a click
  /// followed by a double click, so a second request within a second is ignored.
  void _openSettingsWindow() {
    final now = DateTime.now();
    if (_lastSettingsOpen != null &&
        now.difference(_lastSettingsOpen!) < const Duration(seconds: 1)) {
      return;
    }
    _lastSettingsOpen = now;
    Process.run(Platform.resolvedExecutable, []);
  }

  Future<void> _quit() async {
    _shuttingDown = true;
    if (Platform.isWindows) {
      // Killing a process on Windows gives it no chance to clean up (shortcuts,
      // lowered volumes), so the backend is asked to stop and given time to do
      // it. It is stopped even when this GUI did not start it: without the
      // tray icon there would be no way left to close it.
      try {
        await apiClient
            .post(Uri.parse('http://localhost/shutdown'))
            .timeout(const Duration(seconds: 2));
      } catch (_) {}
      final backend = pythonBackend;
      if (backend != null) {
        try {
          await backend.exitCode.timeout(const Duration(seconds: 5));
        } on TimeoutException {
          backend.kill();
        }
      }
      // Otherwise the icon stays in the notification area until the pointer
      // moves over it.
      try {
        _trayIcon?.setVisible(false);
      } catch (_) {}
      exit(0);
    }
    try {
      await apiClient
          .post(Uri.parse('http://localhost/stop'))
          .timeout(const Duration(seconds: 2));
    } catch (_) {}
    pythonBackend?.kill();
    await Future.delayed(const Duration(milliseconds: 500));
    exit(0);
  }

  Uri _voicesUri(Map<String, dynamic>? voice) {
    final engine = voice?['engine'] ?? 'kokoro';
    final precision = voice?['piper_precision'] ?? 'int8';
    return Uri.parse(
        'http://localhost/voices?engine=$engine&precision=$precision');
  }

  Map<String, List<Map<String, dynamic>>> _decodeVoices(String body) {
    final Map<String, dynamic> voicesMap = jsonDecode(body);
    return voicesMap.map((lang, list) => MapEntry(
        lang,
        (list as List)
            .map((v) => Map<String, dynamic>.from(v as Map))
            .toList()));
  }

  List<Map<String, dynamic>> _decodeModelList(String body) {
    return (jsonDecode(body) as List)
        .map((m) => Map<String, dynamic>.from(m as Map))
        .toList();
  }

  /// Re-reads the voices of the active engine and the downloaded models.
  Future<void> _refreshVoices() async {
    if (config == null) return;
    try {
      final voicesRes = await apiClient.get(_voicesUri(config!['voice']));
      final installedRes =
          await apiClient.get(Uri.parse('http://localhost/installed_models'));
      if (!mounted) return;
      setState(() {
        if (voicesRes.statusCode == 200) {
          availableVoices = _decodeVoices(voicesRes.body);
        }
        if (installedRes.statusCode == 200) {
          installedModels = _decodeModelList(installedRes.body);
        }
      });
    } catch (e) {
      debugPrint('Error refreshing voices: $e');
    }
  }

  /// Downloads a Kokoro model (default: the selected one) or a Piper voice.
  Future<void> _startDownload(
      {String engine = 'kokoro', String? modelId}) async {
    final targetId = modelId ??
        (config?['voice']?['model'] ?? 'kokoro-multi-lang-v1_0') as String;
    setState(() {
      isDownloading = true;
      downloadProgress = 0.0;
      downloadStatus = 'downloading';
      downloadError = null;
      downloadEngine = engine;
      downloadModelId = targetId;
    });

    try {
      final precision = config?['voice']?['piper_precision'] ?? 'int8';
      final res = await apiClient.post(Uri.parse(
          'http://localhost/download_model?model_id=${Uri.encodeQueryComponent(targetId)}'
          '&engine=$engine&precision=$precision&force=true'));
      if (res.statusCode == 200 &&
          jsonDecode(res.body)['status'] == 'started') {
        _pollDownloadStatus();
      } else {
        setState(() {
          isDownloading = false;
          downloadStatus = 'failed';
          downloadError = 'Failed to start download';
        });
      }
    } catch (e) {
      setState(() {
        isDownloading = false;
        downloadStatus = 'failed';
        downloadError = e.toString();
      });
    }
  }

  Future<void> _deleteInstalledModel(Map<String, dynamic> model) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(t('delete_model_title')),
        content: Text(t('delete_model_body')
            .replaceAll('{name}', _installedModelTitle(model))),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(t('cancel')),
          ),
          FilledButton(
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(t('delete')),
          ),
        ],
      ),
    );
    if (confirmed != true) return;
    try {
      final precision = model['precision'];
      final res = await apiClient.delete(Uri.parse(
          'http://localhost/installed_models?engine=${model['engine']}'
          '&model_id=${Uri.encodeQueryComponent(model['id'])}'
          '${precision != null ? '&precision=$precision' : ''}'));
      if (res.statusCode != 200) {
        debugPrint('Error deleting model: HTTP ${res.statusCode} ${res.body}');
      }
      if (model['engine'] == 'kokoro' &&
          model['id'] == config?['voice']?['model']) {
        setState(() => isModelInstalled = false);
      }
    } catch (e) {
      debugPrint('Error deleting model: $e');
    }
    await _refreshVoices();
  }

  void _pollDownloadStatus() async {
    while (isDownloading) {
      await Future.delayed(const Duration(milliseconds: 800));
      if (!mounted) return;
      try {
        final res =
            await apiClient.get(Uri.parse('http://localhost/download_status'));
        if (!mounted) return;
        if (res.statusCode == 200) {
          final data = jsonDecode(res.body);
          final cs = Theme.of(context).colorScheme;
          setState(() {
            downloadStatus = data['status'];
            downloadProgress = (data['progress'] as num).toDouble() / 100.0;
            if (downloadStatus == 'success') {
              isDownloading = false;
              if (downloadEngine == 'kokoro' &&
                  downloadModelId == config?['voice']?['model']) {
                isModelInstalled = true;
              }
              _refreshVoices();
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text(t('download_success'),
                      style: TextStyle(color: cs.onPrimaryContainer)),
                  backgroundColor: cs.primaryContainer,
                ),
              );
            } else if (downloadStatus == 'failed') {
              isDownloading = false;
              downloadError = data['error'];
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text('${t('download_failed')}: ${data['error']}',
                      style: TextStyle(color: cs.onErrorContainer)),
                  backgroundColor: cs.errorContainer,
                ),
              );
            } else if (downloadStatus == 'idle') {
              // The backend was restarted during the download: it is gone
              isDownloading = false;
            }
          });
          if (downloadStatus == 'idle') _refreshModelState();
        }
      } catch (e) {
        // Ignore network errors during polling
      }
    }
  }

  Future<void> _startPunctDownload() async {
    setState(() {
      isPunctDownloading = true;
      punctDownloadProgress = 0.0;
      punctDownloadStatus = 'downloading';
    });

    try {
      final res = await apiClient
          .post(Uri.parse('http://localhost/download_punctuation'));
      if (res.statusCode == 200) {
        _pollPunctDownloadStatus();
      } else {
        setState(() {
          isPunctDownloading = false;
          punctDownloadStatus = 'failed';
        });
      }
    } catch (e) {
      setState(() {
        isPunctDownloading = false;
        punctDownloadStatus = 'failed';
      });
    }
  }

  void _pollPunctDownloadStatus() async {
    while (isPunctDownloading) {
      await Future.delayed(const Duration(milliseconds: 800));
      if (!mounted) return;
      try {
        final res = await apiClient
            .get(Uri.parse('http://localhost/punctuation_status'));
        if (!mounted) return;
        if (res.statusCode == 200) {
          final data = jsonDecode(res.body);
          final cs = Theme.of(context).colorScheme;
          setState(() {
            punctDownloadStatus = data['download_status'] ?? 'idle';
            punctDownloadProgress =
                ((data['download_progress'] ?? 0) as num).toDouble() / 100.0;
            if (punctDownloadStatus == 'success' || data['installed'] == true) {
              isPunctDownloading = false;
              isPunctInstalled = true;
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text(t('download_success'),
                      style: TextStyle(color: cs.onPrimaryContainer)),
                  backgroundColor: cs.primaryContainer,
                ),
              );
            } else if (punctDownloadStatus == 'failed') {
              isPunctDownloading = false;
              ScaffoldMessenger.of(context).showSnackBar(
                SnackBar(
                  content: Text(
                      '${t('download_failed')}: ${data['download_error']}',
                      style: TextStyle(color: cs.onErrorContainer)),
                  backgroundColor: cs.errorContainer,
                ),
              );
            }
          });
        }
      } catch (_) {}
    }
  }

  Future<void> _fetchData() async {
    setState(() => isLoading = true);
    int retries = 20;
    while (retries > 0) {
      if (!mounted) return;
      try {
        final configRes =
            await apiClient.get(Uri.parse('http://localhost/config'));
        final devicesRes =
            await apiClient.get(Uri.parse('http://localhost/audio_devices'));
        final ocrStatusRes =
            await apiClient.get(Uri.parse('http://localhost/ocr_status'));
        final availableModelsRes =
            await apiClient.get(Uri.parse('http://localhost/available_models'));
        final hardwareRes =
            await apiClient.get(Uri.parse('http://localhost/hardware'));
        final punctRes = await apiClient
            .get(Uri.parse('http://localhost/punctuation_status'));

        if (configRes.statusCode == 200) {
          final decodedConfig = jsonDecode(configRes.body);
          final selectedModel =
              decodedConfig['voice']?['model'] ?? 'kokoro-multi-lang-v1_0';
          final modelInstRes = await apiClient.get(Uri.parse(
              'http://localhost/model_installed?model_id=$selectedModel'));
          final voicesRes = await apiClient
              .get(_voicesUri(decodedConfig['voice'] as Map<String, dynamic>?));
          final installedRes = await apiClient
              .get(Uri.parse('http://localhost/installed_models'));

          if (!mounted) return;
          setState(() {
            config = decodedConfig;
            config!['theme_mode'] ??= 'system';
            config!['text_normalization'] ??= true;
            config!['neural_punctuation'] ??= false;
            config!['ocr'] ??= {'language': 'ita+eng'};
            config!['voice'] ??= {};
            config!['voice']['model'] ??= 'kokoro-multi-lang-v1_0';
            config!['voice']['language'] ??= 'en';
            config!['voice']['num_threads'] ??= 0;
            config!['voice']['provider'] ??= 'cpu';
            config!['voice']['engine'] ??= 'kokoro';
            config!['voice']['piper_precision'] ??= 'int8';
            config!['voice']['language_models'] ??= <String, dynamic>{};
            config!['voice']['piper_language_models'] ??= <String, dynamic>{};
            config!['voice']
                ['supertonic_language_models'] ??= <String, dynamic>{};
            config!['voice']['supertonic_steps'] ??= 5;

            localeNotifier.value = Locale(getCurrentLanguageCode());
            final themeStr = config!['theme_mode'];
            if (themeStr == 'light') {
              themeModeNotifier.value = ThemeMode.light;
            } else if (themeStr == 'dark') {
              themeModeNotifier.value = ThemeMode.dark;
            } else {
              themeModeNotifier.value = ThemeMode.system;
            }
            if (devicesRes.statusCode == 200) {
              audioDevices = jsonDecode(devicesRes.body);
            }
            if (voicesRes.statusCode == 200) {
              availableVoices = _decodeVoices(voicesRes.body);
            }
            if (installedRes.statusCode == 200) {
              installedModels = _decodeModelList(installedRes.body);
            }
            if (ocrStatusRes.statusCode == 200) {
              final ocrStatus = jsonDecode(ocrStatusRes.body);
              ocrInstalled = ocrStatus['installed'] == true;
              ocrLanguages = List<String>.from(ocrStatus['languages'] ?? []);
            }
            if (availableModelsRes.statusCode == 200) {
              List<dynamic> modelsList = jsonDecode(availableModelsRes.body);
              availableModels =
                  modelsList.map((m) => m as Map<String, dynamic>).toList();
            }
            if (hardwareRes.statusCode == 200) {
              hardwareInfo = jsonDecode(hardwareRes.body);
            }
            if (punctRes.statusCode == 200) {
              final punctData = jsonDecode(punctRes.body);
              isPunctInstalled = punctData['installed'] ?? false;
            }
            if (modelInstRes.statusCode == 200) {
              final modelData = jsonDecode(modelInstRes.body);
              isModelInstalled = modelData['installed'] ?? true;
            }
            isLoading = false;
          });
          _updateTrayMenu();
          _refreshHotkeyErrors();
          return;
        }
      } catch (e) {
        retries--;
        await Future.delayed(const Duration(milliseconds: 500));
      }
    }
    if (mounted) {
      setState(() => isLoading = false);
    }
  }

  void _scheduleSave() {
    _saveTimer?.cancel();
    _saveTimer = Timer(const Duration(milliseconds: 500), () {
      _saveConfigSilent();
    });
  }

  Future<void> _saveConfigSilent() async {
    if (config == null) return;
    try {
      final response = await apiClient.post(
        Uri.parse('http://localhost/config'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode(config),
      );
      if (response.statusCode != 200) {
        debugPrint(
            'Error saving config: HTTP ${response.statusCode} - ${response.body}');
      }
    } catch (e) {
      debugPrint('Error saving config: $e');
    }
    // The backend has registered the shortcuts again by the time it answers
    await _refreshHotkeyErrors();
  }

  /// Asks the backend which shortcuts it could not register.
  Future<void> _refreshHotkeyErrors() async {
    try {
      final res = await apiClient.get(Uri.parse('http://localhost/status'));
      if (res.statusCode != 200 || !mounted) return;
      final body = jsonDecode(res.body);
      final errors = body['hotkey_errors'];
      final desktop = body['desktop_shortcuts'];
      final desktopMap =
          desktop is Map ? Map<String, dynamic>.from(desktop) : null;
      if (jsonEncode(desktopMap) != jsonEncode(desktopShortcuts)) {
        setState(() => desktopShortcuts = desktopMap);
      }
      final found = <String, String>{
        if (errors is Map)
          for (final entry in errors.entries)
            entry.key.toString(): entry.value.toString(),
      };
      if (found.toString() != hotkeyErrors.toString()) {
        setState(() => hotkeyErrors = found);
      }
    } catch (e) {
      debugPrint('Error reading the shortcut status: $e');
    }
  }

  void _updateNestedConfig(String section, String key, dynamic value) {
    setState(() {
      if (config != null && config![section] != null) {
        config![section][key] = value;
      }
    });
    _scheduleSave();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _downloadWatchTimer?.cancel();
    final hasPendingSave = _saveTimer?.isActive ?? false;
    _saveTimer?.cancel();
    if (hasPendingSave) _saveConfigSilent();
    try {
      _trayIcon?.dispose();
      _trayMenu?.dispose();
    } catch (_) {}
    super.dispose();
  }

  Widget _getSelectedTabWidget() {
    switch (_selectedIndex) {
      case 0:
        return KeyedSubtree(
            key: const ValueKey('tab_voice'), child: _buildVoiceTab());
      case 1:
        return KeyedSubtree(
            key: const ValueKey('tab_audio'), child: _buildAudioTab());
      case 2:
        return KeyedSubtree(
            key: const ValueKey('tab_ocr'), child: _buildOcrTab());
      case 3:
        return KeyedSubtree(
            key: const ValueKey('tab_shortcuts'), child: _buildKeyboardTab());
      case 4:
        return KeyedSubtree(
            key: const ValueKey('tab_general'), child: _buildGeneralTab());
      default:
        return KeyedSubtree(
            key: const ValueKey('tab_voice'), child: _buildVoiceTab());
    }
  }

  Widget _buildCenteredTab(Widget tabContent) {
    return LayoutBuilder(
      builder: (context, constraints) {
        return SingleChildScrollView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.symmetric(horizontal: 28.0, vertical: 32.0),
          child: ConstrainedBox(
            constraints: BoxConstraints(
              minHeight:
                  (constraints.maxHeight - 64).clamp(0.0, double.infinity),
            ),
            child: Align(
              alignment: Alignment.topCenter,
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 680),
                child: tabContent,
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildNavigationDrawer(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;

    return SizedBox(
      width: 280,
      child: NavigationDrawer(
        selectedIndex: _selectedIndex,
        onDestinationSelected: (int index) {
          if (_selectedIndex != index) {
            setState(() {
              _selectedIndex = index;
            });
            // Another program may have taken or released a shortcut meanwhile
            _refreshHotkeyErrors();
          }
        },
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(24, 24, 20, 20),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  t('app_title'),
                  style: textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                    color: cs.onSurface,
                  ),
                  overflow: TextOverflow.ellipsis,
                ),
                const SizedBox(height: 2),
                Text(
                  t('settings'),
                  style: textTheme.labelSmall?.copyWith(
                    color: cs.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 24.0),
            child: Divider(
                color: cs.outlineVariant.withValues(alpha: 0.5), height: 1),
          ),
          const SizedBox(height: 12),
          NavigationDrawerDestination(
            icon: const Icon(Icons.record_voice_over_outlined),
            selectedIcon: const Icon(Icons.record_voice_over_rounded),
            label: Text(t('tab_voice')),
          ),
          NavigationDrawerDestination(
            icon: const Icon(Icons.volume_up_outlined),
            selectedIcon: const Icon(Icons.volume_up_rounded),
            label: Text(t('tab_audio')),
          ),
          NavigationDrawerDestination(
            icon: const Icon(Icons.document_scanner_outlined),
            selectedIcon: const Icon(Icons.document_scanner_rounded),
            label: Text(t('tab_ocr')),
          ),
          NavigationDrawerDestination(
            icon: const Icon(Icons.keyboard_outlined),
            selectedIcon: const Icon(Icons.keyboard_rounded),
            label: Text(t('tab_shortcuts')),
          ),
          NavigationDrawerDestination(
            icon: const Icon(Icons.tune_outlined),
            selectedIcon: const Icon(Icons.tune_rounded),
            label: Text(t('tab_general')),
          ),
        ],
      ),
    );
  }

  Widget _buildNavigationRail(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return NavigationRail(
      backgroundColor: cs.surfaceContainerLow,
      selectedIndex: _selectedIndex,
      labelType: NavigationRailLabelType.all,
      onDestinationSelected: (int index) {
        if (_selectedIndex != index) {
          setState(() {
            _selectedIndex = index;
          });
          _refreshHotkeyErrors();
        }
      },
      leading: Padding(
        padding: const EdgeInsets.symmetric(vertical: 16.0),
        child: Container(
          width: 40,
          height: 40,
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(
            color: cs.primaryContainer,
            borderRadius: BorderRadius.circular(12),
          ),
          child: SvgPicture.asset(
            'images/select_to_speech_tray_icon.svg',
            colorFilter:
                ColorFilter.mode(cs.onPrimaryContainer, BlendMode.srcIn),
          ),
        ),
      ),
      destinations: [
        NavigationRailDestination(
          icon: const Icon(Icons.record_voice_over_outlined),
          selectedIcon: const Icon(Icons.record_voice_over_rounded),
          label: Text(t('tab_voice')),
        ),
        NavigationRailDestination(
          icon: const Icon(Icons.volume_up_outlined),
          selectedIcon: const Icon(Icons.volume_up_rounded),
          label: Text(t('tab_audio')),
        ),
        NavigationRailDestination(
          icon: const Icon(Icons.document_scanner_outlined),
          selectedIcon: const Icon(Icons.document_scanner_rounded),
          label: Text(t('tab_ocr')),
        ),
        NavigationRailDestination(
          icon: const Icon(Icons.keyboard_outlined),
          selectedIcon: const Icon(Icons.keyboard_rounded),
          label: Text(t('tab_shortcuts')),
        ),
        NavigationRailDestination(
          icon: const Icon(Icons.tune_outlined),
          selectedIcon: const Icon(Icons.tune_rounded),
          label: Text(t('tab_general')),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;

    if (isLoading) {
      return Scaffold(
        body: Center(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const CircularProgressIndicator(),
              const SizedBox(height: 16),
              Text(
                t('app_title'),
                style:
                    textTheme.titleMedium?.copyWith(color: cs.onSurfaceVariant),
              ),
            ],
          ),
        ),
      );
    }

    if (config == null) {
      return Scaffold(
        body: Center(
          child: Card(
            margin: const EdgeInsets.all(24),
            child: Padding(
              padding: const EdgeInsets.all(32.0),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(
                    padding: const EdgeInsets.all(16),
                    decoration: BoxDecoration(
                      color: cs.errorContainer,
                      shape: BoxShape.circle,
                    ),
                    child: Icon(Icons.error_outline_rounded,
                        size: 40, color: cs.onErrorContainer),
                  ),
                  const SizedBox(height: 20),
                  Text(
                    t('failed_connect'),
                    style: textTheme.titleLarge
                        ?.copyWith(fontWeight: FontWeight.bold),
                  ),
                  const SizedBox(height: 20),
                  FilledButton.icon(
                    onPressed: _fetchData,
                    icon: const Icon(Icons.refresh_rounded),
                    label: Text(t('retry')),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    return Scaffold(
      backgroundColor: cs.surface,
      body: LayoutBuilder(
        builder: (context, constraints) {
          final bool useWideDrawer = constraints.maxWidth >= 740;
          return Row(
            children: [
              if (useWideDrawer)
                _buildNavigationDrawer(context)
              else
                _buildNavigationRail(context),
              VerticalDivider(
                width: 1,
                thickness: 1,
                color: cs.outlineVariant.withValues(alpha: 0.4),
              ),
              Expanded(
                child: AnimatedSwitcher(
                  duration: const Duration(milliseconds: 280),
                  switchInCurve: Curves.easeOutCubic,
                  switchOutCurve: Curves.easeInCubic,
                  transitionBuilder:
                      (Widget child, Animation<double> animation) {
                    final offsetAnimation = Tween<Offset>(
                      begin: const Offset(0.0, 0.025),
                      end: Offset.zero,
                    ).animate(CurvedAnimation(
                        parent: animation, curve: Curves.easeOutCubic));
                    return FadeTransition(
                      opacity: animation,
                      child: SlideTransition(
                        position: offsetAnimation,
                        child: child,
                      ),
                    );
                  },
                  child: _buildCenteredTab(_getSelectedTabWidget()),
                ),
              ),
            ],
          );
        },
      ),
    );
  }

  Widget _buildM3Card({
    required String title,
    required IconData icon,
    required List<Widget> children,
    int staggerIndex = 0,
  }) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;

    return _StaggeredEntrance(
      delay: Duration(milliseconds: staggerIndex * 70),
      child: Padding(
        padding: const EdgeInsets.only(bottom: 20.0),
        child: Card(
          // Every text of the card is a node of its own: without this they
          // would all be joined into the card's node, read as one long label.
          child: Semantics(
            container: true,
            explicitChildNodes: true,
            child: Padding(
              padding: const EdgeInsets.all(24.0),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(icon, size: 26, color: cs.primary),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Semantics(
                          header: true,
                          child: Text(
                            title,
                            style: textTheme.titleLarge?.copyWith(
                              fontWeight: FontWeight.w700,
                              color: cs.onSurface,
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 24),
                  ...children,
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildFieldLabel(String label) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8.0),
      child: Text(
        label,
        style: textTheme.labelLarge?.copyWith(
          color: cs.onSurfaceVariant,
          fontWeight: FontWeight.w600,
        ),
      ),
    );
  }

  /// A field label above its control. The label is the control's accessible
  /// name, so a screen reader says "label, value" on the control instead of
  /// reading the label as a separate line.
  Widget _labeledField(String label, Widget control) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ExcludeSemantics(child: _buildFieldLabel(label)),
        Semantics(label: label, child: control),
      ],
    );
  }

  /// A field label above a group of buttons (segments, chips): the label names
  /// the group, each button keeps its own name.
  Widget _labeledGroup(String label, Widget group) {
    return Semantics(
      container: true,
      explicitChildNodes: true,
      label: label,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          ExcludeSemantics(child: _buildFieldLabel(label)),
          group,
        ],
      ),
    );
  }

  /// Turns a Kokoro voice id (e.g. `af_nova`) into a friendly name
  /// (`Nova (American)`). Only English voices get the accent suffix.
  String _voiceDisplayName(String id) {
    final idx = id.indexOf('_');
    if (idx < 0) return id;
    final prefix = id.substring(0, idx);
    final raw = id.substring(idx + 1);
    final name = raw.isEmpty ? id : raw[0].toUpperCase() + raw.substring(1);
    if (prefix.startsWith('a')) return '$name (American)';
    if (prefix.startsWith('b')) return '$name (British)';
    return name;
  }

  /// "F1" → "Female voice 1": the ten Supertonic voices have no names.
  String _supertonicVoiceName(String id) {
    final number = id.length > 1 ? id.substring(1) : '';
    if (id.startsWith('F')) return t('voice_female').replaceAll('{n}', number);
    if (id.startsWith('M')) return t('voice_male').replaceAll('{n}', number);
    return id;
  }

  /// The Supertonic model is on disk (one model, listed with the downloads).
  bool get _supertonicInstalled =>
      installedModels.any((m) => m['engine'] == 'supertonic');

  String get _activeEngine =>
      (config?['voice']?['engine'] ?? 'kokoro') as String;

  /// Config key of the active engine's language → voice map.
  String get _languageModelsKey => switch (_activeEngine) {
        'piper' => 'piper_language_models',
        'supertonic' => 'supertonic_language_models',
        'windows' => 'windows_language_models',
        _ => 'language_models',
      };

  Map<String, dynamic> get _activeLanguageModels {
    final voice = config!['voice'] as Map<String, dynamic>;
    voice[_languageModelsKey] ??= <String, dynamic>{};
    return voice[_languageModelsKey] as Map<String, dynamic>;
  }

  String _langName(String code) => languageName(code, getCurrentLanguageCode());

  /// Languages the active engine has voices for, sorted by localized name.
  List<String> _engineLanguages() {
    final codes = availableVoices.keys.toList();
    codes.sort((a, b) => _langName(a).compareTo(_langName(b)));
    return codes;
  }

  String _formatBytes(num? bytes) {
    if (bytes == null || bytes <= 0) return '';
    const mb = 1024 * 1024;
    if (bytes >= 1024 * mb) {
      return '${(bytes / (1024 * mb)).toStringAsFixed(1)} GB';
    }
    return '${(bytes / mb).round()} MB';
  }

  String _prettyVoiceName(String raw) => raw
      .split(RegExp(r'[_-]'))
      .where((w) => w.isNotEmpty)
      .map((w) => w[0].toUpperCase() + w.substring(1))
      .join(' ');

  String _qualityLabel(String? quality) =>
      quality == null ? '' : t('quality_$quality');

  /// Piper voice name with the English accent, as for Kokoro: `Amy (American)`.
  String _piperVoiceName(Map<String, dynamic> v) {
    final name = _prettyVoiceName(v['name'] ?? v['id']);
    switch (v['locale']) {
      case 'en_US':
        return '$name (American)';
      case 'en_GB':
        return '$name (British)';
    }
    return name;
  }

  /// Dropdown labels for a language's Piper voices: `Paola · 21 MB`. Voices that
  /// would read the same also show what tells them apart: the quality and/or the
  /// locale (e.g. `Dii · pt_BR · 20 MB` and `Dii · pt_PT · 20 MB`).
  Map<String, String> _piperVoiceLabels(List<Map<String, dynamic>> voices) {
    String join(List<String> parts) =>
        parts.where((p) => p.isNotEmpty).join(' · ');
    String base(Map<String, dynamic> v) =>
        join([_piperVoiceName(v), _formatBytes(v['size_bytes'])]);

    final groups = <String, List<Map<String, dynamic>>>{};
    for (final v in voices) {
      groups.putIfAbsent(base(v), () => []).add(v);
    }

    final labels = <String, String>{};
    for (final group in groups.values) {
      final showQuality = group.map((v) => v['quality']).toSet().length > 1;
      final showLocale = group.map((v) => v['locale']).toSet().length > 1;
      for (final v in group) {
        labels[v['id'] as String] = group.length == 1
            ? base(v)
            : join([
                _piperVoiceName(v),
                if (showQuality) _qualityLabel(v['quality']),
                if (showLocale) (v['locale'] ?? '') as String,
                _formatBytes(v['size_bytes']),
              ]);
      }
    }
    return labels;
  }

  Future<void> _setEngine(String engine) async {
    if (engine == _activeEngine) return;
    setState(() {
      config!['voice']['engine'] = engine;
      availableVoices = {};
      voicesLoading = true;
    });
    _scheduleSave();
    await _refreshVoices();
    if (!mounted) return;
    setState(() => voicesLoading = false);
    // Keep the default language valid for the new engine
    final langs = _engineLanguages();
    if (langs.isNotEmpty && !langs.contains(config!['voice']['language'])) {
      _updateNestedConfig(
          'voice', 'language', langs.contains('en') ? 'en' : langs.first);
    }
  }

  Future<void> _setPiperPrecision(String precision) async {
    if (precision == config!['voice']['piper_precision']) return;
    setState(() => config!['voice']['piper_precision'] = precision);
    _scheduleSave();
    await _refreshVoices();
  }

  void _setLanguageVoice(String langCode, String ref) {
    setState(() => _activeLanguageModels[langCode] = ref);
    _scheduleSave();
  }

  Widget _buildDownloadProgress() {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const SizedBox(height: 14),
        ClipRRect(
          borderRadius: BorderRadius.circular(8),
          child: LinearProgressIndicator(
            minHeight: 8,
            value: downloadProgress > 0 ? downloadProgress : null,
          ),
        ),
        const SizedBox(height: 6),
        // Announced by screen readers when it changes
        Semantics(
          liveRegion: true,
          child: Text(
            downloadProgress > 0
                ? '${t('downloading')} ${(downloadProgress * 100).toInt()}%'
                : t('preparing_download'),
            style: textTheme.bodySmall?.copyWith(color: cs.onSurfaceVariant),
          ),
        ),
      ],
    );
  }

  Widget _buildDownloadError() {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    return Padding(
      padding: const EdgeInsets.only(top: 10),
      child: Semantics(
        container: true,
        liveRegion: true,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          decoration: BoxDecoration(
            color: cs.errorContainer,
            borderRadius: BorderRadius.circular(10),
          ),
          child: Row(
            children: [
              Icon(Icons.error_outline_rounded,
                  size: 18, color: cs.onErrorContainer),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  '${t('error')}: $downloadError',
                  style:
                      textTheme.bodySmall?.copyWith(color: cs.onErrorContainer),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildKokoroVoiceDropdown(String langCode) {
    final voices = (availableVoices[langCode] ?? [])
        .map((v) => v['id'] as String)
        .toList();
    final currentVal = (_activeLanguageModels[langCode] ?? '') as String;
    if (currentVal != '' && !voices.contains(currentVal)) {
      voices.add(currentVal);
    }

    return DropdownButtonFormField<String>(
      key: ValueKey('kokoro_voice_${langCode}_$currentVal'),
      initialValue: currentVal,
      isExpanded: true,
      borderRadius: BorderRadius.circular(14),
      items: [
        DropdownMenuItem(value: '', child: Text(t('none_disabled'))),
        ...voices.map((v) => DropdownMenuItem(
            value: v,
            child: Text(_activeEngine == 'supertonic'
                ? _supertonicVoiceName(v)
                : _voiceDisplayName(v)))),
      ],
      onChanged: (val) {
        if (val != null) _setLanguageVoice(langCode, val);
      },
    );
  }

  /// Voices installed in Windows for a language. There is no "disabled" entry:
  /// a language without a configured voice is read by its first voice.
  Widget _buildWindowsVoiceDropdown(String langCode) {
    final voices = availableVoices[langCode] ?? [];
    final ids = voices.map((v) => v['id'] as String).toList();
    final configured = (_activeLanguageModels[langCode] ?? '') as String;
    final currentVal = ids.contains(configured)
        ? configured
        : (ids.isNotEmpty ? ids.first : null);

    return DropdownButtonFormField<String>(
      key: ValueKey('windows_voice_${langCode}_$currentVal'),
      initialValue: currentVal,
      isExpanded: true,
      borderRadius: BorderRadius.circular(14),
      items: voices
          .map((v) => DropdownMenuItem(
              value: v['id'] as String,
              child: Text((v['name'] ?? v['id']) as String)))
          .toList(),
      onChanged: (val) {
        if (val != null) _setLanguageVoice(langCode, val);
      },
    );
  }

  Widget _buildWindowsVoicesHint() {
    return Align(
      alignment: Alignment.centerLeft,
      child: OutlinedButton(
        // The "Speech" page of the Windows settings, where voices are added
        onPressed: () => Process.run('explorer.exe', ['ms-settings:speech']),
        child: Text(t('windows_add_voices')),
      ),
    );
  }

  /// [label] is the accessible name of the voice menu, whose visible label is
  /// drawn by the caller.
  Widget _buildPiperVoicePicker(String langCode, String label) {
    final voices = availableVoices[langCode] ?? [];
    final ref = (_activeLanguageModels[langCode] ?? '') as String;
    final hashIdx = ref.indexOf('#');
    final key = hashIdx >= 0 ? ref.substring(0, hashIdx) : ref;
    final speakerId =
        hashIdx >= 0 ? int.tryParse(ref.substring(hashIdx + 1)) ?? 0 : 0;

    Map<String, dynamic>? selected;
    for (final v in voices) {
      if (v['id'] == key) selected = v;
    }
    final speakers =
        List<String>.from(selected?['speakers'] as List? ?? const []);
    final installed = selected?['installed'] == true;
    final downloadingThis =
        isDownloading && downloadEngine == 'piper' && downloadModelId == key;
    final labels = _piperVoiceLabels(voices);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Semantics(
          label: label,
          child: DropdownButtonFormField<String>(
            key: ValueKey('piper_voice_${langCode}_$key'),
            initialValue: selected != null ? key : '',
            isExpanded: true,
            borderRadius: BorderRadius.circular(14),
            items: [
              DropdownMenuItem(value: '', child: Text(t('none_disabled'))),
              ...voices.map((v) => DropdownMenuItem(
                  value: v['id'] as String,
                  child: Text(labels[v['id']] ?? v['id'],
                      overflow: TextOverflow.ellipsis))),
            ],
            onChanged: (val) {
              if (val != null) _setLanguageVoice(langCode, val);
            },
          ),
        ),
        if (speakers.length > 1) ...[
          const SizedBox(height: 12),
          _buildFieldLabel(
              t('speaker').replaceAll('{count}', speakers.length.toString())),
          DropdownMenu<int>(
            key: ValueKey('piper_speaker_${langCode}_$key'),
            initialSelection: speakerId < speakers.length ? speakerId : 0,
            expandedInsets: EdgeInsets.zero,
            enableFilter: speakers.length > 12,
            requestFocusOnTap: speakers.length > 12,
            menuHeight: 320,
            dropdownMenuEntries: [
              for (var i = 0; i < speakers.length; i++)
                DropdownMenuEntry<int>(
                    value: i, label: '${i + 1}. ${speakers[i]}'),
            ],
            onSelected: (sid) {
              if (sid != null) {
                _setLanguageVoice(langCode, sid == 0 ? key : '$key#$sid');
              }
            },
          ),
        ],
        if (selected != null && !installed) ...[
          const SizedBox(height: 12),
          Align(
            alignment: Alignment.centerLeft,
            child: FilledButton.tonalIcon(
              onPressed: isDownloading
                  ? null
                  : () => _startDownload(engine: 'piper', modelId: key),
              icon: downloadingThis
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.download_rounded, size: 18),
              label: Text(downloadingThis
                  ? t('downloading')
                  : '${t('download')} (${_formatBytes(selected['size_bytes'])})'),
            ),
          ),
          if (downloadingThis) _buildDownloadProgress(),
          if (!isDownloading &&
              downloadError != null &&
              downloadEngine == 'piper' &&
              downloadModelId == key)
            _buildDownloadError(),
        ],
      ],
    );
  }

  Widget _buildNoVoicesNote(String text) {
    final theme = Theme.of(context);
    return Text(
      text,
      style: theme.textTheme.bodyMedium
          ?.copyWith(color: theme.colorScheme.onSurfaceVariant),
    );
  }

  Widget _buildLanguageVoiceDropdown(String langCode) {
    final label =
        t('voice_lang_template').replaceAll('{lang}', _langName(langCode));
    return Padding(
      padding: const EdgeInsets.only(bottom: 16.0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          ExcludeSemantics(child: _buildFieldLabel(label)),
          switch (_activeEngine) {
            'piper' => _buildPiperVoicePicker(langCode, label),
            'windows' => Semantics(
                label: label, child: _buildWindowsVoiceDropdown(langCode)),
            _ => Semantics(
                label: label, child: _buildKokoroVoiceDropdown(langCode)),
          },
        ],
      ),
    );
  }

  Widget _buildKokoroModelPicker() {
    final cs = Theme.of(context).colorScheme;
    final selectedModelId =
        config!['voice']['model'] ?? 'kokoro-multi-lang-v1_0';
    final kokoroDownloading = isDownloading && downloadEngine == 'kokoro';

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        ExcludeSemantics(child: _buildFieldLabel(t('voice_model'))),
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: Semantics(
                label: t('voice_model'),
                child: DropdownButtonFormField<String>(
                  initialValue:
                      availableModels.any((m) => m['id'] == selectedModelId)
                          ? selectedModelId
                          : (availableModels.isNotEmpty
                              ? availableModels.first['id']
                              : 'kokoro-multi-lang-v1_0'),
                  isExpanded: true,
                  borderRadius: BorderRadius.circular(14),
                  items: availableModels.isNotEmpty
                      ? availableModels.map((m) {
                          return DropdownMenuItem<String>(
                            value: m['id'],
                            child: Text(m['name'] ?? m['id'],
                                overflow: TextOverflow.ellipsis),
                          );
                        }).toList()
                      : const [
                          DropdownMenuItem(
                            value: 'kokoro-multi-lang-v1_0',
                            child: Text('Kokoro v1.0 (FP32, ~350 MB)'),
                          ),
                        ],
                  onChanged: (val) async {
                    if (val != null && val != config!['voice']['model']) {
                      setState(() {
                        config!['voice']['model'] = val;
                        for (var m in availableModels) {
                          if (m['id'] == val) {
                            isModelInstalled = m['installed'] ?? false;
                            break;
                          }
                        }
                      });
                      _scheduleSave();
                      try {
                        final res = await apiClient.get(Uri.parse(
                            'http://localhost/model_installed?model_id=$val'));
                        if (res.statusCode == 200 && mounted) {
                          setState(() {
                            isModelInstalled =
                                jsonDecode(res.body)['installed'] ?? false;
                          });
                        }
                      } catch (_) {}
                    }
                  },
                ),
              ),
            ),
            AnimatedSize(
              duration: const Duration(milliseconds: 250),
              curve: Curves.easeOutCubic,
              child: (!isModelInstalled || kokoroDownloading)
                  ? Padding(
                      padding: const EdgeInsets.only(left: 12.0),
                      child: FilledButton.icon(
                        onPressed:
                            isDownloading ? null : () => _startDownload(),
                        icon: kokoroDownloading
                            ? SizedBox(
                                width: 18,
                                height: 18,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                  color: cs.onSurface.withValues(alpha: 0.6),
                                ),
                              )
                            : const Icon(Icons.download_rounded, size: 18),
                        label: Text(kokoroDownloading
                            ? t('downloading')
                            : t('download')),
                      ),
                    )
                  : const SizedBox.shrink(),
            ),
          ],
        ),
        AnimatedSize(
          duration: const Duration(milliseconds: 250),
          curve: Curves.easeOutCubic,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (kokoroDownloading) _buildDownloadProgress(),
              if (!isDownloading &&
                  downloadError != null &&
                  downloadEngine == 'kokoro')
                _buildDownloadError(),
            ],
          ),
        ),
      ],
    );
  }

  /// The Supertonic model (one, downloaded here or at the first reading) and
  /// its quality: the number of synthesis steps.
  Widget _buildSupertonicModelPicker() {
    final textTheme = Theme.of(context).textTheme;
    final cs = Theme.of(context).colorScheme;
    final downloading = isDownloading && downloadEngine == 'supertonic';
    final steps = (config!['voice']['supertonic_steps'] ?? 5) as int;
    const presets = {3: 'fast', 5: 'balanced', 10: 'high'};
    final installed = installedModels
        .where((m) => m['engine'] == 'supertonic')
        .map((m) => m['name'] as String?)
        .firstOrNull;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildFieldLabel(t('supertonic_model')),
        Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: Text(installed ?? 'Supertonic 3 (INT8, ~129 MB)',
                  style: textTheme.bodyLarge),
            ),
            if (!_supertonicInstalled || downloading)
              FilledButton.icon(
                onPressed: isDownloading
                    ? null
                    : () => _startDownload(
                        engine: 'supertonic', modelId: 'supertonic-3-int8'),
                icon: downloading
                    ? SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: cs.onSurface.withValues(alpha: 0.6),
                        ),
                      )
                    : const Icon(Icons.download_rounded, size: 18),
                label: Text(downloading ? t('downloading') : t('download')),
              ),
          ],
        ),
        if (downloading) _buildDownloadProgress(),
        if (!isDownloading &&
            downloadError != null &&
            downloadEngine == 'supertonic')
          _buildDownloadError(),
        const SizedBox(height: 20),
        _labeledField(
          t('supertonic_quality'),
          DropdownButtonFormField<int>(
            key: ValueKey('supertonic_steps_$steps'),
            initialValue: steps,
            isExpanded: true,
            borderRadius: BorderRadius.circular(14),
            items: [
              for (final entry in presets.entries)
                DropdownMenuItem(
                    value: entry.key,
                    child: Text(t('supertonic_steps_${entry.value}'))),
              // A value set by hand in the configuration file
              if (!presets.containsKey(steps))
                DropdownMenuItem(
                    value: steps,
                    child: Text(t('supertonic_steps_custom')
                        .replaceAll('{n}', '$steps'))),
            ],
            onChanged: (val) {
              if (val != null) {
                _updateNestedConfig('voice', 'supertonic_steps', val);
              }
            },
          ),
        ),
        const SizedBox(height: 6),
        Text(
          t('supertonic_quality_desc'),
          style: textTheme.bodySmall?.copyWith(color: cs.onSurfaceVariant),
        ),
      ],
    );
  }

  Widget _buildPiperPrecisionPicker() {
    final textTheme = Theme.of(context).textTheme;
    final cs = Theme.of(context).colorScheme;
    final precision = config!['voice']['piper_precision'] ?? 'int8';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _labeledField(
          t('piper_precision'),
          DropdownButtonFormField<String>(
            key: ValueKey('piper_precision_$precision'),
            initialValue: precision,
            isExpanded: true,
            borderRadius: BorderRadius.circular(14),
            items: [
              for (final p in const ['int8', 'fp16', 'fp32'])
                DropdownMenuItem(value: p, child: Text(p.toUpperCase())),
            ],
            onChanged: (val) {
              if (val != null) _setPiperPrecision(val);
            },
          ),
        ),
        const SizedBox(height: 6),
        Text(
          t('piper_precision_desc'),
          style: textTheme.bodySmall?.copyWith(color: cs.onSurfaceVariant),
        ),
        const SizedBox(height: 20),
        _buildSlider(
          label: t('piper_expressiveness'),
          section: 'voice',
          keyName: 'piper_expressiveness',
          min: 0.0,
          max: 2.0,
        ),
        Text(
          t('piper_expressiveness_desc'),
          style: textTheme.bodySmall?.copyWith(color: cs.onSurfaceVariant),
        ),
      ],
    );
  }

  String _installedModelTitle(Map<String, dynamic> m) {
    if (m['engine'] != 'piper') return m['name'] ?? m['id'];
    return _prettyVoiceName(m['name'] ?? m['id']);
  }

  String _installedModelSubtitle(Map<String, dynamic> m) {
    final parts = <String>[
      switch (m['engine']) {
        'piper' => 'Piper',
        'supertonic' => 'Supertonic',
        _ => 'Kokoro',
      },
      if (m['language'] != null) _langName(m['language']),
      if (m['engine'] == 'piper') m['id'],
      if (m['precision'] != null) (m['precision'] as String).toUpperCase(),
      _formatBytes(m['size_bytes']),
    ];
    return parts.where((p) => p.isNotEmpty).join(' · ');
  }

  Widget _buildInstalledModelsCard() {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final total = installedModels.fold<num>(
        0, (sum, m) => sum + ((m['size_bytes'] as num?) ?? 0));

    return _buildM3Card(
      title: t('downloaded_voices'),
      icon: Icons.folder_rounded,
      staggerIndex: 2,
      children: [
        if (installedModels.isEmpty)
          Text(t('no_downloaded_voices'),
              style: textTheme.bodyMedium?.copyWith(color: cs.onSurfaceVariant))
        else ...[
          Text(
            t('disk_usage').replaceAll('{size}', _formatBytes(total)),
            style: textTheme.bodyMedium?.copyWith(color: cs.onSurfaceVariant),
          ),
          const SizedBox(height: 8),
          for (final m in installedModels)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 8),
              child: Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Flexible(
                              child: Text(
                                _installedModelTitle(m),
                                style: textTheme.titleSmall
                                    ?.copyWith(color: cs.onSurface),
                                overflow: TextOverflow.ellipsis,
                              ),
                            ),
                            if (m['in_use'] == true) ...[
                              const SizedBox(width: 8),
                              Container(
                                padding: const EdgeInsets.symmetric(
                                    horizontal: 8, vertical: 2),
                                decoration: BoxDecoration(
                                  color: cs.secondaryContainer,
                                  borderRadius: BorderRadius.circular(8),
                                ),
                                child: Text(
                                  t('in_use'),
                                  style: textTheme.labelSmall?.copyWith(
                                      color: cs.onSecondaryContainer),
                                ),
                              ),
                            ],
                          ],
                        ),
                        const SizedBox(height: 2),
                        Text(
                          _installedModelSubtitle(m),
                          style: textTheme.bodySmall
                              ?.copyWith(color: cs.onSurfaceVariant),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 12),
                  TextButton(
                    onPressed: () => _deleteInstalledModel(m),
                    // "Delete Paola", not one more "Delete" among many
                    child: Text(t('delete'),
                        semanticsLabel:
                            '${t('delete')} ${_installedModelTitle(m)}'),
                  ),
                ],
              ),
            ),
        ],
      ],
    );
  }

  Widget _buildVoiceTab() {
    final engine = _activeEngine;
    final langs = _engineLanguages();
    final configuredDefault = config!['voice']['language'] as String?;
    final currentDefaultLang = langs.contains(configuredDefault)
        ? configuredDefault!
        : (langs.isNotEmpty ? langs.first : 'en');

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _buildM3Card(
          title: t('voice_config'),
          icon: Icons.graphic_eq_rounded,
          staggerIndex: 0,
          children: [
            _labeledGroup(
              t('tts_engine'),
              SizedBox(
                width: double.infinity,
                child: SegmentedButton<String>(
                  segments: [
                    // Voices installed in the system: offered only on Windows
                    if (Platform.isWindows)
                      const ButtonSegment<String>(
                          value: 'windows', label: Text('Windows')),
                    const ButtonSegment<String>(
                        value: 'kokoro', label: Text('Kokoro')),
                    const ButtonSegment<String>(
                        value: 'piper', label: Text('Piper')),
                    const ButtonSegment<String>(
                        value: 'supertonic', label: Text('Supertonic')),
                  ],
                  selected: {engine},
                  onSelectionChanged: (sel) => _setEngine(sel.first),
                ),
              ),
            ),
            const SizedBox(height: 6),
            Text(
              t(switch (engine) {
                'piper' => 'engine_piper_desc',
                'supertonic' => 'engine_supertonic_desc',
                'windows' => 'engine_windows_desc',
                _ => 'engine_kokoro_desc',
              }),
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                  color: Theme.of(context).colorScheme.onSurfaceVariant),
            ),
            const SizedBox(height: 20),
            switch (engine) {
              'piper' => _buildPiperPrecisionPicker(),
              'supertonic' => _buildSupertonicModelPicker(),
              'windows' => _buildWindowsVoicesHint(),
              _ => _buildKokoroModelPicker(),
            },
            const SizedBox(height: 20),
            _labeledField(
              t('default_language'),
              DropdownButtonFormField<String>(
                key: ValueKey('default_lang_${engine}_$currentDefaultLang'),
                initialValue: langs.contains(currentDefaultLang)
                    ? currentDefaultLang
                    : null,
                isExpanded: true,
                borderRadius: BorderRadius.circular(14),
                items: langs.map((code) {
                  return DropdownMenuItem(
                    value: code,
                    child: Text(_langName(code)),
                  );
                }).toList(),
                onChanged: (val) {
                  if (val != null) {
                    _updateNestedConfig('voice', 'language', val);
                  }
                },
              ),
            ),
          ],
        ),
        _buildM3Card(
          title: t('language_voices'),
          icon: Icons.translate_rounded,
          staggerIndex: 1,
          children: [
            // Kokoro's voices belong to its model: none to choose without it
            if (engine == 'kokoro' && !isModelInstalled)
              _buildNoVoicesNote(t('kokoro_voices_need_model'))
            else if (langs.isEmpty && engine == 'windows' && !voicesLoading)
              _buildNoVoicesNote(t('windows_no_voices'))
            else if (langs.isEmpty)
              const Center(child: CircularProgressIndicator())
            else
              ...langs.map(_buildLanguageVoiceDropdown),
          ],
        ),
        // Windows voices are not downloaded by the app: nothing to list
        if (engine != 'windows') _buildInstalledModelsCard(),
      ],
    );
  }

  Widget _buildAudioTab() {
    List<DropdownMenuItem<int?>> deviceItems = [
      DropdownMenuItem(value: null, child: Text(t('default_device'))),
    ];
    for (var dev in audioDevices) {
      deviceItems.add(
        DropdownMenuItem(
          value: dev['id'],
          child: Text('${dev['name']} (ID: ${dev['id']})',
              overflow: TextOverflow.ellipsis),
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _buildM3Card(
          title: t('audio_settings'),
          icon: Icons.speaker_group_rounded,
          staggerIndex: 0,
          children: [
            _labeledField(
              t('output_device'),
              DropdownButtonFormField<int?>(
                initialValue: config!['audio']['device_id'],
                isExpanded: true,
                borderRadius: BorderRadius.circular(14),
                items: deviceItems,
                onChanged: (val) =>
                    _updateNestedConfig('audio', 'device_id', val),
              ),
            ),
            const SizedBox(height: 28),
            _buildSlider(
              label: t('speed'),
              section: 'audio',
              keyName: 'speed',
              min: 0.5,
              max: 3.0,
            ),
            _buildSlider(
              label: t('pitch'),
              section: 'audio',
              keyName: 'pitch',
              min: 0.5,
              max: 2.0,
            ),
            _buildSlider(
              label: t('volume'),
              section: 'audio',
              keyName: 'volume',
              min: 0.0,
              max: 2.0,
            ),
            _buildSlider(
              label: t('sentence_pause'),
              section: 'audio',
              keyName: 'sentence_pause',
              min: 0.0,
              max: 2.0,
              defaultValue: 0.25,
              divisions: 40,
              format: (v) => '${v.toStringAsFixed(2)} s',
            ),
            _buildSlider(
              label: t('bass'),
              section: 'audio',
              keyName: 'bass',
              min: -12.0,
              max: 12.0,
              defaultValue: 0.0,
              divisions: 24,
              format: _formatDecibels,
            ),
            _buildSlider(
              label: t('treble'),
              section: 'audio',
              keyName: 'treble',
              min: -12.0,
              max: 12.0,
              defaultValue: 0.0,
              divisions: 24,
              format: _formatDecibels,
            ),
            const Divider(),
            _buildM3SwitchTile(
              title: t('normalize_volume'),
              subtitle: t('normalize_volume_desc'),
              value: config!['audio']['normalize_volume'] ?? true,
              onChanged: (val) =>
                  _updateNestedConfig('audio', 'normalize_volume', val),
            ),
            const Divider(),
            _buildM3SwitchTile(
              title: t('ducking'),
              subtitle: t('ducking_desc'),
              value: config!['audio']['ducking'] ?? true,
              onChanged: (val) => _updateNestedConfig('audio', 'ducking', val),
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildOcrTab() {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _buildM3Card(
          title: t('ocr_settings'),
          icon: Icons.document_scanner_rounded,
          staggerIndex: 0,
          children: [
            if (!ocrInstalled || ocrLanguages.isEmpty)
              Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: cs.errorContainer,
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Row(
                  children: [
                    Icon(Icons.warning_amber_rounded,
                        color: cs.onErrorContainer),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Text(
                        t(ocrInstalled
                            ? 'no_ocr_langs'
                            : Platform.isWindows
                                ? 'ocr_not_installed_windows'
                                : 'ocr_not_installed'),
                        style: textTheme.bodyMedium
                            ?.copyWith(color: cs.onErrorContainer),
                      ),
                    ),
                  ],
                ),
              )
            else
              _buildOcrLanguageMultiSelect(),
          ],
        ),
      ],
    );
  }

  Widget _buildOcrLanguageMultiSelect() {
    String currentVal = config!['ocr']['language'] ?? '';
    List<String> selectedLangs =
        currentVal.split('+').where((s) => s.isNotEmpty).toList();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _labeledGroup(
          t('ocr_language'),
          Wrap(
            spacing: 10.0,
            runSpacing: 10.0,
            children: ocrLanguages.map((lang) {
              final isSelected = selectedLangs.contains(lang);
              return FilterChip(
                label: Text(lang),
                selected: isSelected,
                showCheckmark: true,
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
                onSelected: (bool selected) {
                  setState(() {
                    if (selected) {
                      if (!selectedLangs.contains(lang)) {
                        selectedLangs.add(lang);
                      }
                    } else {
                      selectedLangs.remove(lang);
                    }
                    config!['ocr']['language'] = selectedLangs.join('+');
                  });
                  _scheduleSave();
                },
              );
            }).toList(),
          ),
        ),
      ],
    );
  }

  Widget _buildKeyboardTab() {
    final desktop = desktopShortcuts;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _buildM3Card(
          title: t('keyboard_shortcuts'),
          icon: Icons.keyboard_command_key_rounded,
          staggerIndex: 0,
          children: desktop != null
              ? _buildDesktopShortcuts(desktop)
              : [
                  _buildTextField(t('trigger_key'), 'keyboard', 'trigger_key'),
                  const SizedBox(height: 16),
                  _buildTextField(t('pause_key'), 'keyboard', 'pause_key'),
                  const SizedBox(height: 16),
                  _buildTextField(t('stop_key'), 'keyboard', 'stop_key'),
                  const SizedBox(height: 16),
                  _buildTextField(t('ocr_key'), 'keyboard', 'ocr_key'),
                  const SizedBox(height: 16),
                  _buildTextField(t('pointer_key'), 'keyboard', 'pointer_key'),
                ],
        ),
      ],
    );
  }

  /// GNOME/KDE on Wayland: the desktop holds the shortcuts and keeps its own
  /// keys, so they are shown read-only, with the way to its settings.
  List<Widget> _buildDesktopShortcuts(Map<String, dynamic> desktop) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final keys = desktop['keys'] is Map
        ? Map<String, dynamic>.from(desktop['keys'])
        : <String, dynamic>{};
    const rows = [
      ('trigger_key', 'play'),
      ('pause_key', 'pause'),
      ('stop_key', 'stop'),
      ('ocr_key', 'ocr'),
      ('pointer_key', 'pointer'),
    ];
    return [
      Text(
        t('desktop_shortcuts_info'),
        style: textTheme.bodyMedium?.copyWith(color: cs.onSurfaceVariant),
      ),
      const SizedBox(height: 16),
      for (final (key, action) in rows)
        if (keys.containsKey(action))
          Padding(
            padding: const EdgeInsets.only(bottom: 14),
            // Read as one line: "Play, Ctrl Alt S"
            child: MergeSemantics(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _buildFieldLabel(t(key)),
                  _KeycapRow(
                    labels: [
                      for (final label in (keys[action] as List? ?? const []))
                        label.toString(),
                    ],
                    emptyLabel: t('shortcut_not_set'),
                  ),
                  if (hotkeyErrors[action] != null &&
                      hotkeyErrors[action] != 'desktop_key')
                    Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Text(
                        _hotkeyErrorText(key)!,
                        style: textTheme.bodySmall?.copyWith(color: cs.error),
                      ),
                    ),
                ],
              ),
            ),
          ),
      const SizedBox(height: 4),
      if (desktop['configurable'] == true)
        Align(
          alignment: Alignment.centerLeft,
          child: FilledButton.tonalIcon(
            onPressed: _openSystemShortcuts,
            icon: const Icon(Icons.open_in_new_rounded),
            label: Text(t('open_system_shortcuts')),
          ),
        )
      else
        Text(
          t('desktop_shortcuts_where'),
          style: textTheme.bodySmall?.copyWith(color: cs.onSurfaceVariant),
        ),
    ];
  }

  Future<void> _openSystemShortcuts() async {
    try {
      final res = await apiClient
          .post(Uri.parse('http://localhost/configure_shortcuts'));
      if (res.statusCode == 200 || !mounted) return;
    } catch (e) {
      debugPrint('Error opening the system shortcuts: $e');
      if (!mounted) return;
    }
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(t('desktop_shortcuts_where'))),
    );
  }

  Widget _buildGeneralTab() {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final currentThemeStr = (config!['theme_mode'] ?? 'system').toString();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _buildM3Card(
          title: t('appearance'),
          icon: Icons.palette_rounded,
          staggerIndex: 0,
          children: [
            _buildDropdown(
              t('gui_language'),
              null,
              'gui_language',
              ['auto', 'en', 'it', 'es', 'fr'],
            ),
            const SizedBox(height: 22),
            _labeledGroup(
              t('theme'),
              SizedBox(
                width: double.infinity,
                child: SegmentedButton<String>(
                  segments: [
                    ButtonSegment<String>(
                      value: 'system',
                      icon: const Icon(Icons.brightness_auto_rounded),
                      label: Text(t('theme_system')),
                    ),
                    ButtonSegment<String>(
                      value: 'light',
                      icon: const Icon(Icons.light_mode_rounded),
                      label: Text(t('theme_light')),
                    ),
                    ButtonSegment<String>(
                      value: 'dark',
                      icon: const Icon(Icons.dark_mode_rounded),
                      label: Text(t('theme_dark')),
                    ),
                  ],
                  selected: {
                    ['system', 'light', 'dark'].contains(currentThemeStr)
                        ? currentThemeStr
                        : 'system',
                  },
                  onSelectionChanged: (Set<String> selection) {
                    final val = selection.first;
                    setState(() {
                      config!['theme_mode'] = val;
                    });
                    _scheduleSave();
                    if (val == 'light') {
                      themeModeNotifier.value = ThemeMode.light;
                    } else if (val == 'dark') {
                      themeModeNotifier.value = ThemeMode.dark;
                    } else {
                      themeModeNotifier.value = ThemeMode.system;
                    }
                  },
                ),
              ),
            ),
          ],
        ),
        _buildM3Card(
          title: t('performance'),
          icon: Icons.memory_rounded,
          staggerIndex: 1,
          children: [
            _labeledField(
              t('hardware_threads'),
              DropdownButtonFormField<int>(
                initialValue: config!['voice']['num_threads'] ?? 0,
                isExpanded: true,
                borderRadius: BorderRadius.circular(14),
                items: [
                  DropdownMenuItem(
                    value: 0,
                    child: Text(
                      t('threads_auto').replaceAll(
                        '{count}',
                        '${hardwareInfo?['optimal_threads'] ?? 4}',
                      ),
                    ),
                  ),
                  for (int tCount in [1, 2, 4, 6, 8, 12, 16])
                    DropdownMenuItem(
                      value: tCount,
                      child: Text('$tCount thread'),
                    ),
                ],
                onChanged: (val) {
                  if (val != null) {
                    _updateNestedConfig('voice', 'num_threads', val);
                  }
                },
              ),
            ),
            if (hardwareInfo != null && hardwareInfo!['cpu_model'] != null) ...[
              const SizedBox(height: 12),
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                decoration: BoxDecoration(
                  color: cs.secondaryContainer.withValues(alpha: 0.5),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: Row(
                  children: [
                    Icon(Icons.memory_rounded,
                        size: 16, color: cs.onSecondaryContainer),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        t('hardware_cpu_info')
                            .replaceAll('{cpu}', hardwareInfo!['cpu_model']),
                        style: textTheme.labelMedium
                            ?.copyWith(color: cs.onSecondaryContainer),
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ],
        ),
        _buildM3Card(
          title: t('text_processing'),
          icon: Icons.notes_rounded,
          staggerIndex: 2,
          children: [
            _buildM3SwitchTile(
              title: t('text_normalization'),
              subtitle: t('text_normalization_desc'),
              value: config!['text_normalization'] ?? true,
              onChanged: (val) {
                setState(() => config!['text_normalization'] = val);
                _scheduleSave();
              },
            ),
            const Divider(),
            _buildM3SwitchTile(
              title: t('neural_punctuation'),
              subtitle: t('neural_punctuation_desc'),
              value:
                  (config!['neural_punctuation'] ?? false) && isPunctInstalled,
              onChanged: isPunctInstalled
                  ? (val) {
                      setState(() => config!['neural_punctuation'] = val);
                      _scheduleSave();
                    }
                  : null,
              footer: AnimatedSize(
                duration: const Duration(milliseconds: 250),
                curve: Curves.easeOutCubic,
                child: !isPunctInstalled
                    ? (isPunctDownloading
                        ? Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              ClipRRect(
                                borderRadius: BorderRadius.circular(6),
                                child: LinearProgressIndicator(
                                  minHeight: 6,
                                  value: punctDownloadProgress > 0
                                      ? punctDownloadProgress
                                      : null,
                                ),
                              ),
                              const SizedBox(height: 6),
                              Text(
                                '${t('punct_downloading')} ${(punctDownloadProgress * 100).toInt()}%',
                                style: textTheme.labelSmall
                                    ?.copyWith(color: cs.primary),
                              ),
                            ],
                          )
                        : FilledButton.tonalIcon(
                            icon: const Icon(Icons.download_rounded, size: 16),
                            label: Text(t('punct_download_btn')),
                            onPressed: _startPunctDownload,
                          ))
                    : Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: cs.primaryContainer,
                          borderRadius: BorderRadius.circular(20),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(Icons.check_circle_rounded,
                                size: 14, color: cs.onPrimaryContainer),
                            const SizedBox(width: 6),
                            Text(
                              t('punct_installed_badge'),
                              style: textTheme.labelSmall?.copyWith(
                                color: cs.onPrimaryContainer,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ],
                        ),
                      ),
              ),
            ),
          ],
        ),
        _buildM3Card(
          title: t('diagnostics'),
          icon: Icons.bug_report_rounded,
          staggerIndex: 3,
          children: [
            _buildM3SwitchTile(
              title: t('enable_debug'),
              subtitle:
                  t('check_logs').replaceAll('{path}', logPathForDisplay()),
              value: config!['debug'] ?? false,
              onChanged: (val) {
                setState(() => config!['debug'] = val);
                _scheduleSave();
              },
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildM3SwitchTile({
    required String title,
    required String subtitle,
    required bool value,
    required ValueChanged<bool>? onChanged,
    Widget? footer,
  }) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        // The switch is named by its title and described by the text below it
        MergeSemantics(
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      style: textTheme.titleSmall
                          ?.copyWith(fontWeight: FontWeight.w600),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      subtitle,
                      style: textTheme.bodySmall
                          ?.copyWith(color: cs.onSurfaceVariant),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 16),
              Switch(
                thumbIcon: WidgetStateProperty.resolveWith<Icon?>((states) {
                  if (states.contains(WidgetState.selected)) {
                    return const Icon(Icons.check_rounded);
                  }
                  return null;
                }),
                value: value,
                onChanged: onChanged,
              ),
            ],
          ),
        ),
        if (footer != null) ...[
          const SizedBox(height: 12),
          footer,
        ],
      ],
    );
  }

  Widget _buildDropdown(
    String label,
    String? section,
    String key,
    List<String> options,
  ) {
    String currentVal = section != null ? config![section][key] : config![key];
    if (!options.contains(currentVal)) {
      options = List.from(options)..add(currentVal);
    }

    final optionNames = {
      'auto': t('lang_auto'),
      'en': t('lang_en'),
      'it': t('lang_it'),
      'es': t('lang_es'),
      'fr': t('lang_fr'),
      'alt': 'Alt',
      'ctrl': 'Ctrl',
      'shift': 'Shift',
      'super': 'Super',
      'dark': t('theme_dark'),
      'light': t('theme_light'),
      'system': t('theme_system'),
    };

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _labeledField(
          label,
          DropdownButtonFormField<String>(
            key: ValueKey('dropdown_${section ?? 'root'}_${key}_$currentVal'),
            initialValue: currentVal,
            isExpanded: true,
            borderRadius: BorderRadius.circular(14),
            items: options.map((o) {
              final displayName = optionNames[o] ?? o;
              return DropdownMenuItem(value: o, child: Text(displayName));
            }).toList(),
            onChanged: (val) {
              if (val != null) {
                setState(() {
                  if (section != null) {
                    config![section][key] = val;
                  } else {
                    config![key] = val;
                  }
                });
                _scheduleSave();
                if (key == 'gui_language') {
                  _updateTrayMenu();
                  localeNotifier.value = Locale(getCurrentLanguageCode());
                } else if (key == 'theme_mode') {
                  if (val == 'light') {
                    themeModeNotifier.value = ThemeMode.light;
                  } else if (val == 'system') {
                    themeModeNotifier.value = ThemeMode.system;
                  } else {
                    themeModeNotifier.value = ThemeMode.dark;
                  }
                }
              }
            },
          ),
        ),
      ],
    );
  }

  /// Keys of the shortcuts added after a config.yaml may have been written.
  static const _defaultShortcutKeys = {'ocr_key': 'r', 'pointer_key': 'e'};

  Widget _buildTextField(String label, String section, String key) {
    final values = config![section];
    // Each action may have its own modifier; without one it uses modifier_key
    final modifierField = key.replaceAll('_key', '_modifier');
    final modifier =
        (values[modifierField] ?? values['modifier_key'] ?? 'alt').toString();
    return ShortcutRecorderWidget(
      label: label,
      modifierKey: modifier,
      initialValue: (values[key] ?? _defaultShortcutKeys[key] ?? '').toString(),
      onChanged: (newModifier, newKey) {
        setState(() => values[modifierField] = newModifier);
        _updateNestedConfig(section, key, newKey);
      },
      promptText: t('press_a_key'),
      errorText: _hotkeyErrorText(key),
      hintText: t('shortcut_change_hint'),
    );
  }

  /// What to tell the user when the shortcut of a keyboard setting is not
  /// registered, or null when it is.
  String? _hotkeyErrorText(String key) {
    const actions = {
      'trigger_key': 'play',
      'pause_key': 'pause',
      'stop_key': 'stop',
      'ocr_key': 'ocr',
      'pointer_key': 'pointer',
    };
    final reason = hotkeyErrors[actions[key]];
    if (reason == null) return null;
    return t(switch (reason) {
      'in_use' => 'hotkey_in_use',
      'unsupported' => 'hotkey_unsupported',
      'needs_portal' => 'hotkey_needs_portal',
      'rejected' => 'hotkey_rejected',
      'desktop_key' => 'hotkey_desktop_key',
      _ => 'hotkey_error',
    });
  }

  String _formatDecibels(double v) =>
      '${v > 0 ? '+' : ''}${v.toStringAsFixed(0)} dB';

  Widget _buildSlider({
    required String label,
    required String section,
    required String keyName,
    required double min,
    required double max,
    double defaultValue = 1.0,
    int? divisions,
    String Function(double)? format,
  }) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final double val = ((config![section][keyName] ?? defaultValue) as num)
        .toDouble()
        .clamp(min, max);
    final bool isDefault = (val - defaultValue).abs() < 0.01;
    final show = format ?? (double v) => '${v.toStringAsFixed(2)}x';

    return Padding(
      padding: const EdgeInsets.only(bottom: 16.0),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  label,
                  style: textTheme.labelLarge?.copyWith(
                    color: cs.onSurface,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ),
              if (!isDefault)
                // Named for screen readers without a tooltip: a tooltip opens
                // an overlay, see the slider below
                MergeSemantics(
                  child: Semantics(
                    label: t('reset_default')
                        .replaceAll('{value}', show(defaultValue)),
                    child: IconButton(
                      visualDensity: VisualDensity.compact,
                      onPressed: () =>
                          _updateNestedConfig(section, keyName, defaultValue),
                      icon: Icon(Icons.restart_alt_rounded,
                          size: 18, color: cs.onSurfaceVariant),
                    ),
                  ),
                ),
              AnimatedContainer(
                duration: const Duration(milliseconds: 200),
                padding:
                    const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(
                  color: cs.primaryContainer,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  show(val),
                  style: textTheme.labelMedium?.copyWith(
                    color: cs.onPrimaryContainer,
                    fontWeight: FontWeight.bold,
                  ),
                ),
              ),
            ],
          ),
          // A Slider always keeps a node in an overlay (for its value
          // bubble) that Flutter grafts under the slider for screen readers.
          // In the window's overlay, Flutter 3.50 on Windows fails to place
          // it when the settings appear while a screen reader or the magnifier
          // is running, and the whole accessibility tree stops updating. An
          // overlay of its own keeps that node next to the slider.
          Overlay.wrap(
            alwaysSizeToContent: true,
            clipBehavior: Clip.none,
            // One node: the slider named by its label, with its value
            child: MergeSemantics(
              child: Semantics(
                label: label,
                value: show(val),
                child: Slider(
                  value: val,
                  min: min,
                  max: max,
                  divisions: divisions ?? ((max - min) * 10).round(),
                  // No value bubble (`label`): the value is in the badge above
                  // Rounded: a slider position is not an exact decimal
                  onChanged: (newVal) => _updateNestedConfig(
                      section, keyName, (newVal * 100).round() / 100),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Staggered fade & vertical slide entrance animation for Material 3 section cards.
class _StaggeredEntrance extends StatefulWidget {
  final Widget child;
  final Duration delay;

  const _StaggeredEntrance({
    required this.child,
    this.delay = Duration.zero,
  });

  @override
  State<_StaggeredEntrance> createState() => _StaggeredEntranceState();
}

class _StaggeredEntranceState extends State<_StaggeredEntrance>
    with SingleTickerProviderStateMixin {
  late final AnimationController _controller;
  late final Animation<double> _opacity;
  late final Animation<Offset> _slide;
  Timer? _delayTimer;

  @override
  void initState() {
    super.initState();
    _controller = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 360),
    );
    _opacity = CurvedAnimation(parent: _controller, curve: Curves.easeOutCubic);
    _slide = Tween<Offset>(
      begin: const Offset(0, 0.04),
      end: Offset.zero,
    ).animate(CurvedAnimation(parent: _controller, curve: Curves.easeOutQuart));

    if (widget.delay == Duration.zero) {
      _controller.forward();
    } else {
      _delayTimer = Timer(widget.delay, () {
        if (mounted) _controller.forward();
      });
    }
  }

  @override
  void dispose() {
    _delayTimer?.cancel();
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return FadeTransition(
      opacity: _opacity,
      child: SlideTransition(
        position: _slide,
        child: widget.child,
      ),
    );
  }
}

class ShortcutRecorderWidget extends StatefulWidget {
  final String label;
  final String modifierKey;
  final String initialValue;

  /// Called with the modifier(s) (e.g. "ctrl+alt") and the key of a new shortcut.
  final void Function(String modifier, String key) onChanged;
  final String promptText;

  /// Shown under the field when the shortcut is not working.
  final String? errorText;

  /// Told by screen readers on the field: how to change the shortcut.
  final String? hintText;

  const ShortcutRecorderWidget({
    super.key,
    required this.label,
    required this.modifierKey,
    required this.initialValue,
    required this.onChanged,
    required this.promptText,
    this.errorText,
    this.hintText,
  });

  @override
  State<ShortcutRecorderWidget> createState() => _ShortcutRecorderWidgetState();
}

class _ShortcutRecorderWidgetState extends State<ShortcutRecorderWidget>
    with SingleTickerProviderStateMixin {
  late FocusNode _focusNode;
  late String _currentValue;
  late String _currentModifier;
  late AnimationController _pulseController;
  bool _isListening = false;

  @override
  void initState() {
    super.initState();
    _currentValue = widget.initialValue;
    _currentModifier = widget.modifierKey;
    _pulseController = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 900),
    );
    _focusNode = FocusNode();
    _focusNode.addListener(() {
      if (!mounted) return;
      setState(() {
        // Not hasFocus: the InkWell inside has focus while the field waits to
        // be activated, and that is not listening yet
        _isListening = _focusNode.hasPrimaryFocus;
        if (_isListening) {
          _pulseController.repeat(reverse: true);
        } else {
          _pulseController.stop();
          _pulseController.value = 0.0;
        }
      });
    });
  }

  /// The shortcut as a screen reader says it: "Ctrl + Alt + S".
  String _spokenShortcut() {
    final parts = [
      for (final m in _currentModifier.split('+'))
        if (m.isNotEmpty) _keyName(m),
      if (_currentValue.isNotEmpty) _keyName(_currentValue),
    ];
    return parts.join(' + ');
  }

  static String _keyName(String key) => key.length == 1
      ? key.toUpperCase()
      : key[0].toUpperCase() + key.substring(1);

  @override
  void didUpdateWidget(covariant ShortcutRecorderWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_isListening) {
      if (oldWidget.initialValue != widget.initialValue) {
        _currentValue = widget.initialValue;
      }
      if (oldWidget.modifierKey != widget.modifierKey) {
        _currentModifier = widget.modifierKey;
      }
    }
  }

  @override
  void dispose() {
    _pulseController.dispose();
    _focusNode.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        // The field itself carries the label for screen readers
        ExcludeSemantics(
          child: Text(
            widget.label,
            style: textTheme.labelLarge?.copyWith(
              color: cs.onSurfaceVariant,
              fontWeight: FontWeight.w600,
            ),
          ),
        ),
        const SizedBox(height: 8),
        Focus(
          focusNode: _focusNode,
          // Tab reaches the field through its InkWell, which starts recording
          // when activated: reaching this node by Tab would start recording at
          // once and record the next Tab as the shortcut.
          skipTraversal: true,
          onKeyEvent: (node, event) {
            // Keys reach this node also from the InkWell inside it: only a
            // field that is recording takes them
            if (!_isListening) return KeyEventResult.ignored;
            if (event is KeyDownEvent) {
              // Tab leaves the field without recording, for keyboard users
              if (event.logicalKey == LogicalKeyboardKey.tab) {
                _focusNode.unfocus(
                    disposition: UnfocusDisposition.previouslyFocusedChild);
                return KeyEventResult.handled;
              }
              // Modifiers alone wait for the key they go with
              if (_modifierKeys.contains(event.logicalKey)) {
                return KeyEventResult.handled;
              }
              String keyStr = event.logicalKey.keyLabel.toLowerCase();
              if (keyStr == 'escape') keyStr = 'esc';
              if (keyStr == ' ') keyStr = 'space';
              final keyboard = HardwareKeyboard.instance;
              final held = [
                if (keyboard.isControlPressed) 'ctrl',
                if (keyboard.isAltPressed) 'alt',
                if (keyboard.isShiftPressed) 'shift',
                if (keyboard.isMetaPressed) 'super',
              ];
              // A key pressed alone keeps the modifier the shortcut had
              final modifier = held.isEmpty ? _currentModifier : held.join('+');

              setState(() {
                _currentValue = keyStr;
                _currentModifier = modifier;
              });
              widget.onChanged(modifier, keyStr);
              // Back to the field, so keyboard users keep their place
              _focusNode.unfocus(
                  disposition: UnfocusDisposition.previouslyFocusedChild);
              return KeyEventResult.handled;
            }
            return KeyEventResult.ignored;
          },
          child: Semantics(
            button: true,
            label: widget.label,
            value: _isListening ? widget.promptText : _spokenShortcut(),
            hint: widget.errorText ?? widget.hintText,
            child: InkWell(
              borderRadius: BorderRadius.circular(14),
              onTap: () {
                if (_isListening) {
                  _focusNode.unfocus();
                } else {
                  _focusNode.requestFocus();
                }
              },
              child: ExcludeSemantics(
                child: AnimatedBuilder(
                  animation: _pulseController,
                  builder: (context, _) {
                    final double pulse = _pulseController.value;
                    return AnimatedContainer(
                      duration: const Duration(milliseconds: 200),
                      width: double.infinity,
                      padding: const EdgeInsets.symmetric(
                          horizontal: 16, vertical: 12),
                      decoration: BoxDecoration(
                        color: _isListening
                            ? Color.lerp(
                                cs.primaryContainer.withValues(alpha: 0.35),
                                cs.primaryContainer.withValues(alpha: 0.65),
                                pulse,
                              )
                            : cs.surfaceContainerHighest
                                .withValues(alpha: 0.45),
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(
                          color: _isListening
                              ? Color.lerp(cs.primary, cs.tertiary, pulse)!
                              : widget.errorText != null
                                  ? cs.error
                                  : cs.outlineVariant.withValues(alpha: 0.7),
                          width:
                              _isListening || widget.errorText != null ? 2 : 1,
                        ),
                      ),
                      child: AnimatedSwitcher(
                        duration: const Duration(milliseconds: 180),
                        layoutBuilder: (currentChild, previousChildren) {
                          return Align(
                            alignment: Alignment.centerLeft,
                            child: currentChild,
                          );
                        },
                        child: _isListening
                            ? Text(
                                widget.promptText,
                                key: const ValueKey('listening'),
                                style: textTheme.bodyMedium?.copyWith(
                                  color: cs.primary,
                                  fontWeight: FontWeight.w600,
                                  fontStyle: FontStyle.italic,
                                ),
                              )
                            : _KeycapRow(
                                key: ValueKey(
                                    'key_${_currentModifier}_$_currentValue'),
                                labels: [
                                  for (final m in _currentModifier.split('+'))
                                    if (m.isNotEmpty) m.toUpperCase(),
                                  (_currentValue.isEmpty
                                          ? '...'
                                          : _currentValue)
                                      .toUpperCase(),
                                ],
                              ),
                      ),
                    );
                  },
                ),
              ),
            ),
          ),
        ),
        if (widget.errorText != null)
          Padding(
            padding: const EdgeInsets.only(top: 6, left: 16, right: 16),
            // Already told by the field, as its hint
            child: ExcludeSemantics(
              child: Text(
                widget.errorText!,
                style: textTheme.bodySmall?.copyWith(color: cs.error),
              ),
            ),
          ),
      ],
    );
  }
}

final _modifierKeys = <LogicalKeyboardKey>{
  LogicalKeyboardKey.alt,
  LogicalKeyboardKey.altLeft,
  LogicalKeyboardKey.altRight,
  LogicalKeyboardKey.control,
  LogicalKeyboardKey.controlLeft,
  LogicalKeyboardKey.controlRight,
  LogicalKeyboardKey.shift,
  LogicalKeyboardKey.shiftLeft,
  LogicalKeyboardKey.shiftRight,
  LogicalKeyboardKey.meta,
  LogicalKeyboardKey.metaLeft,
  LogicalKeyboardKey.metaRight,
  LogicalKeyboardKey.altGraph,
};

/// Keycaps joined by "+"; the last one is the key, the others its modifiers.
class _KeycapRow extends StatelessWidget {
  final List<String> labels;
  final String? emptyLabel;

  const _KeycapRow({super.key, required this.labels, this.emptyLabel});

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    if (labels.isEmpty) {
      return Text(
        emptyLabel ?? '...',
        style: textTheme.bodyMedium?.copyWith(
          color: cs.onSurfaceVariant,
          fontStyle: FontStyle.italic,
        ),
      );
    }
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        for (var i = 0; i < labels.length; i++) ...[
          if (i > 0)
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 6.0),
              child: Text(
                '+',
                style:
                    textTheme.labelMedium?.copyWith(color: cs.onSurfaceVariant),
              ),
            ),
          _KeycapBadge(label: labels[i], isPrimary: i == labels.length - 1),
        ],
      ],
    );
  }
}

class _KeycapBadge extends StatelessWidget {
  final String label;
  final bool isPrimary;

  const _KeycapBadge({
    required this.label,
    this.isPrimary = false,
  });

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: isPrimary ? cs.secondaryContainer : cs.surfaceContainerHigh,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(
          color: isPrimary
              ? cs.secondary.withValues(alpha: 0.3)
              : cs.outlineVariant,
        ),
      ),
      child: Text(
        label,
        style: textTheme.labelMedium?.copyWith(
          fontWeight: FontWeight.w700,
          letterSpacing: 0.5,
          color: isPrimary ? cs.onSecondaryContainer : cs.onSurface,
        ),
      ),
    );
  }
}
