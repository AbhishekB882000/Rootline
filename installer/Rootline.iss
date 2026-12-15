; Rootline Agent installer (Inno Setup 6). Built by scripts/build_installer.py, which passes:
;   AppVersion    e.g. 1.0.0-rc.1        NumVersion   e.g. 1.0.0.0
;   SourceDir     the unzipped release (Rootline_vX.Y.Z\: agent, tools, portal, runtime\node)
;   PythonExe     the verified python.org Python 3.12 installer
;   HostedUrl     the hosted portal, opened at the end
;   OutputDir     where Rootline-Setup-<version>.exe is written
;
; Per user, no admin rights: installs into %LOCALAPPDATA%\Programs\Rootline, installs Python 3.12 for
; this user only if it is missing, starts the agent when the user signs in, and opens the portal.
; Settings (%APPDATA%\Rootline) and the data folder are never touched, also not by uninstall.

#ifndef AppVersion
  #error Build with scripts/build_installer.py
#endif

[Setup]
AppId={{6B0E4C1A-6E44-4C8E-9B5E-5B7C1D2F4A10}
AppName=Rootline Agent
AppVersion={#AppVersion}
AppVerName=Rootline Agent {#AppVersion}
AppPublisher=Rootline
VersionInfoVersion={#NumVersion}
DefaultDirName={localappdata}\Programs\Rootline
DisableDirPage=auto
DisableProgramGroupPage=yes
DefaultGroupName=Rootline
; Always for the user running it: no "install for all users" choice. That needs an admin, and
; elevating as another account (e.g. the PC's admin) installed into THAT account's profile and
; autostart, so the agent never ran for the person who installed it.
PrivilegesRequired=lowest
OutputDir={#OutputDir}
OutputBaseFilename=Rootline-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
UninstallDisplayName=Rootline Agent
UninstallDisplayIcon={app}\runtime\node\node.exe
; The agent's node.exe must not be running while its files are replaced (see [Code]).
CloseApplications=no
SetupLogging=yes

[Messages]
WelcomeLabel2=This installs the Rootline Agent on this PC: it lets the Rootline portal ({#HostedUrl}) launch the test tools here.%n%nYou need it only on PCs that run tests. Records work in the browser without it.

[Tasks]
Name: autostart; Description: "Start the Rootline Agent when I sign in to Windows"; Flags: checkedonce

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#PythonExe}"; DestDir: "{tmp}"; DestName: "python-3.12-setup.exe"; Flags: deleteafterinstall; Check: NeedsPython

[Icons]
Name: "{userprograms}\Rootline\Rootline Agent"; Filename: "{app}\agent\Rootline-Agent.bat"; WorkingDir: "{app}\agent"; Comment: "Lets the Rootline portal launch tools on this PC"
Name: "{userprograms}\Rootline\Rootline portal"; Filename: "{#HostedUrl}"
Name: "{userprograms}\Rootline\Rootline (offline, this PC only)"; Filename: "{app}\Rootline.bat"; WorkingDir: "{app}"
Name: "{userprograms}\Rootline\Uninstall Rootline Agent"; Filename: "{uninstallexe}"

[Registry]
// The portal's "Start agent" button opens rootline-agent://start; the browser asks once, then Windows
// runs this. It only starts the agent (minimized; "cmd /c", so a second start that finds the agent
// running closes its window); the link text is not passed on, and pairing still
// needs the code. Per user (HKCU), removed on uninstall.
Root: HKCU; Subkey: "Software\Classes\rootline-agent"; ValueType: string; ValueName: ""; ValueData: "URL:Rootline Agent"; Flags: uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\rootline-agent"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKCU; Subkey: "Software\Classes\rootline-agent\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\runtime\node\node.exe,0"
Root: HKCU; Subkey: "Software\Classes\rootline-agent\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{sys}\cmd.exe"" /c start ""Rootline Agent"" /min ""{sys}\cmd.exe"" /c ""{app}\agent\Rootline-Agent.bat"""

[Run]
Filename: "{tmp}\python-3.12-setup.exe"; Parameters: "/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 InstallLauncherAllUsers=0 Include_test=0 Include_doc=0 Shortcuts=0"; StatusMsg: "Installing Python 3.12 for this user (the test tools need it)..."; Check: NeedsPython; Flags: waituntilterminated
Filename: "{app}\runtime\node\node.exe"; Parameters: """{app}\agent\agent.mjs"" --install-autostart"; WorkingDir: "{app}\agent"; StatusMsg: "Starting the agent when you sign in..."; Tasks: autostart; Flags: runhidden waituntilterminated
Filename: "{app}\agent\Rootline-Agent.bat"; WorkingDir: "{app}\agent"; Description: "Start the Rootline Agent now"; Flags: postinstall nowait shellexec runminimized skipifsilent
Filename: "{#HostedUrl}"; Description: "Open the Rootline portal"; Flags: postinstall nowait shellexec skipifsilent

[Code]
const
  PY_FALLBACK = '{localappdata}\Programs\Python\Python312\python.exe';

function RunsOk(const Exe, Params: String): Boolean;
var
  Code: Integer;
begin
  Result := Exec(Exe, Params, '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

var
  PythonChecked, PythonMissing: Boolean;

// Python 3.12 with tkinter (the tools' launcher looks for the same, see _common\launch_tool.cmd).
function NeedsPython: Boolean;
var
  Check: String;
begin
  if not PythonChecked then
  begin
    Check := '-c "import sys, tkinter; sys.exit(sys.version_info[:2] != (3, 12))"';
    PythonMissing := not (RunsOk('py', '-3.12 ' + Check) or RunsOk('python', Check) or
      RunsOk(ExpandConstant(PY_FALLBACK), Check));
    PythonChecked := True;
  end;
  Result := PythonMissing;
end;

// Stops this installation's agent (node.exe from the app's runtime\node folder) so its files can be
// replaced or removed. Only that node.exe: other Node programs on the PC are left alone.
procedure StopAgent(const AppDir: String);
var
  Code: Integer;
  Node: String;
begin
  Node := AddBackslash(AppDir) + 'runtime\node\node.exe';
  if not FileExists(Node) then Exit;
  Exec('powershell.exe', '-NoProfile -NonInteractive -Command "Get-Process node -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -eq ''' + Node + ''' } | Stop-Process -Force"', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopAgent(ExpandConstant('{app}'));
  Result := '';
end;

function InitializeUninstall: Boolean;
begin
  StopAgent(ExpandConstant('{app}'));
  Result := True;
end;

// Removes the "Rootline Agent" sign-in shortcut, but only when it starts this installation's agent
// (another copy of Rootline on the PC may own it).
procedure RemoveAutostart(const AppDir: String);
var
  Code: Integer;
begin
  Exec('powershell.exe', '-NoProfile -NonInteractive -Command "$l = Join-Path ([Environment]::GetFolderPath(''Startup'')) ''Rootline Agent.lnk''; ' +
    'if (Test-Path -LiteralPath $l) { $t = (New-Object -ComObject WScript.Shell).CreateShortcut($l).TargetPath; ' +
    'if ($t -like ''' + AddBackslash(AppDir) + '*'') { Remove-Item -LiteralPath $l } }"', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

// The tools' Python environments (.venv) and caches are made at first launch, not installed: remove them too.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Find: TFindRec;
  Tools: String;
begin
  if CurUninstallStep = usUninstall then RemoveAutostart(ExpandConstant('{app}'));
  if CurUninstallStep <> usPostUninstall then Exit;
  Tools := ExpandConstant('{app}\Test_Automation\');
  if FindFirst(Tools + '*', Find) then
  try
    repeat
      if (Find.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0) and (Find.Name <> '.') and (Find.Name <> '..') then
      begin
        DelTree(Tools + Find.Name + '\.venv', True, True, True);
        DelTree(Tools + Find.Name + '\__pycache__', True, True, True);
      end;
    until not FindNext(Find);
  finally
    FindClose(Find);
  end;
  DelTree(ExpandConstant('{app}\Test_Automation\_common\.venv'), True, True, True);
  RemoveDir(ExpandConstant('{app}'));
end;
