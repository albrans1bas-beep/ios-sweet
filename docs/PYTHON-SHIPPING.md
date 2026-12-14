# How the Python tools ship — spike plan & recommendation (M3 / W6)

Design note for the PROGRESS.md item "Packaging + installer + GPLv2
notices" (M3 v1.0 Windows product), answering the open question in
`docs/PACKAGING.md` §5: freeze the tools or bundle an embedded
runtime. Status: **spike plan written 2026-12-02; the spike itself
has not run** — there is no Windows host here, no frozen build has
been produced, and no decision has been taken. The recommendation in
§5 is the spike's hypothesis to confirm, not a decision already made.
Last checked 2026-12-02.

## The question (from `docs/PACKAGING.md` §5)

The WinUI 3 runner shells out to the Python tools, and a user's
Windows machine does not necessarily have Python. The installer must
ship the tools in a form that runs without the user installing Python
first. `docs/PACKAGING.md` lists two options, in order of preference:
(1) freeze the tools into single-file executables (PyInstaller or
equivalent); (2) bundle an embedded Python runtime (`python-embed`)
and ship the `.py` files against it. "Decide with a one-day spike on
the user's machine before the installer is built; do not guess, and
do not ship an installer that assumes Python is already installed."

## What actually ships — the inventory (repo HEAD, `main`, 2026-12-02)

Verified by scanning every file under `tools/` and tracing how the
tools call each other:

- 50 `.py` files under `tools/` (606 KiB total). **Zero third-party
  imports** — everything is standard library. The only GUI import in
  the whole tree is `tkinter`, in exactly two files
  (`tools/sweet-runner-ui.py`, `tools/sweet-osk.py`).
- Shipping set — the tools the WinUI 3 window invokes on Windows,
  directly or transitively:
  `qemu-sweet.py` (36 KiB), `sweetctl.py` (24 KiB),
  `sweet-rollback.py`, `sweet-settings.py`, `sweet-input.py`,
  `sweet-keys.py`, `sweet-shot.py`, `sweet-runner.py`,
  `sweet-log-bundle.py`, `sweet-reset.py`. Ship `sweet_brightness.py`
  alongside them for `sweet-shot.py`.
- Not in the shipping set:
  - `sweet-runner-ui.py` + `sweet-osk.py` — the Tkinter prototype
    window and on-screen keyboard. Dev-only: the v1.0 window is
    WinUI 3 (`docs/LAUNCHER-UI.md`), so the prototype never ships in
    the installer.
  - `sweet-dmgs.py`, `sweet-dsc-patch.py`, `sweet-root-tweaks.py`,
    `mkadt.py`, `mkpayload.py`, `adt.py`, `patch-*.py` — image-build
    tools. They run in CI or under WSL2 on the user's machine
    (`docs/IPSW-WIZARD.md`), never as Windows Python.
  - CI-only tools: `sweet-metric-gate.py`, `sweet-app-check.py`,
    `sweet-soak-report.py`, `sweet-boot-report.py`,
    `sweet-artifact-prune.py`, `sweet-idl.py`,
    `sweet-sandbox-review.py`, `xnu-cc.py`, `check-exports.py`,
    plus the `test_*.py` suites.
- External binaries the tools shell out to — unchanged by any option,
  and not covered by this decision: `qemu-system-aarch64`,
  `qemu-img`, `gh`, `wsl`, `ipsw`, `curl`. The shipping decision
  covers only the Python tools, not these.
- CI pins Python 3.12 (`.github/workflows/windows-smoke.yml`,
  `actions/setup-python@v5`, `python-version: '3.12'`). The spike
  pins 3.12 too, so the shipped runtime is the one CI already tests.

## The constraint that decides it — sibling dispatch

`sweetctl.py`, `sweet-runner.py`, `sweet-runner-ui.py` and
`sweet-osk.py` invoke sibling tools as `[sys.executable, <sibling
.py>]` (verified in repo HEAD). Three consequences:

1. **Embeddable Python needs zero code changes.** `sys.executable`
   is the bundled `python.exe`, the `.py` files ship as files, and
   the dispatch works exactly as it does today.
