#ifndef SourceDir
  #define SourceDir "..\build\windows\x64\runner\Release"
#endif
#ifndef OutputDir
  #define OutputDir "..\build\windows\installer"
#endif
#ifndef AppVersion
  #define AppVersion "0.0.1"
#endif
#ifndef AppNumericVersion
  #define AppNumericVersion AppVersion
#endif
#ifndef BuildNumber
  #define BuildNumber "1"
#endif

[Setup]
AppId={{7D4E5A9B-3C21-4F8A-9B0E-6F4A2D1C8E3F}
AppName=OpenCELST
AppVersion={#AppVersion}
AppVerName=OpenCELST {#AppVersion}
VersionInfoVersion={#AppNumericVersion}.{#BuildNumber}
VersionInfoProductVersion={#AppNumericVersion}.{#BuildNumber}
VersionInfoProductTextVersion={#AppVersion}
UninstallDisplayName=OpenCELST
AppPublisher=OpenCELST
AppPublisherURL=https://github.com/Yuan0-o/OpenCELST
DefaultDirName={autopf}\OpenCELST
DefaultGroupName=OpenCELST
UsePreviousAppDir=yes
UsePreviousGroup=yes
UsePreviousTasks=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir={#OutputDir}
OutputBaseFilename=OpenCELST-Setup-x64
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
CloseApplicationsFilter=*.exe,*.dll
RestartApplications=no
SetupIconFile=..\assets\brand\app_icon.ico
UninstallDisplayIcon={app}\opencelst.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\OpenCELST"; Filename: "{app}\opencelst.exe"
Name: "{autodesktop}\OpenCELST"; Filename: "{app}\opencelst.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\opencelst.exe"; Description: "{cm:LaunchProgram,OpenCELST}"; Flags: nowait postinstall skipifsilent

[Code]
var
  InstallCompleted: Boolean;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssDone then
    InstallCompleted := True;
end;

procedure DeinitializeSetup();
var
  ResultCode: Integer;
  SetupExe: String;
begin
  if InstallCompleted and (ExpandConstant('{param:OCDELETEAFTERINSTALL|0}') = '1') then
  begin
    SetupExe := ExpandConstant('{srcexe}');
    if FileExists(SetupExe) then
      Exec(
        ExpandConstant('{cmd}'),
        '/C ping 127.0.0.1 -n 3 >NUL & del /F /Q "' + SetupExe + '"',
        '',
        SW_HIDE,
        ewNoWait,
        ResultCode
      );
  end;
end;
