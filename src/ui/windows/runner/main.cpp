#include <flutter/dart_project.h>
#include <flutter/flutter_view_controller.h>
#include <windows.h>

#include <algorithm>

#include "app_identity.h"
#include "flutter_window.h"
#include "utils.h"

namespace {

// Asks the instance that is already running to show its settings window.
void ShowRunningInstance() {
  HWND window = nullptr;
  // The other instance may have just started and not created its window yet.
  for (int attempt = 0; attempt < 50 && window == nullptr; attempt++) {
    window = ::FindWindow(kAppWindowClassName, nullptr);
    if (window == nullptr) {
      ::Sleep(100);
    }
  }
  if (window == nullptr) {
    return;
  }
  // Only the process that received the last input may bring a window to the
  // front: hand that right over to the running instance.
  DWORD process_id = 0;
  ::GetWindowThreadProcessId(window, &process_id);
  ::AllowSetForegroundWindow(process_id);
  ::PostMessage(window, ::RegisterWindowMessage(kAppShowWindowMessageName), 0,
                0);
}

}  // namespace

int APIENTRY wWinMain(_In_ HINSTANCE instance, _In_opt_ HINSTANCE prev,
                      _In_ wchar_t *command_line, _In_ int show_command) {
  // Attach to console when present (e.g., 'flutter run') or create a
  // new console when running with a debugger.
  if (!::AttachConsole(ATTACH_PARENT_PROCESS) && ::IsDebuggerPresent()) {
    CreateAndAttachConsole();
  }

  // Initialize COM, so that it is available for use in the library and/or
  // plugins.
  ::CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);

  flutter::DartProject project(L"data");

  std::vector<std::string> command_line_arguments =
      GetCommandLineArguments();

  // --background (start at login): run in the notification area without
  // showing the settings window.
  const bool start_hidden =
      std::find(command_line_arguments.begin(), command_line_arguments.end(),
                "--background") != command_line_arguments.end();

  // Single instance: the tray menu opens the settings by launching the
  // executable again, and that launch only has to show the existing window.
  HANDLE instance_mutex =
      ::CreateMutex(nullptr, FALSE, kAppInstanceMutexName);
  if (instance_mutex != nullptr && ::GetLastError() == ERROR_ALREADY_EXISTS) {
    if (!start_hidden) {
      ShowRunningInstance();
    }
    ::CloseHandle(instance_mutex);
    ::CoUninitialize();
    return EXIT_SUCCESS;
  }

  project.set_dart_entrypoint_arguments(std::move(command_line_arguments));

  FlutterWindow window(project, start_hidden);
  Win32Window::Point origin(10, 10);
  Win32Window::Size size(1280, 720);
  if (!window.Create(kAppWindowTitle, origin, size)) {
    return EXIT_FAILURE;
  }
  window.CenterOnMonitor();
  window.SetQuitOnClose(true);

  ::MSG msg;
  while (::GetMessage(&msg, nullptr, 0, 0)) {
    ::TranslateMessage(&msg);
    ::DispatchMessage(&msg);
  }

  if (instance_mutex != nullptr) {
    ::CloseHandle(instance_mutex);
  }
  ::CoUninitialize();
  return EXIT_SUCCESS;
}
