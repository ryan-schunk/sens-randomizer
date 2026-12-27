; Built by .github/workflows/build.yml after PyInstaller. Raw Accel is not included:
; setup downloads it from its official release page and checks it is the exact file.
#define RawAccelUrl "https://github.com/RawAccelOfficial/rawaccel/releases/download/v1.7.1/RawAccel_v1.7.1.zip"
#define RawAccelSha256 "770fe3ae0919ca3c4d412f58c985eb27f5434decad809f7e8206de4e8852eec4"

[Setup]
AppId={{6B0B7C0E-6E0B-4C53-9C0B-2C1E2B6E3A51}
AppName=Sensitivity Randomizer
AppVersion=1.0
AppPublisher=ryanschunk.com
AppPublisherURL=https://sens.ryanschunk.com
VersionInfoVersion=1.0.0.0
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\SensRand.exe
DefaultDirName={autopf}\SensitivityRandomizer
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; tar.exe, used to unzip Raw Accel, came with Windows 10 1803.
MinVersion=10.0.17134
AppMutex=SensitivityRandomizerRunning
OutputDir=..\dist
OutputBaseFilename=SensRandSetup

[Files]
Source: "..\dist\SensRand\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "{tmp}\RawAccel\*"; DestDir: "{app}\rawaccel"; Flags: external recursesubdirs ignoreversion skipifsourcedoesntexist
Source: "..\build\settings.json"; DestDir: "{app}\rawaccel"; Flags: onlyifdoesntexist
Source: "..\build\vc_redist.x64.exe"; DestDir: "{tmp}"; Flags: deleteafterinstall; Check: RuntimeMissing

[Icons]
Name: "{autoprograms}\Sensitivity Randomizer"; Filename: "{app}\SensRand.exe"
Name: "{autoprograms}\Restore mouse speed"; Filename: "{app}\SensRandGuard.exe"; Parameters: "--restore"

[Run]
Filename: "{tmp}\vc_redist.x64.exe"; Parameters: "/install /quiet /norestart"; StatusMsg: "Installing Microsoft's Visual C++ runtime..."; Check: RuntimeMissing
; Raw Accel's installer waits for a key press in its own window.
Filename: "{app}\rawaccel\installer.exe"; WorkingDir: "{app}\rawaccel"; StatusMsg: "Installing the mouse driver. Press a key in its window when it says it is done..."; Check: DriverWasMissing

[UninstallRun]
Filename: "{app}\rawaccel\uninstaller.exe"; WorkingDir: "{app}\rawaccel"; RunOnceId: "driver"; Check: DriverWasMissing

[Code]
var
  Missing: Boolean;

{ Raw Accel's writer.exe needs the Visual C++ runtime and .NET Framework 4.7.2. }
function RuntimeMissing: Boolean;
var
  Installed: Cardinal;
begin
  Result := not (RegQueryDWordValue(HKLM64,
    'SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'Installed', Installed)
    and (Installed = 1));
end;

function InitializeSetup: Boolean;
var
  Release: Cardinal;
begin
  if not (RegQueryDWordValue(HKLM64, 'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full',
    'Release', Release) and (Release >= 461808)) then begin
    SuppressibleMsgBox('This needs Microsoft .NET Framework 4.7.2 or newer. Run Windows Update, then try again.', mbError, MB_OK, IDOK);
    Result := False;
    Exit;
  end;
  { Remember across upgrades that the driver came from us. }
  Missing := (not RegKeyExists(HKLM64, 'SYSTEM\CurrentControlSet\Services\rawaccel'))
    or RegValueExists(HKLM64, 'SOFTWARE\SensitivityRandomizer', 'InstalledDriver');
  Result := True;
end;

{ Runs before anything is installed; returning a message stops setup there. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\rawaccel\writer.exe')) then
    Exit;
  try
    DownloadTemporaryFile('{#RawAccelUrl}', 'rawaccel.zip', '{#RawAccelSha256}', nil);
  except
    Result := 'Could not download Raw Accel from its official page. Check the internet connection, then try again.'
      + #13#10#13#10 + GetExceptionMessage;
    Exit;
  end;
  if not Exec(ExpandConstant('{sys}\tar.exe'), '-xf rawaccel.zip', ExpandConstant('{tmp}'),
      SW_HIDE, ewWaitUntilTerminated, Code)
    or (Code <> 0) or not FileExists(ExpandConstant('{tmp}\RawAccel\writer.exe')) then
    Result := 'Could not unzip Raw Accel. Try running this installer again.';
end;

function DriverWasMissing: Boolean;
begin
  Result := Missing;
end;

function DriverRegistered: Boolean;
var
  Filters: String;
begin
  Result := RegQueryMultiStringValue(HKLM64,
    'SYSTEM\CurrentControlSet\Control\Class\{4d36e96f-e325-11ce-bfc1-08002be10318}',
    'UpperFilters', Filters) and (Pos('rawaccel', Lowercase(Filters)) > 0);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    if Missing then
      RegWriteDWordValue(HKLM64, 'SOFTWARE\SensitivityRandomizer', 'InstalledDriver', 1)
    else
      SuppressibleMsgBox('Raw Accel is already installed, so its driver was left alone. In the app, choose your own Raw Accel folder so your settings are kept.', mbInformation, MB_OK, IDOK);
  end;
  if (CurStep = ssDone) and not DriverRegistered then
    SuppressibleMsgBox('The mouse driver did not install. Run this installer again.', mbError, MB_OK, IDOK);
end;

function NeedRestart: Boolean;
begin
  Result := Missing;
end;

function UninstallNeedRestart: Boolean;
begin
  Result := RegValueExists(HKLM64, 'SOFTWARE\SensitivityRandomizer', 'InstalledDriver');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usDone then
    RegDeleteKeyIncludingSubkeys(HKLM64, 'SOFTWARE\SensitivityRandomizer');
end;
