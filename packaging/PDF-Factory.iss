[Setup]
AppId={{458E779D-C441-46CB-BC8E-878B1B1DAA2A}
AppName=PDF Factory
AppVersion={#Version}
AppPublisher=PDF Factory
AppPublisherURL=https://github.com/zyh753/pdf-factory
DefaultDirName={localappdata}\PDF Factory
DefaultGroupName=PDF Factory
AllowNoIcons=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
PrivilegesRequired=lowest
WizardStyle=modern
SetupLogging=yes
SourceDir=..
OutputDir=release
OutputBaseFilename=PDF-Factory-{#Version}-Windows-x64-Setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayName=PDF Factory

[Files]
Source: "src\pdf_factory\*.py"; DestDir: "{app}\src\pdf_factory"; Flags: ignoreversion
Source: "src\pdf_factory\settings.toml"; DestDir: "{app}\src\pdf_factory"; Flags: ignoreversion
Source: ".env.example"; DestDir: "{app}"; Flags: ignoreversion
Source: ".python-version"; DestDir: "{app}"; Flags: ignoreversion
Source: "pyproject.toml"; DestDir: "{app}"; Flags: ignoreversion
Source: "uv.lock"; DestDir: "{app}"; Flags: ignoreversion
Source: "Start_GUI.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "Install.cmd"; DestDir: "{app}"; Flags: ignoreversion
Source: "Setup_Runtime.ps1"; DestDir: "{app}"; Flags: ignoreversion
Source: "DEPLOY.md"; DestDir: "{app}"; Flags: ignoreversion

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[Icons]
Name: "{group}\PDF Factory"; Filename: "{app}\Start_GUI.cmd"; Parameters: "--core-only"; WorkingDir: "{app}"
Name: "{group}\Install MinerU and XeLaTeX"; Filename: "{app}\Install.cmd"; WorkingDir: "{app}"
Name: "{autodesktop}\PDF Factory"; Filename: "{app}\Start_GUI.cmd"; Parameters: "--core-only"; WorkingDir: "{app}"; Tasks: desktopicon

[Messages]
FinishedLabel=Open PDF Factory from the Start menu. The first launch needs Internet access to install Python and OCR dependencies.
