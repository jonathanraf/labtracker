; LabTracker installer. Build with scripts/build_installer.py (which
; stages payload/ and calls ISCC on this file). Do not run ISCC on this
; file directly — the payload directory must be prepared first.
;
; Payload layout expected at build time:
;   installer\payload\python\              — Python 3.12 embeddable
;   installer\payload\python\python312._pth — modified to include ..
;   installer\payload\labtracker\          — labtracker package source
;   installer\payload\nssm.exe             — NSSM 2.24
;   installer\payload\DEPLOY.md
;   installer\payload\README.md

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef DefaultManifestUrl
  #define DefaultManifestUrl "https://drive.google.com/uc?export=download&id=16pL_vfRYp0zIrCXdk9OcnIHXSeZOWUT-"
#endif

[Setup]
AppId={{E8B5C7A3-9F4D-4A7E-B2C1-3F8A6D5E9C1B}
AppName=LabTracker
AppVersion={#AppVersion}
AppPublisher=Georgetown Dental Group
AppPublisherURL=https://github.com/jonathanraf/labtracker
DefaultDirName={autopf}\LabTracker
DisableProgramGroupPage=yes
DisableDirPage=yes
UninstallDisplayIcon={app}\python\python.exe
OutputBaseFilename=LabTrackerSetup-{#AppVersion}
OutputDir=..\dist
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Files]
Source: "payload\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "payload\labtracker\*"; DestDir: "{app}\labtracker"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "payload\nssm.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "payload\DEPLOY.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "payload\README.md"; DestDir: "{app}"; Flags: ignoreversion

[Dirs]
Name: "{commonappdata}\LabTracker"; Permissions: everyone-full
Name: "{commonappdata}\LabTracker\backups"; Permissions: everyone-full

[Icons]
Name: "{commonprograms}\LabTracker\Open LabTracker"; Filename: "http://localhost:8766/"
Name: "{commonprograms}\LabTracker\LabTracker data folder"; Filename: "{commonappdata}\LabTracker"
Name: "{commonprograms}\LabTracker\Uninstall LabTracker"; Filename: "{uninstallexe}"
Name: "{commondesktop}\LabTracker"; Filename: "http://localhost:8766/"

[Run]
Filename: "http://localhost:8766/setup"; Description: "Open LabTracker setup page in browser"; Flags: shellexec postinstall skipifsilent nowait

[UninstallDelete]
Type: files; Name: "{app}\.restart-pending"
Type: filesandordirs; Name: "{app}\python\__pycache__"
Type: filesandordirs; Name: "{app}\labtracker\__pycache__"

[Code]
var
  ConfigPage: TInputQueryWizardPage;

procedure InitializeWizard;
begin
  ConfigPage := CreateInputQueryPage(wpWelcome,
    'LabTracker configuration',
    'Two values the office PC needs.',
    'The installer writes these to C:\ProgramData\LabTracker\config.toml. You can change them later by editing that file and restarting the LabTracker service.');
  ConfigPage.Add('Workstation subnet in CIDR notation (example: 192.168.1.0/24):', False);
  ConfigPage.Add('Manifest URL for software updates (pre-filled; change only if directed):', False);
  ConfigPage.Values[0] := '192.168.1.0/24';
  ConfigPage.Values[1] := '{#DefaultManifestUrl}';
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = ConfigPage.ID then
  begin
    if Trim(ConfigPage.Values[0]) = '' then
    begin
      MsgBox('The workstation subnet cannot be empty.' + #13#10 +
             'Enter a CIDR range, for example 192.168.1.0/24.',
             mbError, MB_OK);
      Result := False;
      Exit;
    end;
    if Pos('/', ConfigPage.Values[0]) = 0 then
    begin
      MsgBox('The subnet must be in CIDR notation, for example 192.168.1.0/24.',
             mbError, MB_OK);
      Result := False;
      Exit;
    end;
    if Trim(ConfigPage.Values[1]) = '' then
    begin
      MsgBox('The manifest URL cannot be empty.' + #13#10 +
             'Ask your LabTracker administrator for the current URL.',
             mbError, MB_OK);
      Result := False;
      Exit;
    end;
  end;
end;

function TomlEscape(S: string): string;
begin
  StringChangeEx(S, '\', '\\', True);
  StringChangeEx(S, '"', '\"', True);
  Result := S;
end;

function BuildConfigToml(): string;
var
  Subnet, ManifestUrl, DataDir: string;
begin
  Subnet := TomlEscape(Trim(ConfigPage.Values[0]));
  ManifestUrl := TomlEscape(Trim(ConfigPage.Values[1]));
  DataDir := TomlEscape(ExpandConstant('{commonappdata}\LabTracker'));

  Result :=
    '# LabTracker configuration -- written by the installer.' + #13#10 +
    '# You can edit this file and restart the LabTracker Windows service' + #13#10 +
    '# to pick up changes.' + #13#10 + #13#10 +
    'data_dir = "' + DataDir + '"' + #13#10 +
    'dev_mode = false' + #13#10 + #13#10 +
    '[web]' + #13#10 +
    'host = "0.0.0.0"' + #13#10 +
    'port = 8766' + #13#10 +
    'allowed_clients = ["127.0.0.1/32", "' + Subnet + '"]' + #13#10 +
    '# Plain HTTP over the trusted office LAN. See HIPAA.md.' + #13#10 +
    '# To add TLS: set web.tls_cert and web.tls_key to PEM paths, then remove this flag.' + #13#10 +
    'allow_plaintext_lan = true' + #13#10 + #13#10 +
    '[opendental]' + #13#10 +
    '# Fill these in on the Setup page in the browser after install.' + #13#10 +
    'developer_key = ""' + #13#10 +
    'customer_key = ""' + #13#10 +
    'base_url = "https://api.opendental.com/api/v1"' + #13#10 + #13#10 +
    '[google]' + #13#10 +
    'config_ini_path = ""' + #13#10 + #13#10 +
    '[updater]' + #13#10 +
    'manifest_url = "' + ManifestUrl + '"' + #13#10 +
    'channel = "stable"' + #13#10 +
    'auto_check = false' + #13#10 +
    'auto_apply = false' + #13#10 +
    'keep_backups = 3' + #13#10 + #13#10 +
    '[sync]' + #13#10 +
    '# Pull scheduled OD procedures into LabTracker cases automatically.' + #13#10 +
    '# Set a category to false below to skip it.' + #13#10 +
    'enabled = true' + #13#10 +
    'poll_interval_minutes = 15' + #13#10 +
    'lookback_days = 30' + #13#10 + #13#10 +
    '[sync.categories]' + #13#10 +
    'crowns          = true' + #13#10 +
    'bridges         = true' + #13#10 +
    'dentures        = true' + #13#10 +
    'partials        = true' + #13#10 +
    'occlusal_guards = true' + #13#10 +
    'stents          = true' + #13#10 +
    'retainers       = true' + #13#10;
end;

procedure RunNssm(Args: string);
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{app}\nssm.exe'), Args, ExpandConstant('{app}'),
       SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure RegisterLabTrackerService;
var
  PythonExe, ConfigPath, Args, DataDir: string;
begin
  PythonExe  := ExpandConstant('{app}\python\python.exe');
  ConfigPath := ExpandConstant('{commonappdata}\LabTracker\config.toml');
  DataDir    := ExpandConstant('{commonappdata}\LabTracker');

  Args := '-m labtracker --config "' + ConfigPath + '" run';

  RunNssm('stop LabTracker');
  RunNssm('remove LabTracker confirm');

  RunNssm('install LabTracker "' + PythonExe + '" ' + Args);
  RunNssm('set LabTracker AppDirectory "' + ExpandConstant('{app}') + '"');
  RunNssm('set LabTracker DisplayName "LabTracker"');
  RunNssm('set LabTracker Description "In-house dental lab case tracker (http://localhost:8766)"');
  RunNssm('set LabTracker Start SERVICE_AUTO_START');
  RunNssm('set LabTracker AppEnvironmentExtra LABTRACKER_SERVICE=1');
  RunNssm('set LabTracker AppExit Default Restart');
  RunNssm('set LabTracker AppRestartDelay 2000');
  RunNssm('set LabTracker AppStdout "' + DataDir + '\stdout.log"');
  RunNssm('set LabTracker AppStderr "' + DataDir + '\stderr.log"');
  RunNssm('set LabTracker AppRotateFiles 1');
  RunNssm('set LabTracker AppRotateBytes 1048576');
  RunNssm('start LabTracker');
end;

procedure UnregisterLabTrackerService;
begin
  RunNssm('stop LabTracker');
  RunNssm('remove LabTracker confirm');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ConfigPath, ConfigDir: string;
  Lines: TArrayOfString;
begin
  if CurStep = ssInstall then
  begin
    UnregisterLabTrackerService;
  end;
  if CurStep = ssPostInstall then
  begin
    ConfigDir := ExpandConstant('{commonappdata}\LabTracker');
    ConfigPath := ConfigDir + '\config.toml';
    ForceDirectories(ConfigDir);
    if not FileExists(ConfigPath) then
    begin
      SetArrayLength(Lines, 1);
      Lines[0] := BuildConfigToml();
      SaveStringsToUTF8FileWithoutBOM(ConfigPath, Lines, False);
    end;
    RegisterLabTrackerService;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
  begin
    UnregisterLabTrackerService;
  end;
end;
