; Inno Setup script for Swallowtail (Windows x64).
; Built in CI:  iscc /DAppVersion=x.y.z installer\windows.iss
; Requires the PyInstaller onedir output at dist\swallowtail\.

#ifndef AppVersion
#define AppVersion "0.0.0"
#endif

[Setup]
AppId={{E59A4B09-4490-4658-9B61-A4673DD35B45}
AppName=Swallowtail
AppVersion={#AppVersion}
AppPublisher=OpenPowerShift
; Shown on the installer's licence page; {app}\_internal holds NOTICE.md,
; THIRD_PARTY_NOTICES.md and the third-party licences/.
LicenseFile=..\LICENSE
DefaultDirName={autopf}\Swallowtail
DefaultGroupName=Swallowtail
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=swallowtail-{#AppVersion}-windows-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
UninstallDisplayIcon={app}\swallowtail.exe
ChangesAssociations=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; \
    GroupDescription: "Additional icons:"
Name: "manualicon"; Description: "Create a &manual shortcut"; \
    GroupDescription: "Additional icons:"

[Files]
Source: "..\dist\swallowtail\*"; DestDir: "{app}"; \
    Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; What versions before the rename to Swallowtail installed.
Type: files; Name: "{app}\raptor-studio.exe"
Type: files; Name: "{group}\Raptor Studio.lnk"
Type: files; Name: "{group}\RAPTOR Studio Manual.lnk"
Type: files; Name: "{autodesktop}\Raptor Studio.lnk"
Type: files; Name: "{autodesktop}\RAPTOR Studio Manual.lnk"

[Icons]
Name: "{group}\Swallowtail"; Filename: "{app}\swallowtail.exe"
Name: "{group}\Swallowtail Manual"; \
    Filename: "{app}\swallowtail.exe"; Parameters: "--manual"; \
    Comment: "User guide, reference, keyboard shortcuts and formulas (PDF)"
Name: "{autodesktop}\Swallowtail"; Filename: "{app}\swallowtail.exe"; \
    Tasks: desktopicon
Name: "{autodesktop}\Swallowtail Manual"; \
    Filename: "{app}\swallowtail.exe"; Parameters: "--manual"; \
    Comment: "User guide, reference, keyboard shortcuts and formulas (PDF)"; \
    Tasks: manualicon

[Registry]
; File types: a ProgID per format, then the extension pointing at it. The
; OpenWithProgids entries put Swallowtail under "Open with" for both
; extensions. .rbd is only made the default when no other program owns it, so a
; machine with Raptor 7 keeps its association and Raptor 7 stays available.
Root: HKA; Subkey: "Software\Classes\Swallowtail.rbds"; ValueType: string; ValueData: "Swallowtail model"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Swallowtail.rbds\DefaultIcon"; ValueType: string; ValueData: "{app}\swallowtail.exe,0"
Root: HKA; Subkey: "Software\Classes\Swallowtail.rbds\shell\open\command"; ValueType: string; ValueData: """{app}\swallowtail.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\Swallowtail.rbd"; ValueType: string; ValueData: "Raptor 7 model"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Swallowtail.rbd\DefaultIcon"; ValueType: string; ValueData: "{app}\swallowtail.exe,0"
Root: HKA; Subkey: "Software\Classes\Swallowtail.rbd\shell\open\command"; ValueType: string; ValueData: """{app}\swallowtail.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.rbds"; ValueType: string; ValueData: "Swallowtail.rbds"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.rbds\OpenWithProgids"; ValueType: string; ValueName: "Swallowtail.rbds"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.rbd\OpenWithProgids"; ValueType: string; ValueName: "Swallowtail.rbd"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.rbd"; ValueType: string; ValueData: "Swallowtail.rbd"; Flags: uninsdeletevalue; Check: RbdIsOurs
; The file types that versions before the rename registered.
Root: HKA; Subkey: "Software\Classes\RaptorStudio.rbds"; Flags: deletekey dontcreatekey
Root: HKA; Subkey: "Software\Classes\RaptorStudio.rbd"; Flags: deletekey dontcreatekey
Root: HKA; Subkey: "Software\Classes\.rbds\OpenWithProgids"; ValueType: none; ValueName: "RaptorStudio.rbds"; Flags: deletevalue dontcreatekey
Root: HKA; Subkey: "Software\Classes\.rbd\OpenWithProgids"; ValueType: none; ValueName: "RaptorStudio.rbd"; Flags: deletevalue dontcreatekey

[Run]
Filename: "{app}\swallowtail.exe"; Description: "Launch Swallowtail"; \
    Flags: nowait postinstall skipifsilent

[Code]
{ True when nothing opens .rbd, or this application (under either name) does. }
function RbdIsOurs(): Boolean;
var
  Owner: String;
begin
  Result := (not RegQueryStringValue(HKA, 'Software\Classes\.rbd', '', Owner))
    or (Owner = '') or (Owner = 'Swallowtail.rbd') or (Owner = 'RaptorStudio.rbd');
end;
