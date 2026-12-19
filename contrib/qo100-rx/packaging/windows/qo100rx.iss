; Inno Setup script for QO-100 RX (Windows x64)
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#ifndef DistDir
  #define DistDir "..\..\dist\QO-100 RX"
#endif

[Setup]
AppId={{6B8C3E2A-9F41-4D7B-A3C5-0F2E7D1B9A64}
AppName=QO-100 RX
AppVersion={#AppVersion}
AppPublisher=GM0OTB
AppComments=PlutoSDR receiver for QO-100 narrowband digital modes with WSJT-X
DefaultDirName={autopf}\QO-100 RX
DefaultGroupName=QO-100 RX
UninstallDisplayIcon={app}\QO-100 RX.exe
SetupIconFile=qo100rx.ico
OutputDir=..\..\installer
OutputBaseFilename=QO-100-RX-{#AppVersion}-win64-setup
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
InfoAfterFile=AFTER-INSTALL.txt
PrivilegesRequiredOverridesAllowed=dialog

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "AFTER-INSTALL.txt"; DestDir: "{app}"; DestName: "READ ME.txt"

[Icons]
Name: "{group}\QO-100 RX"; Filename: "{app}\QO-100 RX.exe"
Name: "{group}\Read me"; Filename: "{app}\READ ME.txt"
Name: "{group}\Uninstall QO-100 RX"; Filename: "{uninstallexe}"
Name: "{autodesktop}\QO-100 RX"; Filename: "{app}\QO-100 RX.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\QO-100 RX.exe"; Description: "{cm:LaunchProgram,QO-100 RX}"; Flags: nowait postinstall skipifsilent
