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
;   staging/tools/*.py           shipping tools and their local module,
;                                copied from tools/ as listed in
;                                docs/PYTHON-SHIPPING.md §2. The window shells out to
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
ArchitecturesAllowed=x64os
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
Source: "staging\tools\sweet_brightness.py"; DestDir: "{app}\tools"; Flags: ignoreversion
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
; Offered only when QEMU is missing or a different version (see
; QemuFound below): open the download page for the pinned installer.
; The installer never downloads an unpinned QEMU, and never installs
; QEMU silently — that step needs admin and is the user's explicit choice.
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
  { The QEMU version the installer accepts (docs/PACKAGING.md §5).
    It must stay in step with QemuInstaller and windows-smoke.yml's
    QEMU_SHA512 — the version check below compares against this one
    string, so a pin change is one edit here. }
  PinnedQemuVersion = '11.1.0';

{ First line of a text file, '' when the file cannot be read.
  Both writers here (the `where` probe and the `--version` probe)
  emit CRLF, and a file with no newline at all is one line. }
function FirstLineOfFile(const Path: String): String;
var
  Raw: AnsiString;
  Content: String;
begin
  Result := '';
  { LoadStringFromFile declares its output as `var S: AnsiString`, so
    a String variable passed by reference does not compile
    (issue #34) — read into AnsiString and decode. Both writers emit
    ASCII for what the installer consumes (the `where` path and the
    `QEMU emulator version ...` line), so the system ANSI code page
    conversion below is exact for that content. }
  if LoadStringFromFile(Path, Raw) then
  begin
    Content := Raw;
    if Pos(#13#10, Content) > 0 then
      Result := Copy(Content, 1, Pos(#13#10, Content) - 1)
    else if Pos(#10, Content) > 0 then
      Result := Copy(Content, 1, Pos(#10, Content) - 1)
    else
      Result := Content;
    Result := Trim(Result);
  end;
end;

{ The QEMU binary the launcher will select, in the same order
  qemu-sweet.py's find_qemu does (docs/PACKAGING.md §5): the
  QEMU_SYSTEM_AARCH64 env var, PATH, then the launcher's fallback
  directories — the native x64 Program Files QEMU and qemu
  (commonpf64), C:\Program Files\QEMU, D:\QEMU and D:\qemu.
  '' when none of them names an existing binary. The PATH branch
  reads the `where` output back — checking only that the file
  exists would lose the path the version check needs. Issue #28:
  the old shape checked the default directory before PATH and
  never looked in the fallback directories at all, so a pinned
  QEMU under D:\QEMU read as missing and Setup offered a redundant
  download. Issue #37: the native probes use commonpf64, not pf —
  Setup runs in 32-bit install mode by default, so pf is the x86
  Program Files path and would select an old x86 QEMU before the
  native one. }
function ResolveQemuPath(): String;
var
  EnvPath, WhereOut, Candidate, OverrideDirs, Dir, ProbeLog: String;
  ResultCode, SepAt: Integer;
  UseOverride: Boolean;
begin
  Result := '';
  EnvPath := GetEnv('QEMU_SYSTEM_AARCH64');
  if (EnvPath <> '') and FileExists(EnvPath) then
  begin
    Result := EnvPath;
  end;
  if Result = '' then
  begin
    WhereOut := ExpandConstant('{tmp}\qemu-where.txt');
    if Exec(ExpandConstant('{cmd}'), '/c where qemu-system-aarch64.exe > "' + WhereOut + '"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    begin
      if (ResultCode = 0) and FileExists(WhereOut) then
      begin
        Candidate := FirstLineOfFile(WhereOut);
        if Candidate <> '' then
        begin
          Result := Candidate;
        end;
      end;
    end;
  end;
  { Test hook (issue #37): SWEET_QEMU_PROBE_DIRS, when set, is a
    semicolon-separated list of fallback directories probed left to
    right in place of the built-in list below. It lets the packaging
    suite exercise the real probe loop with synthetic native and x86
    directories instead of an old x86 QEMU under a system path; with
    the variable unset the built-in list is the only probe, unchanged. }
  OverrideDirs := GetEnv('SWEET_QEMU_PROBE_DIRS');
  UseOverride := OverrideDirs <> '';
  if (Result = '') and UseOverride then
  begin
    while OverrideDirs <> '' do
    begin
      SepAt := Pos(';', OverrideDirs);
      if SepAt > 0 then
      begin
        Dir := Copy(OverrideDirs, 1, SepAt - 1);
        Delete(OverrideDirs, 1, SepAt);
      end
      else
      begin
        Dir := OverrideDirs;
        OverrideDirs := '';
      end;
      if (Dir <> '') and (Result = '') and
         FileExists(Dir + '\qemu-system-aarch64.exe') then
        Result := Dir + '\qemu-system-aarch64.exe';
    end;
  end;
  { Launcher fallback directories, in the launcher's order
    (tools/qemu-sweet.py find_qemu). commonpf64 is the native x64
    Program Files path, so a non-default Program Files location is
    covered too (issue #37: pf would be the x86 path, since Setup
    runs in 32-bit install mode by default); the hard-coded
    C:\Program Files\QEMU covers the layout where Program Files
    lives on C: regardless of the configured value. D:\QEMU and
    D:\qemu are the launcher's last resorts. }
  if (not UseOverride) and (Result = '') then
  begin
    if FileExists(ExpandConstant('{commonpf64}\QEMU\qemu-system-aarch64.exe')) then
    begin
      Result := ExpandConstant('{commonpf64}\QEMU\qemu-system-aarch64.exe');
    end;
    if (Result = '') and FileExists(ExpandConstant('{commonpf64}\qemu\qemu-system-aarch64.exe')) then
    begin
      Result := ExpandConstant('{commonpf64}\qemu\qemu-system-aarch64.exe');
    end;
    if (Result = '') and FileExists('C:\Program Files\QEMU\qemu-system-aarch64.exe') then
    begin
      Result := 'C:\Program Files\QEMU\qemu-system-aarch64.exe';
    end;
    if (Result = '') and FileExists('D:\QEMU\qemu-system-aarch64.exe') then
    begin
      Result := 'D:\QEMU\qemu-system-aarch64.exe';
    end;
    if (Result = '') and FileExists('D:\qemu\qemu-system-aarch64.exe') then
    begin
      Result := 'D:\qemu\qemu-system-aarch64.exe';
    end;
  end;
  { Test hook (issue #37): SWEET_QEMU_PROBE_LOG, when set, names a file
    that receives the path just selected (empty when nothing matched).
    Unset, no file is written and Setup behaves exactly as before. }
  ProbeLog := GetEnv('SWEET_QEMU_PROBE_LOG');
  if ProbeLog <> '' then
    SaveStringToFile(ProbeLog, Result, False);
end;

{ True when the binary at Path reports the pinned version.
  `qemu-system-aarch64.exe --version` prints
  "QEMU emulator version 11.1.0 (...)" on its first line, so the
  check looks for the version inside that line instead of an exact
  match — the parenthetical build tag differs between installers.
  A binary that cannot run, or prints nothing, is not the pinned one. }
function QemuVersionIsPinned(const Path: String): Boolean;
var
  VersionOut: String;
  ResultCode: Integer;
begin
  Result := False;
  VersionOut := ExpandConstant('{tmp}\qemu-version.txt');
  if Exec(ExpandConstant('{cmd}'), '/c ""' + Path + '" --version > "' + VersionOut + '"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    if (ResultCode = 0) and FileExists(VersionOut) then
      Result := Pos(PinnedQemuVersion, FirstLineOfFile(VersionOut)) > 0;
  end;
end;

{ The prerequisite is met only when the QEMU the launcher would
  select is the pinned version (docs/PACKAGING.md §5). A QEMU 10.x
  binary used to count as "found" and silently suppress both the
  download offer and the startup warning — issue #25. }
function QemuFound(): Boolean;
var
  Path: String;
begin
  Path := ResolveQemuPath();
  Result := (Path <> '') and QemuVersionIsPinned(Path);
end;

function QemuMissing(): Boolean;
begin
  Result := not QemuFound();
end;

function InitializeSetup(): Boolean;
var
  FreeMB, TotalMB: Cardinal;
  DataDrive: String;
  QemuPath: String;
begin
  Result := True;
  { Test hook (issue #37): when a probe log is requested, answer only
    the probe and stop before Setup copies a file, creates a Start-menu
    entry or registers an uninstaller. ResolveQemuPath writes the path
    it selected to that log. Production runs leave the variable unset. }
  if GetEnv('SWEET_QEMU_PROBE_LOG') <> '' then
  begin
    QemuPath := ResolveQemuPath();
    Result := False;
    Exit;
  end;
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
  // QEMU prerequisite: warn, do not block. The runner refuses to promise
  // a boot until QEMU is there (docs/PACKAGING.md §5); the first-run
  // wizard checks again, and the installer offers the pinned download
  // (the "getqemu" task above) instead of failing obscurely. The
  // SHA-512 to check the download against is {#QemuSha512} — the same
  // value windows-smoke.yml pins. A QEMU of the wrong version gets
  // the same offer, and the warning says so instead of claiming
  // QEMU is missing — issue #25.
  QemuPath := ResolveQemuPath();
  if QemuPath = '' then
  begin
    MsgBox('QEMU was not found on this machine (checked ' +
      'QEMU_SYSTEM_AARCH64, qemu-system-aarch64.exe on PATH, and ' +
      'the launcher fallback directories, including D:\QEMU and ' +
      'D:\qemu). ' +
      'Sweet Runner will install, but it cannot boot anything until ' +
      'the pinned QEMU 11.1.0 installer is installed: ' +
      '{#QemuInstaller} — download it from {#QemuDownloadUrl} and ' +
      'check the SHA-512 against {#QemuSha512}. The first-run wizard ' +
      'checks again before it builds an image.',
      mbInformation, MB_OK);
  end
  else if not QemuVersionIsPinned(QemuPath) then
  begin
    MsgBox('The QEMU on this machine is not the pinned version. '
      + 'Sweet Runner needs QEMU 11.1.0, and the binary it would use is '
      + QemuPath + '. Sweet Runner will install, but it cannot boot '
      + 'anything until the pinned QEMU 11.1.0 installer is installed: '
      + '{#QemuInstaller} — download it from {#QemuDownloadUrl} and '
      + 'check the SHA-512 against {#QemuSha512}. The first-run wizard '
      + 'checks again before it builds an image.',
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
