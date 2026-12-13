; Inno Setup Installer Script for AgyEditor (agemacs)
; Build prerequisites:
;   1. Provision standalone uv Python runtime into ..\..\dist\win_runtime:
;      uv python install 3.11
;      uv venv --python 3.11 dist\win_runtime
;      uv pip install --python dist\win_runtime\Scripts\python.exe -r requirements.txt
;   2. Compile with Inno Setup 6: iscc packaging\windows\agemacs.iss

#define MyAppName "AgyEditor (agemacs)"
#define MyAppShortName "agemacs"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "AgyApps"
#define MyAppURL "https://github.com/agyapps/agemacs"
#define MyAppExeName "agemacs.bat"

[Setup]
AppId={{8D6B4E9A-3C21-4F7A-9B12-7E5A12C4A901}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\Programs\AgyEditor
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
LicenseFile=..\..\README.md
OutputDir=..\..\dist
OutputBaseFilename=AgyEditor-{#MyAppVersion}-windows-x64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ChangesAssociations=yes
ChangesEnvironment=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "addtopath"; Description: "Add agemacs to user PATH"; GroupDescription: "System Integration"
Name: "assocfiles"; Description: "Associate .tex and .typ files with AgyEditor"; GroupDescription: "File Associations"; Flags: unchecked

[Files]
Source: "..\..\*.py"; Excludes: "test_*.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\words_*.txt.gz"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\pyproject.toml"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\..\relay\worker.js"; DestDir: "{app}\relay"; Flags: ignoreversion
Source: "..\..\relay\wrangler.toml"; DestDir: "{app}\relay"; Flags: ignoreversion
Source: "..\..\relay\ws_relay.py"; DestDir: "{app}\relay"; Flags: ignoreversion
Source: "..\..\assets\icon-256.png"; DestDir: "{app}\assets"; Flags: ignoreversion
; Standalone uv Python runtime staged before running iscc
Source: "..\..\dist\win_runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\runtime\Scripts\pythonw.exe"; Parameters: """{app}\editor.py"""; WorkingDir: "{app}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\AgyEditor"; Filename: "{app}\runtime\Scripts\pythonw.exe"; Parameters: """{app}\editor.py"""; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}\bin"; Tasks: addtopath; Check: NeedsAddPath('{app}\bin')
Root: HKCU; Subkey: "Software\Classes\.tex\OpenWithProgids"; ValueType: string; ValueName: "AgyApps.AgyEditor.tex"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assocfiles
Root: HKCU; Subkey: "Software\Classes\.typ\OpenWithProgids"; ValueType: string; ValueName: "AgyApps.AgyEditor.typ"; ValueData: ""; Flags: uninsdeletevalue; Tasks: assocfiles
Root: HKCU; Subkey: "Software\Classes\AgyApps.AgyEditor.tex\shell\open\command"; ValueType: string; ValueData: """{app}\runtime\Scripts\pythonw.exe"" ""{app}\editor.py"" ""%1"""; Flags: uninsdeletekey; Tasks: assocfiles
Root: HKCU; Subkey: "Software\Classes\AgyApps.AgyEditor.typ\shell\open\command"; ValueType: string; ValueData: """{app}\runtime\Scripts\pythonw.exe"" ""{app}\editor.py"" ""%1"""; Flags: uninsdeletekey; Tasks: assocfiles

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  BinDir, BatPath, BatText: string;
begin
  if CurStep = ssPostInstall then
  begin
    BinDir := ExpandConstant('{app}\bin');
    ForceDirectories(BinDir);
    BatPath := BinDir + '\agemacs.bat';
    BatText := '@echo off' + #13#10 +
               'if exist "%~dp0..\runtime\Scripts\pythonw.exe" (' + #13#10 +
               '  start "" "%~dp0..\runtime\Scripts\pythonw.exe" "%~dp0..\editor.py" %*' + #13#10 +
               ') else (' + #13#10 +
               '  pythonw "%~dp0..\editor.py" %*' + #13#10 +
               ')' + #13#10;
    SaveStringToFile(BatPath, BatText, False);
  end;
end;

function NeedsAddPath(Param: string): boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, 'Environment', 'Path', OrigPath) then
  begin
    Result := True;
    exit;
  end;
  Result := Pos(';' + Param + ';', ';' + OrigPath + ';') = 0;
end;

[Run]
Filename: "{app}\runtime\Scripts\pythonw.exe"; Parameters: """{app}\editor.py"""; WorkingDir: "{app}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
