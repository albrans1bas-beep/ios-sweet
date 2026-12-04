#!/usr/bin/env python3
"""Tests for the M0 gate job in .github/workflows/rootfs.yml (W9, issue #1).

The gate is the only thing standing between a snapshot and M0: PASS, and
it has never run â€” rootfs.yml is dispatch-only, so no run has exercised
it yet. A rename in one job but not the other would waste a whole
dispatched run (the image job takes the better part of an hour) and the
three-day snapshot it published, and the failure would surface only in
the gate job's download step, long after the image job finished. These
checks pin the wiring that has to agree across the two jobs:

  * the image job publishes job outputs snapshot_taken / snapshot_name
    from the snapkey step, and the gate runs only on snapshot_taken == '1'
    (and never for the qemu-vphone input: a snapshot saved under one
    QEMU build cannot be resumed by another);
  * the snapshot artifact name cannot drift: the snapkey step writes the
    same SNAP_NAME variable to GITHUB_ENV (which the upload step names
    the artifact with) and to GITHUB_OUTPUT (which the gate downloads
    by), so a rename has to change both or neither;
  * the gate downloads exactly the three artifacts the image job
    uploads (snapshot by output name, ios-rootfs, rootfs-logs), and the
    image rides along whenever a snapshot was taken, not only when
    keep_image is set;
  * the gate rebases the overlay onto the downloaded image before
    booting, and refuses to boot when resume1 is not in the downloaded
    overlay;
  * the gate copies the overlay to <outdir>/rootfs-overlay.qcow2 and
    launches the launcher with that outdir plus --overlay --resume;
  * the verdict runs sweet-app-check.py --app Preferences and prints
    M0: PASS / M0: FAIL, and the gate installs qemu-utils (rebase needs
    qemu-img).
  * both jobs install qemu-system-modules-opengl (the egl-headless
    module) and check the requested display backend before the expensive
    work, so a missing backend fails fast instead of dying at launch
    (issue #75). The default display is none, because the runner has no
    DRM render node: egl-headless exits with "no drm render node
    available" even with the module installed (rootfs run 99), and the
    check refuses it before the build when renderD* is missing.
  * the image-job check only runs when a smoke will run, and against
    the binary the smoke will launch: the stock check is skipped for an
    image-only dispatch (skip_smoke) and for a qemu-vphone smoke, which
    checks the fork binary after its build instead â€” otherwise an
    image-only build aborts on a display it will never use (issue #80).
    The gate keeps its own independent stock check.

The last two checks run the real tools/qemu-sweet.py against a fake
qemu-img and a fake QEMU: --resume must keep a pre-placed overlay
(byte-identical, no `qemu-img create` call) and pass -loadvm with the
newest snapshot, and must refuse an overlay that holds no snapshot â€”
the launcher's second layer under the gate's own resume1 check. The
display-check script is run against stub QEMU binaries too (the stock
stub lacks gtk, the fork stub has it), so the three dispatch cases â€”
image-only, stock smoke, alternate-binary smoke â€” are covered
separately; the stub half is skipped where the fake cannot start
(Windows shebang), the static wiring checks still run everywhere. The
probe's own exit status is checked before anything is matched, and the
match is a whole backend entry, not a substring (issue #82): a missing
executable, a failing probe that names the backend, and a listing with
only a near-miss name all refuse, and the gate's inline check carries
the same guard, pinned by a static check and a mutant.
static checks also run against three mutants of the workflow (a renamed
download, a dropped rebase, a dropped --resume) and must fail exactly
the checks they break, so a check that cannot fail cannot ship.

Run: python3 tools/test_sweet_m0_gate.py
Exit status is 0 when every check passes. No guest, no QEMU, no network:
the workflow is read from the checkout and the launcher runs against
fakes. The fake QEMU is a shebang script, which Windows cannot execute
through the launcher's native CreateProcess (WinError 193), so the
launcher half is probed first and skipped with a SKIP line where the
fake cannot start â€” the static wiring checks still run everywhere, and
the suite stays green on the Windows sweep instead of failing the
launcher half for a harness limitation. The suite is wired into
host-tools.yml only (the Windows workflow file is the user's).
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WORKFLOW = os.path.join(ROOT, '.github', 'workflows', 'rootfs.yml')
LAUNCHER = os.path.join(HERE, 'qemu-sweet.py')
DISPLAY_SCRIPT = os.path.join(HERE, 'check-qemu-display.sh')

results = []


def find_bash():
    """A real bash, or None.

    A bare 'bash' under subprocess on Windows resolves through
    CreateProcess, which looks in System32 before PATH and finds the
    WSL launcher. Scan PATH first (skipping System32), then the two
    Git install directories so a developer host without Git's bin on
    PATH still runs the display stub checks (the Windows sweep puts it
    on PATH, so there the scan is what finds it). Same shape as
    test_sweet_mkiosroot.py's helper (issue #19).
    """
    names = ('bash.exe', 'bash') if os.name == 'nt' else ('bash',)
    for directory in os.environ.get('PATH', '').split(os.pathsep):
        if not directory or 'system32' in directory.lower():
            continue
        for name in names:
            cand = os.path.join(directory, name)
            if os.path.isfile(cand) and (
                    os.name == 'nt' or os.access(cand, os.X_OK)):
                return cand
    if os.name == 'nt':
        for base in (r'C:\Program Files\Git', r'C:\Program Files (x86)\Git'):
            for sub in (r'bin\bash.exe', r'usr\bin\bash.exe'):
                cand = os.path.join(base, sub)
                if os.path.isfile(cand):
                    return cand
    return None


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}'
          + (f'  [{detail}]' if detail else ''))


def section(text, start, end=None):
    """The text of one job (from its `  name:` line to the next job)."""
    i = text.find('\n  ' + start + ':')
    if i < 0:
        return ''
    i += 1
    if end is None:
        return text[i:]
    j = text.find('\n  ' + end + ':', i)
    return text[i:] if j < 0 else text[i:j]


def steps_named(text, name):
    """Every step block with this name, in order.

    The image job has two display checks (stock, then qemu-vphone), so a
    bare substring cannot say which one carries which condition.
    """
    blocks = []
    marker = '      - name: ' + name
    start = 0
    while True:
        i = text.find(marker, start)
        if i < 0:
            return blocks
        j = text.find('\n      - ', i + len(marker))
        blocks.append(text[i:] if j < 0 else text[i:j])
        start = i + len(marker)


def gate_checks(text):
    """(name, ok) for every wiring rule, against one workflow text."""
    out = []
    rootfs = section(text, 'rootfs', 'm0-gate')
    gate = section(text, 'm0-gate')

    def has(name, ok, detail=''):
        out.append((name, ok, detail))

    has('image job publishes snapshot_taken from the snapkey step',
        "snapshot_taken: ${{ steps.snapkey.outputs.snapshot_taken }}" in rootfs)
    has('image job publishes snapshot_name from the snapkey step',
        "snapshot_name: ${{ steps.snapkey.outputs.snapshot_name }}" in rootfs)
    has('snapkey writes the same SNAP_NAME to env and to outputs',
        'echo "SNAP_NAME=$SNAP_NAME" >> "$GITHUB_ENV"' in rootfs
        and 'echo "snapshot_name=$SNAP_NAME" >> "$GITHUB_OUTPUT"' in rootfs)
    has('snapshot upload is named by env.SNAP_NAME',
        "name: ${{ env.SNAP_NAME }}" in rootfs)
    has('snapshot upload runs only with a taken snapshot and a name',
        "if: always() && env.SNAPSHOT_TAKEN == '1' && env.SNAP_NAME != ''" in rootfs)
    has('ios-rootfs rides along whenever a snapshot was taken',
        "if: always() && (inputs.keep_image || env.SNAPSHOT_TAKEN == '1')" in rootfs
        and 'name: ios-rootfs' in rootfs)
    has('m0-gate needs the image job',
        'needs: rootfs' in gate)
    has('m0-gate runs only on a published snapshot, never for qemu-vphone',
        "if: always() && needs.rootfs.outputs.snapshot_taken == '1' "
        "&& !inputs.qemu_vphone" in gate)
    has('gate downloads the snapshot by the image job output name',
        'name: ${{ needs.rootfs.outputs.snapshot_name }}' in gate)
    has('gate downloads the ios-rootfs artifact',
        'name: ios-rootfs' in gate)
    has('gate downloads the rootfs-logs artifact (payload.bin)',
        'name: rootfs-logs' in gate)
    has('gate rebases the overlay onto the downloaded image',
        'qemu-img rebase -b "$BIG/rootfs.img" '
        'gate-in/snapshot/rootfs-overlay.qcow2' in gate)
    has('gate refuses to boot when resume1 is missing from the overlay',
        "if ! qemu-img snapshot -l gate-in/snapshot/rootfs-overlay.qcow2 "
        "| grep -q 'resume1'; then" in gate)
    has('gate copies the overlay to <outdir>/rootfs-overlay.qcow2',
        'cp gate-in/snapshot/rootfs-overlay.qcow2 '
        'gate-out/rootfs-overlay.qcow2' in gate)
    # The launch is one backslash-continued command; --resume must be
    # on that command, not merely in a comment above it (the comment
    # "qemu-sweet.py --resume looks for the overlay at ..." says the
    # word too, so a whole-section substring check would not bite).
    start = gate.find('python3 tools/qemu-sweet.py')
    invocation = ''
    if start >= 0:
        lines = gate[start:].splitlines()
        kept = []
        for ln in lines:
            kept.append(ln)
            if not ln.rstrip().endswith('\\'):
                break
        invocation = '\n'.join(kept)
    has('gate launches the launcher on gate-out with --overlay --resume',
        'tools/qemu-sweet.py gate-in/logs/payload.bin gate-out' in invocation
        and '--overlay' in invocation and '--resume' in invocation)
    has('gate verdict is app-check Preferences with M0: PASS / M0: FAIL',
        'tools/sweet-app-check.py gate-sweetlog.txt --app Preferences' in gate
        and 'M0: PASS' in gate and 'M0: FAIL' in gate)
    has('gate installs qemu-utils (rebase needs qemu-img)',
        'qemu-system-arm qemu-utils llvm' in gate)
    # 669d234 made egl-headless the default display, but its module
    # (ui-egl-headless.so) ships in qemu-system-modules-opengl, only a
    # Recommended package of qemu-system-arm, so a stock
    # --no-install-recommends install used to omit it and QEMU died
    # before the guest booted (issue #75). Both jobs install the module
    # and check the requested backend with `qemu-system-aarch64
    # -display help` before the expensive work (image build / artifact
    # downloads), so a missing backend fails fast with a clear error.
    has('image job installs qemu-system-modules-opengl (egl-headless module, #75)',
        'clang llvm \\\n            qemu-system-modules-opengl' in rootfs)
    has('gate job installs qemu-system-modules-opengl (egl-headless module, #75)',
        'qemu-system-arm qemu-utils llvm qemu-system-modules-opengl' in gate)
    # The image job calls the shared script for its two checks; the gate
    # keeps its own inline stock check (#80 leaves it alone).
    has('both jobs check the requested display backend before the expensive work (#75)',
        'Check the requested display backend exists' in rootfs
        and 'Check the requested display backend exists' in gate
        and 'bash tools/check-qemu-display.sh' in rootfs
        and 'qemu-system-aarch64 -display help' in gate)
    # 833f1330 checked the stock binary unconditionally, so a skip_smoke
    # dispatch with display=gtk/sdl aborted before building the image,
    # even though the step that uses the display was already skipped â€”
    # and a qemu-vphone smoke was checked against the apt binary it
    # never launches (#80). The stock check runs only for a stock smoke;
    # the vphone smoke checks the fork binary after its build; an
    # image-only dispatch runs neither.
    tweak_steps = steps_named(rootfs, 'Apply SWEET root tweaks')
    virtio_args = ('if [ "${{ inputs.net }}" = "virtio" ]; then\n'
                   '            TWEAK_ARGS+=(--resolv-conf --install-vnet-up)\n'
                   '          fi')
    has('rootfs stages address configuration only for virtio (#95)',
        len(tweak_steps) == 1 and virtio_args in tweak_steps[0]
        and tweak_steps[0].count('--install-vnet-up') == 1
        and 'sweet-root-tweaks.py "${TWEAK_ARGS[@]}"' in tweak_steps[0])
    display_steps = steps_named(rootfs, 'Check the requested display backend exists')
    has('image job checks the stock display backend only for a stock smoke (#80)',
        len(display_steps) == 2
        and 'if: ${{ !inputs.skip_smoke && !inputs.qemu_vphone }}' in display_steps[0]
        and "bash tools/check-qemu-display.sh '${{ inputs.display }}'" in display_steps[0])
    has('image job checks the qemu-vphone binary after its build, only for a vphone smoke (#80)',
        len(display_steps) == 2
        and 'if: ${{ inputs.qemu_vphone && !inputs.skip_smoke }}' in display_steps[1]
        and '"$QEMU_SYSTEM_AARCH64"' in display_steps[1]
        and rootfs.find('Build qemu-vphone') >= 0
        and rootfs.find('Build qemu-vphone')
        < rootfs.find('if: ${{ inputs.qemu_vphone && !inputs.skip_smoke }}'))
    gate_display = steps_named(gate, 'Check the requested display backend exists')
    has('m0-gate keeps its own independent stock display check (#80)',
        len(gate_display) == 1
        and 'if: ${{' not in gate_display[0]
        and 'qemu-system-aarch64 -display help' in gate_display[0])
    # The gate's inline check runs the same probe the helper does, so it
    # carries the same #82 guard: the probe's exit status is checked
    # before anything is matched, and the match is a whole backend
    # entry, not a substring.
    has('m0-gate display check refuses a failed probe before matching (#82)',
        len(gate_display) == 1
        and '|| probe_rc=$?' in gate_display[0]
        and 'could not list display backends' in gate_display[0]
        and '$1 == want' in gate_display[0])
    return out


def fake_payload():
    """A minimal SWEETXNU payload build_image() accepts (one segment)."""
    virt_base, entry_va = 0x1000000000, 0x1000001000
    adt_off, adt_size = 0x1000, 0x1000
    kernel_end, phys_base, mem_size = 0x1000100000, 0xB0000000, 0x100000000
    payload = bytearray(0x2000)
    struct.pack_into('<8sII', payload, 0, b'SWEETXNU', 1, 1)
    struct.pack_into('<7Q', payload, 0x10, virt_base, entry_va, adt_off,
                     adt_size, kernel_end, phys_base, mem_size)
    struct.pack_into('<4Q', payload, 0x2A8, virt_base, 0x2000, adt_off, adt_size)
    return bytes(payload)


FAKE_QEMU = '''#!/usr/bin/env python3
"""Record argv as JSON, exit at once (the launcher must cope)."""
import json, os, sys
log = os.environ['FAKE_QEMU_ARGV_LOG']
with open(log, 'a') as fh:
    fh.write(json.dumps(sys.argv) + '\\n')
sys.exit(0)
'''

FAKE_QEMU_IMG = '''#!/usr/bin/env python3
"""Record argv as JSON; answer --version and `snapshot -l` like qemu-img."""
import json, os, sys
log = os.environ['FAKE_QEMU_IMG_LOG']
with open(log, 'a') as fh:
    fh.write(json.dumps(sys.argv) + '\\n')
if sys.argv[1:] == ['--version']:
    print('qemu-img version 9.0.0')
    sys.exit(0)
if sys.argv[1:3] == ['snapshot', '-l']:
    print('List of snapshots present on a guest disk image:')
    print('ID        TAG               VM SIZE                DATE       VM CLOCK')
    for name in os.environ.get('FAKE_QEMU_IMG_SNAPSHOTS', '').split(','):
        if name:
            print(f'1         {name}       123M 2026-12-02 00:00:00   00:00:00.000')
    sys.exit(0)
if sys.argv[1] == 'create':
    sys.exit(0)
print('unexpected qemu-img call', file=sys.stderr)
sys.exit(1)
'''


FAKE_QEMU_STOCK = '''#!/usr/bin/env python3
"""Stub QEMU with only the stock backends: none + egl-headless."""
import sys
if sys.argv[1:] == ['-display', 'help']:
    print('none')
    print('egl-headless')
    sys.exit(0)
print('unexpected qemu call', file=sys.stderr)
sys.exit(1)
'''

FAKE_QEMU_FORK = '''#!/usr/bin/env python3
"""Stub qemu-vphone binary: the fork build also offers gtk."""
import sys
if sys.argv[1:] == ['-display', 'help']:
    print('none')
    print('egl-headless')
    print('gtk')
    sys.exit(0)
print('unexpected qemu call', file=sys.stderr)
sys.exit(1)
'''


FAKE_QEMU_FAILS = '''#!/usr/bin/env python3
"""Stub QEMU whose `-display help` fails naming the backend (#82).

A loader error can mention the requested backend in its own text; the
probe's exit status is what must refuse it, not the match.
"""
import sys
if sys.argv[1:] == ['-display', 'help']:
    print('qemu: could not load module gtk', file=sys.stderr)
    sys.exit(1)
print('unexpected qemu call', file=sys.stderr)
sys.exit(1)
'''


FAKE_QEMU_NEAR = '''#!/usr/bin/env python3
"""Stub QEMU listing a name that contains gtk but is not gtk (#82)."""
import sys
if sys.argv[1:] == ['-display', 'help']:
    print('none')
    print('egl-headless')
    print('gtk2')
    sys.exit(0)
print('unexpected qemu call', file=sys.stderr)
sys.exit(1)
'''

FAKE_QEMU_NOEGL = '''#!/usr/bin/env python3
"""Stub QEMU without the egl-headless module (#75)."""
import sys
if sys.argv[1:] == ['-display', 'help']:
    print('none')
    print('gtk')
    sys.exit(0)
print('unexpected qemu call', file=sys.stderr)
sys.exit(1)
'''


class FakeBin:
    """A fake qemu-system-aarch64 and qemu-img on PATH, logging argv."""

    def __init__(self, tmp, snapshots='resume1'):
        self.bindir = os.path.join(tmp, 'bin')
        os.makedirs(self.bindir, exist_ok=True)
        self.qemu_log = os.path.join(tmp, 'qemu-argv.jsonl')
        self.img_log = os.path.join(tmp, 'qemu-img-argv.jsonl')
        for name, body in (('qemu-system-aarch64', FAKE_QEMU),
                           ('qemu-img', FAKE_QEMU_IMG)):
            path = os.path.join(self.bindir, name)
            with open(path, 'w') as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        self.env = dict(os.environ)
        self.env['PATH'] = self.bindir + os.pathsep + self.env.get('PATH', '')
        self.env['FAKE_QEMU_ARGV_LOG'] = self.qemu_log
        self.env['FAKE_QEMU_IMG_LOG'] = self.img_log
        self.env['FAKE_QEMU_IMG_SNAPSHOTS'] = snapshots

    def argv(self, log):
        with open(log) as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        return [json.loads(ln) for ln in lines]


def _probe_runs(exe, env):
    """True when the program at exe starts and exits 0 here.

    The probe is how the launcher half decides whether to run: the fake
    QEMU is a shebang script, and on Windows the launcher's native
    CreateProcess cannot start it at all (WinError 193), so probing once
    keeps the suite from failing every launcher check for a harness
    limitation. stdin is closed: a bare interpreter with no script
    would otherwise wait on it.
    """
    try:
        r = subprocess.run([exe], encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, env=env,
                           timeout=10)
    except OSError:
        return False
    return r.returncode == 0


def _stub_answers(stub, bash):
    """True when the stub QEMU answers `-display help` here.

    The display-check stubs are shebang scripts, which CreateProcess
    cannot start directly on Windows. Probe them the way the script
    runs them â€” through bash, where a chmod +x shebang file is
    executable (the same start the real workflow does on the runner).
    """
    try:
        r = subprocess.run([bash, '-c', 'exec "$1" -display help', '_', stub],
                           encoding='utf-8',
                           errors='replace', stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=10)
    except OSError:
        return False
    return r.returncode == 0


def run_display_check(display, qemu=None, env_extra=None):
    """Run the real display-check script against a stub binary.

    Returns (returncode, stdout+stderr). The script is bash, so the
    call goes through the resolved bash explicitly: on Windows a bare
    'bash' would find System32's WSL launcher, which never runs it.
    """
    bash = find_bash()
    if bash is None:
        raise RuntimeError('no bash')
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    args = [bash, DISPLAY_SCRIPT, display]
    if qemu is not None:
        args.append(qemu)
    r = subprocess.run(args, encoding='utf-8', errors='replace',
                       capture_output=True, text=True, env=env, timeout=30)
    return r.returncode, r.stdout + r.stderr


def run_resume(tmp, fake, snapshots='resume1'):
    """Run the real launcher with --overlay --resume on a placed overlay.

    Returns (returncode, stderr, overlay-bytes-after, qemu-argv, img-calls).
    """
    payload = os.path.join(tmp, 'payload.bin')
    with open(payload, 'wb') as fh:
        fh.write(fake_payload())
    base = os.path.join(tmp, 'rootfs.img')
    with open(base, 'wb') as fh:
        fh.write(b'\0' * 4096)
    outdir = os.path.join(tmp, 'gate-out')
    os.makedirs(outdir, exist_ok=True)
    overlay = os.path.join(outdir, 'rootfs-overlay.qcow2')
    sentinel = b'SWEET-OVERLAY-SENTINEL' + os.urandom(16)
    with open(overlay, 'wb') as fh:
        fh.write(sentinel)
    fake.env['FAKE_QEMU_IMG_SNAPSHOTS'] = snapshots
    r = subprocess.run(
        [sys.executable, LAUNCHER, payload, outdir, '--secs', '1',
         '--disk', base, '--overlay', '--resume'],
        encoding='utf-8', errors='replace', capture_output=True, text=True, env=fake.env, timeout=60)
    with open(overlay, 'rb') as fh:
        after = fh.read()
    qemu_argv = fake.argv(fake.qemu_log)[-1] if os.path.exists(fake.qemu_log) \
        and open(fake.qemu_log).read().strip() else []
    img_calls = fake.argv(fake.img_log) if os.path.exists(fake.img_log) else []
    return r, after, sentinel, qemu_argv, img_calls


def main():
    try:
        with open(WORKFLOW) as fh:
            text = fh.read()
    except OSError as e:
        print(f'cannot read {WORKFLOW}: {e}')
        return 1
    for name, ok, detail in gate_checks(text):
        check(name, ok, detail)

    # The checks must bite: each mutant breaks exactly the rule it touches.
    mutants = [
        ('renamed snapshot download',
         text.replace('name: ${{ needs.rootfs.outputs.snapshot_name }}',
                      'name: sweet-snapshot-latest'),
         'gate downloads the snapshot by the image job output name'),
        ('dropped rebase',
         text.replace('qemu-img rebase -b "$BIG/rootfs.img" '
                      'gate-in/snapshot/rootfs-overlay.qcow2\n', ''),
         'gate rebases the overlay onto the downloaded image'),
        ('dropped --resume',
         text.replace('            --resume --dump-symbol', '            --dump-symbol'),
         'gate launches the launcher on gate-out with --overlay --resume'),
        ('dropped opengl module from the gate job',
         text.replace('qemu-system-arm qemu-utils llvm qemu-system-modules-opengl',
                      'qemu-system-arm qemu-utils llvm'),
         'gate job installs qemu-system-modules-opengl (egl-headless module, #75)'),
        ('dropped opengl module from the image job',
         text.replace('clang llvm \\\n            qemu-system-modules-opengl',
                      'clang llvm'),
         'image job installs qemu-system-modules-opengl (egl-headless module, #75)'),
        ('stock display check without the skip_smoke condition',
         text.replace('if: ${{ !inputs.skip_smoke && !inputs.qemu_vphone }}',
                      'if: ${{ !inputs.qemu_vphone }}'),
         'image job checks the stock display backend only for a stock smoke (#80)'),
        ('dropped qemu-vphone display check',
         text.replace("run: bash tools/check-qemu-display.sh '${{ inputs.display }}' "
                      '"$QEMU_SYSTEM_AARCH64"',
                      'run: echo display check skipped'),
         'image job checks the qemu-vphone binary after its build, only for a vphone smoke (#80)'),
        ('dropped gate probe-status guard',
         text.replace('probe_out=$(qemu-system-aarch64 -display help 2>&1) || probe_rc=$?',
                      'probe_out=$(qemu-system-aarch64 -display help 2>&1)'),
         'm0-gate display check refuses a failed probe before matching (#82)'),
    ]
    for label, mutant, broken in mutants:
        got = {n: ok for n, ok, _ in gate_checks(mutant)}
        others = [n for n, ok in got.items() if n != broken and not ok]
        check(f'mutant ({label}) fails exactly the {broken!r} check',
              broken in got and not got[broken] and not others,
              f'broken={got.get(broken)} other-failures={others!r}')

    # The probe must bite both ways: a program that starts is runnable
    # and a missing one is not (the Windows case, where the shebang fake
    # cannot start at all).
    check('probe: an executable program is detected as runnable',
          _probe_runs(sys.executable, dict(os.environ)))
    check('probe: a missing program is detected as unrunnable',
          not _probe_runs(os.path.join(HERE, 'no-such-program'),
                          dict(os.environ)))

    # The launcher half, against the real qemu-sweet.py â€” only where the
    # fake QEMU can actually start. On Windows the shebang fake cannot,
    # so the half is skipped instead of failing every check at
    # find_qemu() for a harness limitation (issue #9).
    with tempfile.TemporaryDirectory() as tmp:
        fake = FakeBin(tmp)
        if not _probe_runs(os.path.join(fake.bindir, 'qemu-system-aarch64'),
                           fake.env):
            print('SKIP - launcher-half checks: the fake QEMU cannot start '
                  'on this host (shebang script, no native executable)')
        else:
            r, after, sentinel, argv, img_calls = run_resume(tmp, fake)
            check('--resume keeps the pre-placed overlay byte-identical',
                  after == sentinel,
                  f'{len(after)} bytes, sentinel={after == sentinel}')
            check('--resume never recreates the overlay (no qemu-img create)',
                  not any(c[1:] == ['create'] for c in img_calls),
                  f'img-calls={img_calls!r}')
            loadvm = [argv[i + 1] for i, a in enumerate(argv)
                      if a == '-loadvm' and i + 1 < len(argv)]
            drive = [argv[i + 1] for i, a in enumerate(argv)
                     if a == '-drive' and i + 1 < len(argv)]
            check('--resume passes -loadvm with the newest snapshot',
                  loadvm == ['resume1'], f'loadvm={loadvm!r}')
            check('--resume boots the overlay file as the disk',
                  any(d.startswith('file=' + os.path.join(tmp, 'gate-out',
                                                           'rootfs-overlay.qcow2'))
                      for d in drive),
                  f'drive={drive!r}')

            r2, _, _, _, _ = run_resume(tmp, fake, snapshots='')
            check('--resume on an overlay with no snapshot refuses (exit 2)',
                  r2.returncode == 2 and 'holds no snapshot' in r2.stderr,
                  f'rc={r2.returncode} stderr={r2.stderr.strip()[:120]!r}')

    # The display check itself, against stub QEMU binaries: the stock
    # smoke checks the PATH binary, the qemu-vphone smoke checks the
    # binary its build produced, and an image-only dispatch runs
    # neither step (the workflow conditions above pin the skipping).
    with tempfile.TemporaryDirectory() as tmp:
        stock = os.path.join(tmp, 'qemu-stock')
        fork = os.path.join(tmp, 'qemu-fork')
        noegl = os.path.join(tmp, 'qemu-noegl')
        for path, body in ((stock, FAKE_QEMU_STOCK), (fork, FAKE_QEMU_FORK),
                           (noegl, FAKE_QEMU_NOEGL)):
            with open(path, 'w') as fh:
                fh.write(body)
            os.chmod(path, 0o755)
        bash = find_bash()
        # A fake DRM render node: egl-headless needs one (rootfs run
        # 99), and SWEET_DRI_DIR lets the suite prove both outcomes on
        # a host that has no /dev/dri of its own.
        dri_ok = os.path.join(tmp, 'dri-ok')
        dri_none = os.path.join(tmp, 'dri-none')
        os.makedirs(dri_ok)
        os.makedirs(dri_none)
        open(os.path.join(dri_ok, 'renderD128'), 'w').close()
        egl = {'SWEET_DRI_DIR': dri_ok}
        if bash is None:
            print('SKIP - display-check stub checks: no bash on this host')
        elif not _stub_answers(stock, bash):
            print('SKIP - display-check stub checks: the stub QEMU cannot start '
                  'through bash on this host')
        else:
            rc, out = run_display_check('egl-headless', stock, egl)
            check("display check passes a stock backend the binary has (#80)",
                  rc == 0 and "display backend 'egl-headless' available" in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            rc, out = run_display_check('egl-headless', stock,
                                        {'SWEET_DRI_DIR': dri_none})
            check("egl-headless is refused before the build without a render node (#75)",
                  rc == 1 and 'no DRM render node' in out
                  and 'display=none' in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            rc, out = run_display_check('gtk', stock)
            check("display check fails a stock backend the binary lacks (#80)",
                  rc == 1 and "QEMU has no 'gtk' display backend" in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            rc, out = run_display_check('egl-headless', noegl, egl)
            check("the egl-headless refusal names the module package (#75)",
                  rc == 1 and 'install qemu-system-modules-opengl' in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            rc, out = run_display_check('gtk', fork)
            check("display check passes gtk against the fork binary that has it (#80)",
                  rc == 0 and "display backend 'gtk' available" in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            rc, out = run_display_check('gtk', None,
                                        {'QEMU_SYSTEM_AARCH64': fork})
            check("display check uses QEMU_SYSTEM_AARCH64 when no binary is passed (#80)",
                  rc == 0 and "display backend 'gtk' available" in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            rc, out = run_display_check('none', os.path.join(tmp, 'no-such-qemu'))
            check("display=none passes without running QEMU (#80)",
                  rc == 0 and 'no backend needed' in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            rc, out = run_display_check('bogus', stock)
            check("display check refuses an unknown display (#80)",
                  rc == 1 and "unknown display 'bogus'" in out,
                  f'rc={rc} out={out.strip()[:100]!r}')
            # Issue #82: the probe itself must succeed before anything
            # is matched, and the match is a whole backend entry, not a
            # substring â€” a missing executable, a loader error, or a
            # near-miss name must not read as available.
            fails = os.path.join(tmp, 'qemu-fails')
            near = os.path.join(tmp, 'qemu-near')
            for path, body in ((fails, FAKE_QEMU_FAILS), (near, FAKE_QEMU_NEAR)):
                with open(path, 'w') as fh:
                    fh.write(body)
                os.chmod(path, 0o755)
            rc, out = run_display_check('gtk', os.path.join(tmp, 'gtk', 'qemu-system-aarch64'))
            check("display check refuses a missing executable whose path names the backend (#82)",
                  rc == 1 and 'could not list display backends' in out
                  and "display backend 'gtk' available" not in out,
                  f'rc={rc} out={out.strip()[:160]!r}')
            rc, out = run_display_check('gtk', fails)
            check("display check refuses a failed probe that mentions the backend (#82)",
                  rc == 1 and 'could not list display backends' in out
                  and "display backend 'gtk' available" not in out,
                  f'rc={rc} out={out.strip()[:160]!r}')
            rc, out = run_display_check('gtk', near)
            check("display check refuses a listing with only a near-miss name (#82)",
                  rc == 1 and "QEMU has no 'gtk' display backend" in out
                  and "display backend 'gtk' available" not in out,
                  f'rc={rc} out={out.strip()[:160]!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