2. **Any freeze needs a dispatch rewrite.** In a frozen exe,
   `sys.executable` is the exe itself and the sibling `.py` files do
   not exist as files. Each tool would need a shim mapping a sibling
   name to a sibling exe, in four tools (`sweetctl.py`,
   `sweet-runner.py`, `sweet-runner-ui.py`, `sweet-osk.py`). That
   rewrite — not the build itself — is the main cost of freezing.
3. **Spawn frequency makes startup cost a first-class criterion.**
   The window spawns short-lived tools per user action (`sweetctl
   tap` → `sweet-input.py`; each on-screen-keyboard key press →
   `sweet-keys.py KEY`; one `sweet-shot.py` per screenshot), so
   per-spawn startup is paid constantly. `qemu-sweet.py` is the
   exception: one spawn per boot, long-lived, so its startup cost
   does not matter. A packaging mode that extracts itself on every
   launch fails this criterion even if a single launch looks fine.

## Options compared (facts checked 2026-12-02)

| Option | How it runs | For | Against |
| --- | --- | --- | --- |
| **PyInstaller `--onedir`** (6.18.0, 2026-01-13; Python 3.8–3.14) | Each tool + its own interpreter + stdlib in a folder; exe starts from the folder | No Python assumed; files inspectable; lower antivirus false-positive rate than onefile; bundles Tcl/Tk automatically, so it can freeze the Tkinter prototype too | Each `--onedir` build carries its own interpreter + stdlib (~10–20 MB per tool) — 10 tools means ~10 runtimes unless a single `.spec` with multiple EXE targets + one shared COLLECT is written (custom build work, not the default); needs the dispatch rewrite (§3); must be built on Windows (PyInstaller is not a cross-compiler) |
| **PyInstaller `--onefile`** (same 6.18.0) | One exe per tool, self-extracts to a temp dir on every launch | Single file per tool, easy to copy | Self-extraction on every launch (7–30 s reported for larger apps) is paid on every keystroke/tap spawn — fails §3.3; higher antivirus false-positive rate (the self-extracting stub looks like a dropper); same dispatch rewrite; same per-tool runtime duplication |
| **Embeddable Python 3.12** (`python-3.12.x-embed-amd64.zip`, ~10.5 MB for 3.12.0) | One shared `python.exe` + the 10 `.py` files next to it | Zero code change (§3.1); one runtime shared by all tools — ~10.6 MB total (10.5 MB runtime + 106 KiB tools); per-spawn cost is plain `python.exe` startup; tools ship as readable `.py` files, so an update replaces one file and a support fix can be shipped as a file, not a rebuild | No Tcl/Tk (and no pip, no docs) in the package — the Tkinter prototype cannot run under it (acceptable: it is dev-only; if a Tkinter tool ever needs to ship, freeze just that one tool with PyInstaller); the `.pth` isolation must be verified, not assumed (see spike step 2) |
| **Nuitka `--standalone`** (4.4, 2026-11-26) | Compiles each tool to C, then to a native exe + embedded CPython | True native binaries; AGPL-3.0+ with a runtime exception for compiled output, so the licence does not carry over to what ships (record it, not a blocker) | Needs MSVC on the build machine; 5–30 min builds; same dispatch rewrite as PyInstaller; no benefit here — the tools are I/O-bound (QMP sockets, subprocess, file copies), not CPU-bound, so compiling them buys no speed the user can feel |
| **zipapp (`.pyz`)** | One archive of the `.py` files | Single file, stdlib-only | **Rejected outright**: a `.pyz` still needs an installed interpreter on the user's machine — the exact thing the installer must not assume |

## Recommendation (to confirm in the spike)

**Embeddable Python 3.12 + the `.py` files, for v1.0.** Reasons: zero
code change; one shared runtime (~10.6 MB total) instead of N frozen
runtimes; per-spawn cost is plain `python.exe` startup; updates
replace single `.py` files; the shipped `.py` files are the same
files CI tests. Fallback if the spike finds a blocker: PyInstaller
`--onedir` with a single shared-COLLECT `.spec`. Rejected:
`--onefile` (per-spawn extraction + antivirus), Nuitka (build cost,
no benefit for I/O-bound tools), zipapp (assumes Python).

## The spike — exact steps on the user's machine

One day, on the user's Windows machine (not CI — the point is the
real target: real Defender verdicts, real cold-start times). Pin
versions first, then run both arms and record the numbers in §7.

