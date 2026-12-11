; Per-user installer of Select to Speech for Windows 10/11 (no administrator rights).
; Compiled by build-installer.ps1 from dist\backend and dist\gui:
;   ISCC /DAppVersion=0.6.0 /DNumericVersion=0.6.0 installer.iss
; This file is UTF-8 with BOM: Inno Setup needs the BOM to read the accented letters.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef NumericVersion
  #define NumericVersion "0.0.0"
#endif
#define AppName "Select to Speech"
#define GuiExe "select-to-speech-gui.exe"
#define BackendExe "select-to-speech.exe"
#define Root "..\.."

[Setup]
; Identifies the app for upgrades and uninstallation: never change it
AppId={{C879549E-2281-4E3E-91BB-977427D0D2EE}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Select to Speech
AppPublisherURL=https://github.com/francesco2727/select-to-speech
AppSupportURL=https://github.com/francesco2727/select-to-speech/issues
VersionInfoVersion={#NumericVersion}
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\gui\{#GuiExe}
SetupIconFile={#Root}\src\ui\windows\runner\resources\app_icon.ico
OutputDir={#Root}\dist\installer
OutputBaseFilename=select-to-speech-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
; 64-bit Intel/AMD build; Windows 11 on ARM runs it through its x64 emulation
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; The app is closed by the code below: the Restart Manager cannot close a program
; that lives in the notification area and whose daemon has no window
CloseApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "it"; MessagesFile: "compiler:Languages\Italian.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"

[CustomMessages]
en.Autostart=Start {#AppName} when I sign in to Windows
it.Autostart=Avvia {#AppName} all'accesso a Windows
es.Autostart=Iniciar {#AppName} al iniciar sesión en Windows
fr.Autostart=Démarrer {#AppName} à l'ouverture de session Windows
en.DeleteData=Also delete the settings, the downloaded voices and the logs of {#AppName}?
it.DeleteData=Eliminare anche le impostazioni, le voci scaricate e i log di {#AppName}?
es.DeleteData=¿Eliminar también la configuración, las voces descargadas y los registros de {#AppName}?
fr.DeleteData=Supprimer aussi les paramètres, les voix téléchargées et les journaux de {#AppName} ?

[Tasks]
Name: "autostart"; Description: "{cm:Autostart}"; GroupDescription: "{cm:AutoStartProgramGroupDescription}"

[Files]
Source: "{#Root}\dist\backend\*"; DestDir: "{app}\backend"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Root}\dist\gui\*"; DestDir: "{app}\gui"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Root}\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[InstallDelete]
; Files of the previous version that the new one no longer ships
Type: filesandordirs; Name: "{app}\backend"
Type: filesandordirs; Name: "{app}\gui"

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\gui\{#GuiExe}"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppName}"; ValueData: """{app}\gui\{#GuiExe}"" --background"; Tasks: autostart; Flags: uninsdeletevalue
; The task was unticked when installing over a version that had it
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#AppName}"; Tasks: not autostart; Flags: deletevalue

[Run]
Filename: "{app}\gui\{#GuiExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; A silent upgrade (winget) of a running app puts it back in the notification area
Filename: "{app}\gui\{#GuiExe}"; Parameters: "--background"; Flags: nowait; Check: RestartAfterSilentUpgrade

[Code]
var
  AppWasRunning: Boolean;

function RunHidden(const Filename, Params: String): Integer;
begin
  if not Exec(Filename, Params, '', SW_HIDE, ewWaitUntilTerminated, Result) then
    Result := -1;
end;

// True if a program named ImageName is running from this installation; with
// Terminate, also end it. A copy running from elsewhere (a development build) is
// left alone: taskkill could only tell them apart by name.
function InstalledProcess(const ImageName: String; Terminate: Boolean): Boolean;
var
  Locator, Services, Processes, Process: Variant;
  I: Integer;
  Prefix, ExePath: String;
begin
  Result := False;
  Prefix := Lowercase(AddBackslash(ExpandConstant('{app}')));
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Services := Locator.ConnectServer('.', 'root\CIMV2');
    Processes := Services.ExecQuery(
      'SELECT ProcessId, ExecutablePath FROM Win32_Process WHERE Name = "' + ImageName + '"');
    for I := 0 to Processes.Count - 1 do
    begin
      Process := Processes.ItemIndex(I);
      if VarIsNull(Process.ExecutablePath) then
        continue;
      ExePath := Process.ExecutablePath;
      if Pos(Prefix, Lowercase(ExePath)) = 1 then
      begin
        Result := True;
        if Terminate then
          Process.Terminate();
      end;
    end;
  except
    // Without WMI nothing can be closed here: Setup then reports the files in use
  end;
end;

// Close the app so that its files can be replaced or removed.
// True if it was running.
function StopApp(): Boolean;
var
  Waited: Integer;
begin
  // The GUI first: it starts the daemon again when the daemon exits
  Result := InstalledProcess('{#GuiExe}', True);
  if InstalledProcess('{#BackendExe}', False) then
  begin
    Result := True;
    // The daemon is asked to exit, so that it puts back the volumes it lowered
    RunHidden(ExpandConstant('{app}\backend\{#BackendExe}'), '--stop');
    InstalledProcess('{#BackendExe}', True);
  end;
  // Ended processes keep their files locked for a moment
  Waited := 0;
  while (Waited < 5000) and
      (InstalledProcess('{#GuiExe}', False) or InstalledProcess('{#BackendExe}', False)) do
  begin
    Sleep(250);
    Waited := Waited + 250;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  AppWasRunning := StopApp();
  Result := '';
end;

function RestartAfterSilentUpgrade(): Boolean;
begin
  Result := AppWasRunning and WizardSilent;
end;

function InitializeUninstall(): Boolean;
begin
  StopApp();
  Result := True;
end;

function PurgeRequested(): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), '/PURGE') = 0 then
      Result := True;
end;

// Settings, voices and logs are kept unless the user asks otherwise
// (the question, or /PURGE for a silent uninstallation)
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep <> usPostUninstall then
    exit;
  if PurgeRequested() or ((not UninstallSilent) and
      (MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES)) then
    DelTree(ExpandConstant('{localappdata}\select-to-speech'), True, True, True);
end;
