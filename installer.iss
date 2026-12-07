[Setup]
AppName=Batch Video-to-Podcast Audio Prep
AppVersion=1.1.0
AppPublisher=Rob Gravelle Software
DefaultDirName={autopf}\Batch Video-to-Podcast Audio Prep
DefaultGroupName=Batch Video-to-Podcast Audio Prep
AllowNoIcons=yes
SetupIconFile=app_icon.ico
UninstallDisplayIcon={app}\Batch Video-to-Podcast Audio Prep.exe
OutputDir=dist
OutputBaseFilename=Batch-Video-to-Podcast-Audio-Prep-v1.1.0-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequiredOverridesAllowed=dialog

[Tasks]
Name: "startmenuicon"; Description: "Create a &Start Menu folder and shortcut"; GroupDescription: "{cm:AdditionalIcons}"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "dist\Batch Video-to-Podcast Audio Prep\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Batch Video-to-Podcast Audio Prep"; Filename: "{app}\Batch Video-to-Podcast Audio Prep.exe"; Tasks: startmenuicon
Name: "{group}\User Guide (PDF)"; Filename: "{app}\_internal\User_Guide.pdf"; Tasks: startmenuicon
Name: "{group}\{cm:UninstallProgram,Batch Video-to-Podcast Audio Prep}"; Filename: "{uninstallexe}"; Tasks: startmenuicon
Name: "{autodesktop}\Batch Video-to-Podcast Audio Prep"; Filename: "{app}\Batch Video-to-Podcast Audio Prep.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Batch Video-to-Podcast Audio Prep.exe"; Description: "{cm:LaunchProgram,Batch Video-to-Podcast Audio Prep}"; Flags: nowait postinstall skipifsilent
