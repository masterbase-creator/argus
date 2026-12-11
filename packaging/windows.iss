; Inno Setup script for Argus-Windows-Setup.exe. Built by packaging/build.py on Windows.
; Installs for the current user only (no administrator rights), with a Start menu and optional desktop shortcut.

#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6C2F4D0E-8B7A-4E57-9A39-5D0B0A7E1A21}
AppName=Argus
AppVersion={#Version}
AppPublisher=Argus
DefaultDirName={localappdata}\Programs\Argus
DefaultGroupName=Argus
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputBaseFilename=Argus-Windows-Setup
SetupIconFile=argus.ico
UninstallDisplayIcon={app}\Argus.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Argus"; Filename: "{app}\Argus.exe"
Name: "{userdesktop}\Argus"; Filename: "{app}\Argus.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Argus.exe"; Description: "Open Argus now"; Flags: nowait postinstall skipifsilent
