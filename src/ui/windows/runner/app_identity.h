#ifndef RUNNER_APP_IDENTITY_H_
#define RUNNER_APP_IDENTITY_H_

// Names shared by the first instance (which owns the window) and by later
// launches (which look for that window and ask it to show itself).

// Title of the settings window.
constexpr const wchar_t kAppWindowTitle[] = L"Select to Speech";

// Window class of the settings window: unique, so that FindWindow cannot
// match another Flutter application.
constexpr const wchar_t kAppWindowClassName[] = L"SELECT_TO_SPEECH_GUI_WINDOW";

// Mutex held by the running instance, one per user session.
constexpr const wchar_t kAppInstanceMutexName[] =
    L"Local\\select-to-speech-gui";

// Registered window message that asks the running instance to show its window.
constexpr const wchar_t kAppShowWindowMessageName[] =
    L"SelectToSpeechGuiShowWindow";

#endif  // RUNNER_APP_IDENTITY_H_