1. **Pin versions.** `python-3.12.x-embed-amd64.zip` — latest 3.12
   patch at spike time, SHA-256 verified against python.org.
   PyInstaller 6.18.0 in a venv on the same machine, for the
   comparison build only.
2. **Embeddable arm.** Extract the zip to `C:\spike\python-embed`;
   copy the shipping Python files next to `python.exe`; confirm the
   `python312._pth` file leaves the tools importable (it lists `.`
   by default — verify, do not assume). Then run, from that
   directory:
   - `python.exe qemu-sweet.py --help` — prints the launcher help.
   - `python.exe sweet-settings.py --file <good> validate` and the
     bad-file refusal (same two files the windows-smoke job uses).
   - `python.exe sweetctl.py status` with no monitor — exit code
     and message must match the full-Python run.
   - `python.exe -c "import tkinter"` — must fail (expected: no
     Tcl/Tk in the package; records the boundary, not a bug).
   - Time 20 sequential spawns of `sweet-settings.py qemu-args`
     and record the median per-spawn cost.
3. **Freeze arm (comparison only).** `pyinstaller --onedir
   sweet-settings.py` and `pyinstaller --onefile
   sweet-settings.py`; record dist size + cold-start time for
   both; run a Windows Defender quick scan on both outputs and
   record the verdicts. Confirm the frozen `sweetctl` cannot reach
   its siblings (expected failure — the dispatch rewrite does not
   exist yet; record it, do not fix it in the spike).
4. **Tkinter check (informational).** PyInstaller `--onedir
   sweet-osk.py` should start under xvfb-equivalent conditions on
   Windows (a window appears); this only matters if a Tkinter tool
   ever needs to ship.
5. **Record.** Append a "Spike results" section to this doc with the
   table: exact versions, embeddable sizes, median per-spawn cost,
   frozen sizes + cold starts, Defender verdicts. Then the owner
   picks. The recommendation in §5 stands unless a number in that
   table contradicts it.

Pass criteria for the embeddable arm: all 10 shipping tools run with
zero code changes; median per-spawn cost < 1 s; total shipped size
< 25 MB (runtime + tools). If the embeddable arm fails any line,
fall back to the PyInstaller `--onedir` + shared-COLLECT plan and
re-spike that before the installer is built.

## Stop rule

Do not build the installer until the spike has run on the user's
machine and §7 records the results. Do not ship an installer that
assumes Python is installed, and do not freeze a tool without the
dispatch shim — a frozen `sweetctl` that cannot find its siblings is
a broken runner, not a shipped one.

## Open questions (after this note)

1. Exact 3.12 patch version to pin — decide at spike time. CI pins
   3.12, so any 3.12.x works, but the installer must name the exact
   one (and its SHA-256).
2. Signing: the bundled `python.exe` is already signed by the Python
   Software Foundation — confirm the signature survives the Inno
   Setup packaging, and record whose signature the user sees if Inno
   re-signs.
3. Runtime updates: a Python security update means a new installer,
   not a `.py` swap — say so in the release notes when v1.0 ships.
4. The settings version field (`docs/PACKAGING.md` open question 5)
   is still open and unrelated to this note — add it to
   `sweet-settings.py` before the first update ships.

## Sources

- `tools/` inventory + sibling-dispatch pattern: repo HEAD `main`,
  verified 2026-12-02 (50 `.py` files, stdlib only, `[sys.executable,
  <sibling>.py]` in `sweetctl.py`, `sweet-runner.py`,
  `sweet-runner-ui.py`, `sweet-osk.py`; shipping set 106 KiB)
- `docs/PACKAGING.md` §5 (the open question), `docs/LAUNCHER-UI.md`
  (WinUI 3 window, stop rule), `.github/workflows/windows-smoke.yml`
  (Python 3.12)
- PyInstaller 6.18.0, released 2026-01-13, Python 3.8–3.14 (PyPI);
  onefile 7–30 s vs onedir 1–4 s startup, antivirus notes
  (PyInstaller guides, 2026)
- `python-3.12.0-embed-amd64.zip`, 10.52 MiB (python.org mirror
  listing); embeddable package excludes Tcl/Tk, pip and docs, and is
  isolated via the `._pth` file (python.org Windows docs)
- Nuitka 4.4, released 2026-11-26, AGPL-3.0+ with a runtime exception
  for compiled output (Wikipedia / Nuitka docs)
