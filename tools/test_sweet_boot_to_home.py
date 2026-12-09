#!/usr/bin/env python3
"""Tests for the boot_to_home derivation in .github/workflows/rootfs.yml (issue #69).

Run 47326410902 was green while the guest never drew: fb-120s was
1.2% lit and fb-240s differed from it only because the console-noise
lines differed, so the old sha-diff derivation recorded
boot_to_home=120.0 and the gate passed it (2280 -> 120, -94.7% PASS).
These checks pin the fix: boot_to_home is the first snapshot whose
lit fraction is inside the 20-45% home band, and a run with no
in-band snapshot records no boot_to_home at all -- the gate skips a
missing performance metric, so it can no longer pass on a black
frame. Snapshots are also ordered by the seconds in their name, not
lexicographically: fb-1200s sorts before fb-120s as a string, so the
old code compared against the wrong frame as well.

The two replay matchers accept either path separator: on Windows the
gate logs `qemu-out\fb-120s.png` (glob returns the OS separator), and
the forward-slash-only matchers read empty order/lits there while the
metric checks still passed (issue #96, Windows sweep run
47335372152). The checks below pin the same order and lit readings
from a backslash-substituted copy of the replay output.

The derivation lives inline in the workflow, so the test extracts
the Metric gate python block from rootfs.yml and runs that exact
code against synthetic fb PNGs in the launcher's own format (8-bit
RGB, filter 0 per row) -- no guest, no QEMU, no network.

Run: python tools/test_sweet_boot_to_home.py
Exit status is 0 when every check passes.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
import textwrap
import zlib

from test_sweet_m0_gate import find_bash, section, steps_named

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOW = os.path.join(HERE, '..', '.github', 'workflows', 'rootfs.yml')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def extract_gate_block():
    """The Metric gate python block, exactly as it ships in rootfs.yml."""
    text = open(WORKFLOW, encoding='utf-8').read()
    start = text.index('- name: Metric gate')
    end = text.index('- name:', start + 1)
    lines = text[start:end].splitlines()
    begin = next(i for i, l in enumerate(lines) if l.strip() == "python3 - <<'PY'")
    close = next(i for i, l in enumerate(lines) if l.strip() == 'PY' and i > begin)
    body = textwrap.dedent('\n'.join(lines[begin + 1:close]))
    return body.replace('${{ inputs.secs }}', '1200')


def paeth(left, up, upleft):
    p = left + up - upleft
    pa, pb, pc = abs(p - left), abs(p - up), abs(p - upleft)
    return left if (pa <= pb and pa <= pc) else (up if pb <= pc else upleft)


def apply_filter(f, raw, prev, channels):
    """Encode one row with PNG filter f, the inverse of the unfiltering."""
    out = bytearray(len(raw))
    for i in range(len(raw)):
        left = raw[i - channels] if i >= channels else 0
        up = prev[i]
        upleft = prev[i - channels] if i >= channels else 0
        if f == 0:
            pred = 0
        elif f == 1:
            pred = left
        elif f == 2:
            pred = up
        elif f == 3:
            pred = (left + up) // 2
        else:
            pred = paeth(left, up, upleft)
        out[i] = (raw[i] - pred) & 0xff
    return bytes(out)


def write_frame(path, width, height, white_rows=(), white_spans=(),
                colour=2, filters=None):
    """A launcher-format fb PNG: 8-bit RGB(A), one filter byte per row.

    white_rows are fully white; white_spans are (y, x0, x1) white runs
    on an otherwise black row. filters maps a row to a PNG filter type
    (0 when absent). Pixel bytes are built with multiplication, not
    per-pixel loops, so a full 1125x2436 frame is cheap.
    """
    channels = 3 if colour == 2 else 4
    black = bytes(width * channels)
    white = b'\xff' * (width * channels)
    spans = {}
    for y, x0, x1 in white_spans:
        spans.setdefault(y, []).append((x0, x1))
    rows = []
    prev = bytes(width * channels)
    for y in range(height):
        if y in white_rows:
            raw = white
        elif y in spans:
            row = bytearray(black)
            for x0, x1 in spans[y]:
                row[x0 * channels:x1 * channels] = b'\xff' * ((x1 - x0) * channels)
            raw = bytes(row)
        else:
            raw = black
        f = (filters or {}).get(y, 0)
        rows.append(bytes([f]) + apply_filter(f, raw, prev, channels))
        prev = raw
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    png = b'\x89PNG\r\n\x1a\n'
    png += chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, colour, 0, 0, 0))
    png += chunk(b'IDAT', zlib.compress(b''.join(rows), 6))
    png += chunk(b'IEND', b'')
    with open(path, 'wb') as fh:
        fh.write(png)


def run_block(tmpdir):
    """Run the shipped gate block in tmpdir; return (rc, output, metrics)."""
    script = os.path.join(tmpdir, 'gate.py')
    with open(script, 'w', encoding='utf-8') as f:
        f.write(extract_gate_block())
    r = subprocess.run([sys.executable, script], cwd=tmpdir,
                       capture_output=True, text=True,
                       encoding='utf-8', errors='replace')
    metrics_path = os.path.join(tmpdir, 'qemu-out', 'metrics.json')
    metrics = None
    if os.path.exists(metrics_path):
        with open(metrics_path, encoding='utf-8') as f:
            metrics = json.load(f)
    return r.returncode, r.stdout + r.stderr, metrics


def old_boot_to_home(tmpdir):
    """The retired sha-diff derivation, run on the same fixtures."""
    snaps = sorted(__import__('glob').glob(os.path.join(tmpdir, 'qemu-out', 'fb-[0-9]*s.png')))
    if not snaps:
        return None
    first = hashlib.sha256(open(snaps[0], 'rb').read()).hexdigest()
    for s in snaps:
        if hashlib.sha256(open(s, 'rb').read()).hexdigest() != first:
            return float(re.search(r'fb-([0-9]+)s\.png', s).group(1))
    return None


def load_decoder():
    """png_lit_fraction from the shipped block, exec'd in an empty dir."""
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, 'qemu-out'), exist_ok=True)
    ns = {}
    cwd = os.getcwd()
    try:
        os.chdir(tmp)
        exec(compile(extract_gate_block(), 'gate-block', 'exec'), ns)
    finally:
        os.chdir(cwd)
    return ns['png_lit_fraction']


