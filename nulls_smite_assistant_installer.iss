[Setup]
; --- Podstawowe informacje ---
AppName=Null's Smite Assistant App
AppVersion=1.2.0
AppPublisher=kicpir99
DefaultDirName={autopf}\Null's Smite Assistant
DefaultGroupName=Null's Smite Assistant

; --- Ustawienia pliku wyjściowego ---
OutputDir=Output
OutputBaseFilename=NullsSmiteAssistant_Setup_v1_2_0
Compression=lzma
SolidCompression=yes
SetupIconFile=assets\logo.ico
CloseApplications=yes

; --- WYBÓR JĘZYKA ---
ShowLanguageDialog=yes
LanguageDetectionMethod=none

[Languages]
; Angielski i Polski
Name: "en"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "info_en.rtf"; InfoAfterFile: "after_en.rtf"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"; InfoBeforeFile: "info_pl.rtf"; InfoAfterFile: "after_pl.rtf"

; Francuski, Niemiecki, Hiszpański
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"; InfoBeforeFile: "info_fr.rtf"; InfoAfterFile: "after_fr.rtf"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"; InfoBeforeFile: "info_de.rtf"; InfoAfterFile: "after_de.rtf"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"; InfoBeforeFile: "info_es.rtf"; InfoAfterFile: "after_es.rtf"

; Rosyjski, Ukraiński, Portugalski, Chiński
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"; InfoBeforeFile: "info_ru.rtf"; InfoAfterFile: "after_ru.rtf"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"; InfoBeforeFile: "info_uk.rtf"; InfoAfterFile: "after_uk.rtf"
Name: "pt"; MessagesFile: "compiler:Languages\Portuguese.isl"; InfoBeforeFile: "info_pt.rtf"; InfoAfterFile: "after_pt.rtf"
Name: "zh"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "info_zh.rtf"; InfoAfterFile: "after_zh.rtf"

[Tasks]
; Opcja utworzenia skrótu na pulpicie (zaznaczona domyślnie)
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkablealone

[Files]
Source: "dist\NullsSmiteAssistant\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Null's Smite Assistant"; Filename: "{app}\NullsSmiteAssistant.exe"
Name: "{autodesktop}\Null's Smite Assistant"; Filename: "{app}\NullsSmiteAssistant.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\NullsSmiteAssistant.exe"; Description: "{cm:LaunchProgram,Null's Smite Assistant}"; Flags: nowait postinstall shellexec

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
function InitializeSetup(): Boolean;
var
  ErrorCode: Integer;
begin
  // Wymuszone zamknięcie starej aplikacji w tle przed startem instalatora
  ShellExec('open', 'taskkill.exe', '/F /IM NullsSmiteAssistant.exe', '', SW_HIDE, ewWaitUntilTerminated, ErrorCode);
  Result := True;
end;