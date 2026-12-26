#ifndef SourceDir
  #define SourceDir "..\build\windows\x64\runner\Release"
#endif
#ifndef OutputDir
  #define OutputDir "..\build\windows\installer"
#endif
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{7D4E5A9B-3C21-4F8A-9B0E-6F4A2D1C8E3F}
AppName=OpenCELST
AppVersion={#AppVersion}
AppPublisher=OpenCELST
AppPublisherURL=https://github.com/Yuan0-o/OpenCELST
DefaultDirName={autopf}\OpenCELST
DefaultGroupName=OpenCELST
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
CloseApplications=yes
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