def replay_47326410902(tmpdir):
    """The run's frames at the real panel size: black with console
    noise (~1% lit), fb-720s pure black, fb-1080s and fb-1200s
    byte-identical (the static lines stopped changing), so the old
    derivation recorded 120.0 from them."""
    outdir = os.path.join(tmpdir, 'qemu-out')
    os.makedirs(outdir, exist_ok=True)
    width, height = 1125, 2436
    noise = {120: (0, 8, 16), 240: (24, 32, 40), 360: (48, 56, 64),
             480: (72, 80, 88), 600: (96, 104, 112), 720: (),
             840: (120, 128, 136), 960: (144, 152, 160),
             1080: (800, 808, 816), 1200: (800, 808, 816)}
    for secs, rows in noise.items():
        write_frame(os.path.join(outdir, f'fb-{secs:03d}s.png'),
                    width, height, white_rows=set(rows))
    return outdir


def small_frames(tmpdir, spec):
    """Small 160x120 frames; spec maps secs -> lit share of rows."""
    outdir = os.path.join(tmpdir, 'qemu-out')
    os.makedirs(outdir, exist_ok=True)
    for secs, share in spec.items():
        rows = set(range(int(120 * share))) if share else set()
        write_frame(os.path.join(outdir, f'fb-{secs:03d}s.png'),
                    160, 120, white_rows=rows)
    return outdir


