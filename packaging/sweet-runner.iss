; Sweet Runner installer — Inno Setup script (M3 / W6, docs/PACKAGING.md)
;
; Status: script written 2026-12-03; it has NOT been compiled yet.
; Compiling needs the release staging inputs (see below) plus the WinUI 3
; window (docs/LAUNCHER-UI.md), which is still the v1.0 target — the
; Tkinter prototype (tools/sweet-runner-ui.py) never ships. Until then
; this script is the installer contract, pinned by
; tools/test_sweet_packaging.py, not a shippable build.
;
; Build: iscc /DAppVersion=<tag without the leading v>
;        /DForkCommit=<ios-sweet-qemu tag or commit>
;        packaging/sweet-runner.iss
;   - AppVersion comes from the git tag v0.x.y (docs/PACKAGING.md §9):
;     the tag is the version the installer reports, the About box shows,
;     and the written offer names. A binary whose source commit cannot
;     be named is not shippable.
;   - ForkCommit names the exact ios-sweet-qemu tag/commit the QEMU
;     binary was built from (docs/LICENSING.md). The build FAILS if it
;     is empty — see the #if guard below. It is empty today because no
;     Windows build of the fork exists yet (docs/PACKAGING.md §5).
;
; Staging contract — the release build stages these under
; packaging/staging/ before running iscc. Nothing here is fetched from
; the network at install time except the pinned QEMU offer (§5):
;   staging/SweetRunner.exe      the WinUI 3 window (build output)
;   staging/tools/*.py           the 10 shipping tools, copied from
;                                tools/ — the exact set in
;                                docs/PYTHON-SHIPPING.md §2 (106 KiB,
;                                stdlib only). The window shells out to
;                                them; it never re-implements them.
;   staging/LICENSES/*.txt       the six files docs/LICENSING.md §3
;                                requires: GPLv2.txt, BSD-0-dynarmic.txt,
;                                BSD-3-lzfse.txt, GPLv2-apfs-fuse.txt,
;                                NOTICE.txt, GPLv2-OFFER.txt. The
;                                installer does not ship without them.
;   staging/python-embed/        the embeddable Python 3.12 runtime
;                                (docs/PYTHON-SHIPPING.md: the spike
;                                hypothesis — embeddable Python 3.12 +
;                                the .py files, zero code change). The
;                                spike itself still has to run on the
;                                user's machine; if it finds a blocker
;                                the fallback is PyInstaller --onedir
;                                and this section changes with it.
;
; Signing: NEVER in CI. The installer is signed only on the owner's
; machine, with Mohamed's key (RSA 4096, key ID 43142DDDF524E033,
; fingerprint 9A433AEE78EDD38218A5C6B843142DDDF524E033 —
; docs/LICENSING.md). There is deliberately no active SignTool line
; in this script; the signer adds it on the signing machine.

#ifndef AppVersion
#define AppVersion "0.1.0"
#endif
#ifndef ForkCommit
#define ForkCommit ""
#endif
#define QemuInstaller "qemu-w64-setup-20260811.exe"
#define QemuSha512 "5bcf9eed634e8575a37b74f445af41a2fe4106da512d0c30c368301d4c105037fdfab40a5287367a28a957624cddebbc8c07e16c88ab6634f554cdf3d16bf543"
#define QemuDownloadUrl "https://qemu.weilnetz.de/w64/qemu-w64-setup-20260811.exe"

#if ForkCommit == ""
  #error "ForkCommit is empty: name the exact ios-sweet-qemu tag/commit the QEMU binary was built from (docs/LICENSING.md). A fork binary whose source commit cannot be named is not shippable."
#endif

[Setup]
AppName=Sweet Runner
AppVersion={#AppVersion}
AppVerName=Sweet Runner {#AppVersion}
AppPublisher=Mohamed Ahmed
DefaultDirName={localappdata}\Programs\Sweet Runner
DefaultGroupName=Sweet Runner
; Per-user install, no admin for the runner itself (docs/PACKAGING.md §4).
; The only step that may need admin is the QEMU prerequisite, and that is
; a separate, explicit prompt — never a silent elevation.
PrivilegesRequired=lowest
; v1.0 is x64 Windows only. ARM64 Windows is track B (docs/PLAN-V2.md §4)
; and waits on a boot test there; do not widen this until that lands.
ArchitecturesAllowed=x64compatible
OutputDir=..\release
OutputBaseFilename=SweetRunner-{#AppVersion}-setup
Compression=lzma2
SolidCompression=yes
; No auto-update, no telemetry, no crash reporter (docs/LAUNCHER-UI.md).
; The log bundle is the support channel.

[Files]
; The window. Does not exist yet — WinUI 3 is the v1.0 target.
Source: "staging\SweetRunner.exe"; DestDir: "{app}"; Flags: ignoreversion
; The shipping tools (docs/PYTHON-SHIPPING.md §2). Stdlib only, so the
; embeddable runtime below is all they need. The .py files ship as files
; next to python.exe, so an update replaces one file, not a rebuild.
Source: "staging\tools\qemu-sweet.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweetctl.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-rollback.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-settings.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-input.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-keys.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-shot.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-runner.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-log-bundle.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "staging\tools\sweet-reset.py"; DestDir: "{app}\tools"; Flags: ignoreversion
; The embeddable Python 3.12 runtime (docs/PYTHON-SHIPPING.md). One
; shared runtime for all ten tools (~10.5 MB), no Python assumed on the
; user's machine. The Tkinter prototype cannot run under it (no Tcl/Tk)
; — acceptable, it is dev-only and never ships.
Source: "staging\python-embed\*"; DestDir: "{app}\python-embed"; Flags: ignoreversion recursesubdirs createallsubdirs
; The licence texts (docs/LICENSING.md §3). All six, or the installer
; does not ship — the release audit checklist fails on any missing line.
Source: "staging\LICENSES\GPLv2.txt"; DestDir: "{app}\LICENSES"; Flags: ignoreversion
Source: "staging\LICENSES\BSD-0-dynarmic.txt"; DestDir: "{app}\LICENSES"; Flags: ignoreversion
Source: "staging\LICENSES\BSD-3-lzfse.txt"; DestDir: "{app}\LICENSES"; Flags: ignoreversion
Source: "staging\LICENSES\GPLv2-apfs-fuse.txt"; DestDir: "{app}\LICENSES"; Flags: ignoreversion
Source: "staging\LICENSES\NOTICE.txt"; DestDir: "{app}\LICENSES"; Flags: ignoreversion
Source: "staging\LICENSES\GPLv2-OFFER.txt"; DestDir: "{app}\LICENSES"; Flags: ignoreversion

[Dirs]
; Per-user data — never inside the program directory, so an upgrade or
; uninstall cannot take it by accident (docs/PACKAGING.md §4). The
; images are hours of work (build + first boot); uninsneveruninstall
; keeps them when the program is removed. settings.json lives here too
; (the one file sweet-settings.py reads).
Name: "{localappdata}\SweetRunner\images"; Flags: uninsneveruninstall
Name: "{localappdata}\SweetRunner\overlays"; Flags: uninsneveruninstall
Name: "{localappdata}\SweetRunner\snapshots"; Flags: uninsneveruninstall
Name: "{localappdata}\SweetRunner\rundirs"; Flags: uninsneveruninstall
Name: "{localappdata}\SweetRunner\log-bundles"; Flags: uninsneveruninstall

[Icons]
Name: "{group}\Sweet Runner"; Filename: "{app}\SweetRunner.exe"
Name: "{group}\Licences"; Filename: "{app}\LICENSES\NOTICE.txt"

[Tasks]
; Offered only when QEMU is missing (see CheckQemuMissing below): open
; the download page for the pinned installer. The installer never
; downloads an unpinned QEMU, and never installs QEMU silently — that
; step needs admin and is the user's explicit choice.
Name: "getqemu"; Description: "Open the download page for the pinned QEMU 11.1.0 installer (qemu-w64-setup-20260811.exe)"; GroupDescription: "QEMU prerequisite"; Flags: checkedonce; Check: QemuMissing

[Run]
Filename: "{#QemuDownloadUrl}"; Description: "Open the QEMU download page"; Flags: shellexec runascurrentuser postinstall skipifsilent unchecked; Tasks: getqemu

[Code]
const
  { The wizard refuses to promise a build on a volume with < 20 GB free
    (docs/IPSW-WIZARD.md); the installer applies the same check to the
    data drive before installing, and states the number instead of
    failing obscurely. GetSpaceOnDisk reports megabytes. }
  MinFreeMB = 20480; { 20 GB }

function QemuFound(): Boolean;
var
  EnvPath, WhereOut: String;
  ResultCode: Integer;
begin
  { Same check qemu-sweet.py does (docs/IPSW-WIZARD.md): the
    QEMU_SYSTEM_AARCH64 env var, or qemu-system-aarch64.exe on PATH. }
  EnvPath := GetEnv('QEMU_SYSTEM_AARCH64');
  if (EnvPath <> '') and FileExists(EnvPath) then
  begin
    Result := True;
    Exit;
  end;
  { The pinned installer's default directory (windows-smoke.yml). }
  if FileExists('C:\Program Files\qemu\qemu-system-aarch64.exe') then
  begin
    Result := True;
    Exit;
  end;
  WhereOut := ExpandConstant('{tmp}\qemu-where.txt');
  if Exec(ExpandConstant('{cmd}'), '/c where qemu-system-aarch64.exe > "' + WhereOut + '"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    if (ResultCode = 0) and FileExists(WhereOut) then
    begin
      Result := True;
      Exit;
    end;
  end;
  Result := False;
end;

function QemuMissing(): Boolean;
begin
  Result := not QemuFound();
end;

function InitializeSetup(): Boolean;
var
  FreeMB, TotalMB: Cardinal;
  DataDrive: String;
begin
  Result := True;
  { Disk budget first: refuse plainly, naming the number, before any
    file is copied. }
  DataDrive := ExtractFileDrive(ExpandConstant('{localappdata}'));
  if GetSpaceOnDisk(DataDrive + '\', True, FreeMB, TotalMB) then
  begin
    if FreeMB < MinFreeMB then
    begin
      MsgBox('Sweet Runner needs at least 20 GB free on ' + DataDrive +
        ' (the image build alone takes ~15 GB, plus overlays and ' +
        'snapshots). This drive has ' + IntToStr(FreeMB) + ' MB free. ' +
        'Free some space and run the installer again.',
        mbError, MB_OK);
      Result := False;
      Exit;
    end;
  end;
  { QEMU prerequisite: warn, do not block. The runner refuses to promise
    a boot until QEMU is there (docs/PACKAGING.md §5); the first-run
    wizard checks again, and the installer offers the pinned download
    (the "getqemu" task above) instead of failing obscurely. The
    SHA-512 to check the download against is {#QemuSha512} — the same
    value windows-smoke.yml pins. }
  if not QemuFound() then
  begin
    MsgBox('QEMU was not found on this machine (checked ' +
      'QEMU_SYSTEM_AARCH64 and qemu-system-aarch64.exe on PATH). ' +
      'Sweet Runner will install, but it cannot boot anything until ' +
      'the pinned QEMU 11.1.0 installer is installed: ' +
      '{#QemuInstaller} — download it from {#QemuDownloadUrl} and ' +
      'check the SHA-512 against {#QemuSha512}. The first-run wizard ' +
      'checks again before it builds an image.',
      mbInformation, MB_OK);
  end;
end;

function InitializeUninstall(): Boolean;
begin
  { Uninstall removes the program directory and the Start-menu entry
    (docs/PACKAGING.md §7). It keeps %LOCALAPPDATA%\SweetRunner by
    default — the images are hours of work and the IPSW cache is the
    user's own file. Deleting them is an explicit checkbox the
    uninstaller offers; that checkbox does not exist yet (the WinUI 3
    window owns the uninstall flow) so today nothing deletes them. }
  Result := True;
end;
