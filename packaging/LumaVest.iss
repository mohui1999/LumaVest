[Setup]
AppName=LumaVest
AppVersion=0.1.0
DefaultDirName={autopf}\LumaVest
DefaultGroupName=LumaVest
OutputDir=..\dist_pkg
OutputBaseFilename=LumaVest-Setup
Compression=lzma
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "..\dist\LumaVest\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LumaVest"; Filename: "{app}\LumaVest.exe"
Name: "{autodesktop}\LumaVest"; Filename: "{app}\LumaVest.exe"