def check_kernel_pin(text):
    rootfs = section(text, 'rootfs', 'm0-gate')
    gate = section(text, 'm0-gate')
    validate, = steps_named(rootfs, 'Validate kernel run ID')
    check('kernel_run is validated before rootfs preparation',
          rootfs.split('    steps:\n', 1)[1].startswith(validate)
          and 'id: kernel_pin' in validate
          and 'KERNEL_RUN: ${{ inputs.kernel_run }}' in validate
          and text.count('inputs.kernel_run') == 1)

    def run_step(block, cwd, env, prelude=''):
        body = re.search(r'^        run: \|\n((?:          .*\n)+)',
                         block + '\n', re.MULTILINE).group(1)
        return subprocess.run([bash, '-e', '-c', prelude + textwrap.dedent(body)],
                              cwd=cwd, env={**os.environ, **env},
                              capture_output=True, text=True,
                              encoding='utf-8', errors='replace')

    bash = find_bash()
    if not bash:
        check('Bash is available for the kernel pin replay', False)
        return

    # Stand in for gh in the extracted fetch scripts. Record argument boundaries
    # and create a small file where each download would put the kernel.
    stub = """gh() {
      printf '%s\\n' "$@" > args
      case "$1" in
        run) echo artifact > kernel-pin/kernel.development.sweet ;;
        release) echo rolling > kernel/kernel.development.sweet ;;
        *) return 1 ;;
      esac
    }
    """
    for value in ('123 ', ' 123', 'abc', '1\n2', ' '):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_step(validate, tmp, {'KERNEL_RUN': value, 'GITHUB_OUTPUT': 'output'})
            check(f'invalid kernel_run {value!r} fails before publishing an output',
                  result.returncode != 0 and '::error::kernel_run' in result.stdout
                  and not (Path(tmp) / 'output').exists())

    check('rootfs publishes the validated pin for the M0 gate',
          'kernel_run: ${{ steps.kernel_pin.outputs.kernel_run }}' in rootfs)
    for value in ('', '0047606186103'):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_step(validate, tmp, {'KERNEL_RUN': value, 'GITHUB_OUTPUT': 'output'})
            line = (Path(tmp) / 'output').read_text() if result.returncode == 0 else ''
            check(f'validation preserves kernel_run {value!r}', line == f'kernel_run={value}\n')
            if line != f'kernel_run={value}\n':
                continue
            pin = line.split('=', 1)[1].rstrip('\n')
            for job, source in ((rootfs, 'steps.kernel_pin'), (gate, 'needs.rootfs')):
                fetch, = steps_named(job, 'Fetch the SWEET kernel')
                with tempfile.TemporaryDirectory() as dest:
                    result = run_step(fetch, dest, {'KERNEL_RUN': pin}, stub)
                    args = Path(dest, 'args')
                    expected = (['run', 'download', value, '-n', 'xnu-kernel', '-D', 'kernel-pin']
                                if value else ['release', 'download', 'kernel-latest', '-D', 'kernel',
                                               '--pattern', 'kernel.development.sweet', '--clobber'])
                    check(f'{source} selects the requested kernel for {value!r}',
                          'KERNEL_RUN: ${{ ' + source + '.outputs.kernel_run }}' in fetch
                          and result.returncode == 0 and args.is_file()
                          and args.read_text().splitlines() == expected, result.stderr.strip())


