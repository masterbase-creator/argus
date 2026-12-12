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
AppPublisherURL=https://github.com/masterbase-creator/argus
AppSupportURL=https://github.com/masterbase-creator/argus/issues
AppUpdatesURL=https://github.com/masterbase-creator/argus/releases/latest
AppComments=Your Personal Digital Workforce
UninstallDisplayIcon={app}\Argus.exe
UninstallDisplayName=Argus
VersionInfoDescription=Argus
VersionInfoProductName=Argus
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
Name: "{group}\Argus"; Filename: "{app}\Argus.exe"; AppUserModelID: "Argus.Desktop"
Name: "{userdesktop}\Argus"; Filename: "{app}\Argus.exe"; Tasks: desktopicon; AppUserModelID: "Argus.Desktop"

[Run]
Filename: "{app}\Argus.exe"; Description: "Open Argus now"; Flags: nowait postinstall skipifsilent