def main():
    block = extract_gate_block()
    check('the shipped block is the lit-band derivation, not the sha-diff',
          'png_lit_fraction' in block and 'hashlib.sha256' not in block)

    # Replay of run 47326410902.
    tmp = tempfile.mkdtemp()
    replay_47326410902(tmp)
    rc, out, metrics = run_block(tmp)
    check('replay: no boot_to_home is recorded for a guest that never drew',
          rc == 0 and metrics is not None and 'boot_to_home' not in metrics,
          f'rc={rc} metrics={metrics}')
    check('replay: the gate says the metric was not measured',
          'boot_to_home not measured: no snapshot in the 20-45% home band' in out)
    order = [int(x) for x in re.findall(r'fb lit: qemu-out[/\\]fb-(\d+)s\.png', out)]
    check('replay: snapshots are read in chronological order, not lexicographic',
          order == [120, 240, 360, 480, 600, 720, 840, 960, 1080, 1200],
          f'order={order}')
    check('replay: the old sha-diff derivation records 120.0 from the same frames',
          old_boot_to_home(tmp) == 120.0,
          f'old={old_boot_to_home(tmp)}')
    lits = [float(x) for x in re.findall(r'fb lit: qemu-out[/\\]fb-\d+s\.png ([0-9.]+)%', out)]
    check('replay: every frame reads ~1% lit or black, none in band',
          len(lits) == 10 and max(lits) < 2.0 and lits[5] == 0.0,
          f'lits={lits}')
    # The Windows form of the same output: the gate logs qemu-out\fb-…
    # there, and the old matchers read nothing from it (#96).
    win_out = out.replace('qemu-out/', 'qemu-out\\')
    win_order = [int(x) for x in re.findall(r'fb lit: qemu-out[/\\]fb-(\d+)s\.png', win_out)]
    win_lits = [float(x) for x in re.findall(r'fb lit: qemu-out[/\\]fb-\d+s\.png ([0-9.]+)%', win_out)]
    check('replay: Windows backslash paths give the same order and lit readings',
          win_order == order and win_lits == lits,
          f'win_order={win_order} win_lits={win_lits}')

    # A real boot: black frames, then a 33% frame at 600 s.
    tmp = tempfile.mkdtemp()
    small_frames(tmp, {120: 0.0, 240: 0.0, 360: 0.0, 600: 0.30})
    rc, out, metrics = run_block(tmp)
    check('a first in-band frame sets boot_to_home to its time',
          rc == 0 and metrics.get('boot_to_home', {}).get('value') == 600.0,
          f'rc={rc} metrics={metrics}')

    # The first frame itself in band.
    tmp = tempfile.mkdtemp()
    small_frames(tmp, {120: 0.30, 240: 0.0})
    rc, out, metrics = run_block(tmp)
    check('an in-band first frame sets boot_to_home to its own time',
          rc == 0 and metrics.get('boot_to_home', {}).get('value') == 120.0,
          f'rc={rc} metrics={metrics}')

    # A 93% white flash is above the band and does not count.
    tmp = tempfile.mkdtemp()
    small_frames(tmp, {120: 0.0, 300: 0.93, 600: 0.30})
    rc, out, metrics = run_block(tmp)
    check('a white flash above the band does not set boot_to_home',
          rc == 0 and metrics.get('boot_to_home', {}).get('value') == 600.0,
          f'rc={rc} metrics={metrics}')

    # A corrupt frame is reported and skipped, not fatal.
    tmp = tempfile.mkdtemp()
    outdir = small_frames(tmp, {120: 0.0, 600: 0.30})
    with open(os.path.join(outdir, 'fb-300s.png'), 'wb') as f:
        f.write(b'this is not a png')
    rc, out, metrics = run_block(tmp)
    check('an unreadable frame is reported and skipped, the boot is still found',
          rc == 0 and 'fb-300s.png unreadable' in out
          and metrics.get('boot_to_home', {}).get('value') == 600.0,
          f'rc={rc} out={out[-200:]} metrics={metrics}')

    # No snapshots at all: rc 0, no boot_to_home, metrics still written.
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, 'qemu-out'), exist_ok=True)
    rc, out, metrics = run_block(tmp)
    check('no snapshots: the gate still runs and records no boot_to_home',
          rc == 0 and metrics is not None and 'boot_to_home' not in metrics
          and metrics.get('soak_s', {}).get('value') == 1200,
          f'rc={rc} metrics={metrics}')

    # The PNG decoder itself, against small fixtures.
    lit = load_decoder()
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, 'mixed.png')
    write_frame(path, 16, 8, white_rows={0, 1, 2, 3},
                filters={0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 1, 6: 2, 7: 3})
    check('decoder: mixed filter types 0-4 read the same frame',
          lit(path, step=1) == 50.0, f'lit={lit(path, step=1)}')
    path = os.path.join(tmp, 'rgba-white.png')
    write_frame(path, 8, 8, white_rows=set(range(8)), colour=6)
    check('decoder: RGBA white is lit regardless of alpha',
          lit(path, step=1) == 100.0, f'lit={lit(path, step=1)}')
    path = os.path.join(tmp, 'rgba-black.png')
    write_frame(path, 8, 8, white_rows=set(), colour=6)
    check('decoder: RGBA black with opaque alpha is unlit',
          lit(path, step=1) == 0.0, f'lit={lit(path, step=1)}')
    path = os.path.join(tmp, 'notpng.bin')
    with open(path, 'wb') as f:
        f.write(b'not a png')
    try:
        lit(path, step=1)
        raised = False
    except ValueError:
        raised = True
    check('decoder: a non-PNG is refused loudly', raised)
    path = os.path.join(tmp, 'grey.png')
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    grey = b'\x89PNG\r\n\x1a\n'
    grey += chunk(b'IHDR', struct.pack('>IIBBBBB', 8, 8, 8, 0, 0, 0, 0))
    grey += chunk(b'IDAT', zlib.compress(b''.join(b'\x00' + b'\x00' * 8 for _ in range(8)), 6))
    grey += chunk(b'IEND', b'')
    with open(path, 'wb') as f:
        f.write(grey)
    try:
        lit(path, step=1)
        raised = False
    except ValueError:
        raised = True
    check('decoder: an unsupported colour type is refused loudly', raised)

    # Issue #107: panic_count reads the ring too, and an uncertain decode
    # must not become a false zero.
    def metric_run(tmp, status, ring):
        out = os.path.join(tmp, 'qemu-out')
        os.makedirs(out, exist_ok=True)
        with open(os.path.join(out, 'result.json'), 'w', encoding='utf-8') as f:
            json.dump({'status': status}, f)
        with open(os.path.join(tmp, 'sweetlog.txt'), 'wb') as f:
            f.write(ring)
        return run_block(tmp)

    tmp = tempfile.mkdtemp()
    rc, out, metrics = metric_run(tmp, 'incomplete_decode',
                                  b'panic(cpu 0 caller 0x1): synthetic\n')
    check('panic metric: an explicit ring panic is counted even on incomplete decode',
          rc == 0 and metrics.get('panic_count', {}).get('value') == 1,
          f'rc={rc} metrics={metrics}')
    tmp = tempfile.mkdtemp()
    rc, out, metrics = metric_run(tmp, 'incomplete_decode', b'boot\n')
    check('panic metric: uncertain decode without a panic stays unmeasured',
          rc == 0 and 'panic_count' not in metrics
          and 'panic_count not measured' in out,
          f'rc={rc} metrics={metrics}')
    tmp = tempfile.mkdtemp()
    rc, out, metrics = metric_run(tmp, 'no_panic_observed', b'boot\n')
    check('panic metric: a clean decode records zero',
          rc == 0 and metrics.get('panic_count', {}).get('value') == 0,
          f'rc={rc} metrics={metrics}')
    tmp = tempfile.mkdtemp()
    rc, out, metrics = metric_run(tmp, 'no_panic_observed',
                                  b'SWEET EARLY PANIC: synthetic\n')
    check('panic metric: an early panic line overrides a clean launcher status',
          rc == 0 and metrics.get('panic_count', {}).get('value') == 1,
          f'rc={rc} metrics={metrics}')
    tmp = tempfile.mkdtemp()
    rc, out, metrics = metric_run(
        tmp, 'incomplete_decode',
        b'SWEET VIO TEST: level 1: 20 checks, 0 failures\nexec SpringBoard\n')
    check('panic metric: a booted ring makes an incomplete fb decode measured zero',
          rc == 0 and metrics.get('panic_count', {}).get('value') == 0,
          f'rc={rc} metrics={metrics}')
    tmp = tempfile.mkdtemp()
    rc, out, metrics = metric_run(
        tmp, 'blank_screen',
        b'SWEET VIO TEST: level 1: 20 checks, 0 failures\nexec SpringBoard\n')
    check('panic metric: a blank frame with a booted ring is measured zero too',
          rc == 0 and metrics.get('panic_count', {}).get('value') == 0,
          f'rc={rc} metrics={metrics}')
    for status, ring, why in (
            ('incomplete_decode',
             b'SWEET VIO TEST: level 1: 20 checks, 1 failures\nexec SpringBoard\n',
             'failed self-test'),
            ('watchdog_hung',
             b'SWEET VIO TEST: level 1: 20 checks, 0 failures\nexec SpringBoard\n',
             'hung launcher'),
            ('incomplete_decode',
             b'SWEET VIO TEST: level 1\nexec SpringBoard\n',
             'truncated self-test')):
        tmp = tempfile.mkdtemp()
        rc, out, metrics = metric_run(tmp, status, ring)
        check(f'panic metric: {why} does not become a measured zero (#128)',
              rc == 0 and 'panic_count' not in metrics,
              f'rc={rc} metrics={metrics}')
    tmp = tempfile.mkdtemp()
    os.makedirs(os.path.join(tmp, 'qemu-out'), exist_ok=True)
    with open(os.path.join(tmp, 'qemu-out/result.json'), 'w') as f:
        json.dump({'status': 'no_panic_observed'}, f)
    rc, out, metrics = run_block(tmp)
    check('HFS metric: an unreadable ring leaves hfs_errors unmeasured (#124)',
          rc == 0 and 'hfs_errors' not in metrics
          and 'hfs_errors not measured' in out,
          f'rc={rc} metrics={metrics}')

    # W2 (issue #5): the dock in this image carries one centered Safari
    # icon, not the four-slot layout. Run 47508939412 tapped 432 2210
    # (the four-slot guess) and hit empty dock. The center is measured
    # from the live7 home capture screenD.png (1125x2436): the icon
    # tile spans x 473..652, y 2175..2354.
    text = open(WORKFLOW, encoding='utf-8').read()
    check('Safari dock tap uses the measured single-icon center',
          'tap 562 2265' in text and 'tap 432 2210' not in text)
    check('Safari drive types a real host and presses return',
          '--type "example.com"' in text and '--outdir qemu-out ret' in text
          and '--outdir qemu-out cmd+l' in text)
    check('Safari screen is staged with the run logs',
          text.count('qemu-out/safari.png') >= 2,
          f'count={text.count("qemu-out/safari.png")}')
    check('the drive saves home/spotlight diagnostics and has a Spotlight fallback',
          'qemu-out/home.png' in text and 'qemu-out/spotlight.png' in text
          and '--outdir qemu-out cmd+space' in text
          and '--type "Safari"' in text)
    check('a virtio smoke shorter than the UI gate fails loudly (#105)',
          "inputs.net == 'virtio'" in text
          and '!inputs.skip_smoke' in text
          and 'fromJSON(inputs.secs) < 2400' in text
          and 'needs secs >= 2400' in text)
    check('the smoke keeps the display awake with sweetfb_alwayson (#5)',
          'sweetfb_alwayson=1' in text
          and 'sweetfb_alwayson' in open(
              os.path.join(os.path.dirname(WORKFLOW), 'xnu.yml'),
              encoding='utf-8').read())
    check('the network tool inventory lists guest-absolute symlinks (#100)',
          '-L "/mnt/iosroot/$p"' in text
          and 'symlink target:' in text)
    check('the panic metric counts a ring panic and leaves uncertain runs unmeasured (#107)',
          "panic_seen = bool(log is not None and re.search(" in text
          and "status == 'panic' or panic_seen" in text
          and "status == 'no_panic_observed'" in text)
    check('wait-guest leaves 10 minutes of the virtio run for the Safari drive (#5, #126)',
          'WAIT_DEADLINE=${{ inputs.secs }}' in text
          and 'WAIT_DEADLINE=$(( ${{ inputs.secs }} - 600 ))' in text
          and '--deadline "$WAIT_DEADLINE"' in text)
    check('virtio probes from 10% and polls every 60 s so the guest stays awake',
          'WAIT_START=$(( ${{ inputs.secs }} * 10 / 100 ))' in text
          and 'WAIT_POLL=60' in text
          and '--start "$WAIT_START"' in text
          and '--poll "$WAIT_POLL"' in text
          and 'WAIT_START=$(( ${{ inputs.secs }} * 25 / 100 ))' in text)
    check('the app-exec gate is enforced only when a home snapshot exists (#5)',
          'secs }}" -ge 2400 ] && [ "$SNAPSHOT_TAKEN" = "1" ]' in text
          and 'app-exec check report-only (no home-band snapshot)' in text)
    check('the UI drive waits for a real home screen, not a locked device (#5)',
          'if [ "$SNAPSHOT_TAKEN" = "1" ]; then' in text
          and 'guest never reached home -- skipping the app drive' in text
          and ('if [ "${{ inputs.net }}" = "virtio" ]'
               ' && [ "$SNAPSHOT_TAKEN" = "1" ]; then') in text)
    check_kernel_pin(text)

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
