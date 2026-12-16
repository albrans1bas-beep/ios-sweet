#!/usr/bin/env python3
"""Boot a SWEETXNU payload (tools/mkpayload.py) in QEMU's virt board.

  qemu-sweet.py PAYLOAD OUTDIR [--secs N] [--gdb]

Does what shim/loader.c does on the phone, but on the host: places the
kernel segments, ADT and boot_args at their physical addresses and starts
the CPU at a 6-instruction stub that jumps to the entry with x0 = boot_args.
virt RAM starts at 0x40000000; with 4G it covers the phone's framebuffer
(0x9c000000) and the kernel's phys_base (0xb0000000) as plain memory.

After N seconds (or when the guest stops) it writes into OUTDIR:
  fb.png     the 1125x2436 framebuffer (what the phone screen would show)
  regs.txt   QEMU's view of CPU state
  qemu.log   guest faults and unimplemented accesses (-d guest_errors,unimp)

With --kernel KERNEL (the matching unstripped Mach-O), also decode the
framebuffer using its iso_font into fb.txt and write result.json. This is a
snapshot of the circular screen, not a complete boot log. --fail-on-panic
returns 2 when a panic is visible; absence of a panic does not prove boot.
An undecodable or blank screen returns 3 with --fail-on-panic.
With --watchdog SECS, a run whose outputs (serial.txt, qemu.log, framebuffer
dumps, metrics.json) stop changing for SECS seconds is stopped early: the
guest is hung (PLAN-V2 R9), result.json records status watchdog_hung and the
exit code is 4. Same rule as tools/sweet-watchdog.py, wired into the
launcher so a hung boot does not burn the whole --secs. 0 disables it.
Does not apply with --gdb.
With --net, attach a USB CDC-Ethernet adapter on QEMU user NAT (guest
10.0.2.15) so iOS binds it as ue0; see docs/VIRTIO-NET.md. With
--net-virtio, attach a virtio-net device on the same user NAT instead,
for the in-progress guest virtio-net driver (boot arg sweetnet=1,
interface vnet0); the virt board has no PCI bus, so this is the mmio
`-device virtio-net-device`, never `-device virtio-net-pci`. Without
either flag the guest has no network device at all and Safari shows a
blank page (issue #5) — the launcher says so on stderr and records
network: none in result.json, instead of letting the empty page imply a
render bug.
With --bridge, attach the virtio-console channel the guest bridge
(sweetbridge helper) talks on, at a TCP loopback endpoint
(OUTDIR/bridge.txt holds it, tcp:127.0.0.1:PORT); see
docs/GUEST-BRIDGE.md. Off until the helper ships.
With --settings FILE, read the runner settings (tools/sweet-settings.py:
RAM, vCPUs, panel, tb-size, GPU, input, display, CPU) from FILE and use
them as defaults; any flag given on the command line wins over the file.
ram_gib only raises the RAM floor (the payload decides the real size) and
scale is a viewer concern, so the launcher does not consume it. The
effective settings land in result.json, so a CI log shows what ran.
With --max-log MB, the launcher caps qemu.log: when the file passes MB
(default 64, 0 disables), it asks QEMU to reopen its log (HMP `logfile`)
and moves the closed file to qemu.log.1, so one forgotten -d flag can
never cost 15 GB again (issue #7). The cap is best-effort: a failed
rotation warns once and is not retried, and the run continues.
"""
import argparse, importlib.util, json, os, platform, re, shlex, shutil, socket, struct, subprocess, sys, time, zlib

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

FB_BASE, FB_W, FB_H = 0x9c000000, 1125, 2436   # --panel may override
FB_STRIDE = FB_W * 4
# Widest row fb_stride() will ever accept (its range check caps at FB_W*8).
# A pmemsave must read this many bytes per row: the guest aligns rows to
# 256 bytes (4500 -> 4608 for a 1125 panel), and a save sized for a
# narrower stride leaves the last rows short and write_png dies on them
# (issue #69, rootfs run 47319157477).
FB_STRIDE_MAX = FB_W * 8
PAGE = 0x4000
STUB_PA = 0x40200000	# above the dtb QEMU places at RAM base
BOOT_LINE_LENGTH = 608


def build_image(payload):
    """Return (phys_base, ram_image, boot_args_pa, entry_pa, virt_base)."""
    magic, ver, nsegs = struct.unpack_from('<8sII', payload, 0)
    assert magic == b'SWEETXNU' and ver == 1, 'not a SWEETXNU v1 payload'
    virt_base, entry_va, adt_off, adt_size, kernel_end, phys_base, mem_size = \
        struct.unpack_from('<7Q', payload, 0x10)
    cmdline = payload[0x48:0x48 + BOOT_LINE_LENGTH]
    delta = phys_base - virt_base
    adt_pa = kernel_end + delta
    ba_pa = (adt_pa + adt_size + PAGE - 1) & ~(PAGE - 1)
    top = ba_pa + PAGE
    img = bytearray(top - phys_base)
    for i in range(nsegs):
        vmaddr, vmsize, foff, fsize = struct.unpack_from('<4Q', payload, 0x2a8 + 32 * i)
        o = vmaddr + delta - phys_base
        img[o:o + fsize] = payload[foff:foff + fsize]
    img[adt_pa - phys_base:adt_pa - phys_base + adt_size] = payload[adt_off:adt_off + adt_size]
    ba = struct.pack('<HH4x4Q6QI4xQI', 2, 2, virt_base, phys_base, mem_size, top,
                     FB_BASE, 1, FB_STRIDE, FB_W, FB_H, 32, 0, adt_pa - delta, adt_size)
    ba += cmdline + b'\0' * 4 + struct.pack('<QQ', 0, mem_size)
    assert len(ba) == 736
    img[ba_pa - phys_base:ba_pa - phys_base + len(ba)] = ba
    return phys_base, bytes(img), ba_pa, entry_va + delta, virt_base


def stub(ba_pa, entry_pa):
    # ldr x0, =ba ; ldr x1, =entry ; br x1 ; nop ; .quad ba ; .quad entry
    return struct.pack('<4I2Q', 0x58000080, 0x580000a1, 0xd61f0020, 0xd503201f, ba_pa, entry_pa)


def write_png(path, raw, stride=None):
    stride = FB_STRIDE if stride is None else stride
    rows = []
    for y in range(FB_H):
        line = raw[y * stride:y * stride + FB_W * 4]
        if len(line) < FB_W * 4:
            # A killed QEMU or a pmemsave shorter than the stride leaves
            # the tail short; pad instead of dying on the slice assignment
            # (run 106 died here and lost the whole smoke step).
            line = line.ljust(FB_W * 4, b'\0')
        rgb = bytearray(FB_W * 3)	# a8r8g8b8 little endian = B G R A in memory
        rgb[0::3], rgb[1::3], rgb[2::3] = line[2::4], line[1::4], line[0::4]
        rows.append(b'\0' + bytes(rgb))
    chunk = lambda t, d: struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d))
    png = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', FB_W, FB_H, 8, 2, 0, 0, 0))
    png += chunk(b'IDAT', zlib.compress(b''.join(rows), 6)) + chunk(b'IEND', b'')
    open(path, 'wb').write(png)


def ring_text(ring, total):
    """Reconstruct the kernel log text from pmemsave bytes (sweetlog-extract)."""
    if not ring or len(total) < 8:
        return ''
    n = struct.unpack('<Q', total[:8])[0]
    span = min(n, len(ring))
    start = (n - span) % len(ring)
    data = ring[start:start + span]
    if len(data) < span:
        data += ring[:span - len(data)]
    return data.decode('utf-8', 'replace')


def fb_stride(outdir, tag=''):
    """Row stride of the panel the host reads (the *destination*).

    The SWEET FB: swap ... bpr N log reports the source IOSurface's
    row bytes (4608 for a 1125-wide surface). The compositor copies that
    surface into the boot framebuffer, whose row bytes are the panel
    stride logged by AppleCLCD (4500). Decoding with the source bpr
    shifted every row (run 117 FBDBG: dst rowBytes 4500, src bpr 4608),
    so the destination stride is always the boot stride; the ring is no
    longer consulted for it.
    """
    return FB_STRIDE


def payload_data(payload, va, size):
    """Read initialized segment bytes by VA (the payload has no slide)."""
    nsegs = struct.unpack_from('<I', payload, 12)[0]
    for i in range(nsegs):
        vmaddr, _, foff, fsize = struct.unpack_from('<4Q', payload, 0x2a8 + 32 * i)
        if vmaddr <= va and va + size <= vmaddr + fsize:
            offset = foff + va - vmaddr
            return payload[offset:offset + size]
    raise ValueError(f'VA {va:#x}+{size:#x} not in initialized payload segments')


def decode_screen(raw, font, stride=None):
    """Exact glyph matching for pe_serial.c's 2x, white-on-black fbcon."""
    stride = FB_STRIDE if stride is None else stride
    glyphs = {font[c * 16:(c + 1) * 16]: chr(c) for c in range(32, 127)}
    rows, unknown = [], 0
    for row in range(FB_H // 32):
        chars = []
        for col in range(FB_W // 16):
            glyph = bytearray(16)
            for y in range(16):
                offset = (row * 32 + y * 2) * stride + col * 16 * 4
                for x in range(8):
                    if raw[offset + x * 8:offset + x * 8 + 4] == b'\xff' * 4:
                        glyph[y] |= 1 << x
            key = bytes(glyph)
            char = glyphs.get(key, '?')
            unknown += key not in glyphs
            chars.append(char)
        rows.append(''.join(chars).rstrip())
    return '\n'.join(rows).rstrip() + '\n', unknown


def screen_result(screen, unknown):
    if 'panic(cpu ' in screen or 'SWEET EARLY PANIC:' in screen:
        status = 'panic'
    elif unknown:
        status = 'incomplete_decode'
    elif screen.strip():
        status = 'no_panic_observed'
    else:
        status = 'blank_screen'
    return {'status': status, 'unknown_glyphs': unknown, 'snapshot_only': True}


def qmp_session(sock_path):
    """Open QMP and negotiate capabilities; returns (socket, call).

    POSIX: unix:... socket at sock_path. The 'host;port' spelling is the
    cross-platform TCP form: main() writes it on Windows (no AF_UNIX in
    those QEMU builds) and the sibling tools' parse_endpoint() builds it
    from a --mon tcp:HOST:PORT argument, so it connects over TCP on every
    platform -- on Linux the old code only tried TCP on Windows and
    mistook '127.0.0.1;PORT' for a unix socket path (ENOENT)."""
    if ';' in sock_path:
        host, port = sock_path.split(';', 1)
        s = socket.create_connection((host, int(port)))
    else:
        s = socket.socket(socket.AF_UNIX)
        s.connect(sock_path)
    # A wedged or busy QEMU must not block a caller (the live viewer) forever:
    # time the call out instead so the UI stays responsive.
    s.settimeout(20)
    f = s.makefile('rw')
    f.readline()

    def call(execute, **args):
        f.write(json.dumps({'execute': execute, 'arguments': args}) + '\n')
        f.flush()
        while True:
            line = f.readline()
            if not line:
                raise TimeoutError('QMP closed while waiting for ' + execute)
            r = json.loads(line)
            if 'return' in r or 'error' in r:
                return r

    call('qmp_capabilities')
    return s, call


def send_input(sock_path, events, device='sweetgpu'):
    """QMP input-send-event (abs/btn/rel/key) to the guest's input devices.

    events: [{'type': 'abs', 'data': {'axis': 'x', 'value': v}}, ...]
    device: the GRAPHICS device id owning a QemuConsole (qemu-sweet.py --gpu),
    which is what QMP requires here -- naming the virtio-tablet instead fails
    with 'Device ... is not bound to a QemuConsole'. Events entering through
    the console are routed on to the guest's virtio-input device.
    Returns True when QEMU accepted the batch."""
    s, call = qmp_session(sock_path)
    args = {'events': events}
    if device:
        args['device'] = device
    try:
        r = call('input-send-event', **args)
    finally:
        s.close()
    if 'error' in r:
        print(f'qmp input-send-event: {r["error"]}', file=sys.stderr)
        return False
    return True


def send_key(sock_path, qcode, hold_ms=100):
    """QMP send-key: press and release a QEMU key code (home, power, ...)."""
    s, call = qmp_session(sock_path)
    try:
        r = call('send-key', keys=[{'type': 'qcode', 'data': qcode}],
                 **{'hold-time': hold_ms})
    finally:
        s.close()
    if 'error' in r:
        print(f'qmp send-key {qcode}: {r["error"]}', file=sys.stderr)
        return False
    return True


def qmp_commands(call, cmds, pmemsaves, required=False):
    out = []
    for c in cmds:
        r = call('human-monitor-command', **{'command-line': c})
        if 'error' in r:
            print(f'qmp {c!r}: {r["error"]}', file=sys.stderr)
        out.append(r.get('return', ''))
    for addr, size, filename in pmemsaves:
        # Native QMP avoids HMP's parsing of '-' in paths.
        r = call('pmemsave', val=addr, size=size, filename=filename)
        if 'error' in r:
            message = f'qmp pmemsave {filename}: {r["error"]}'
            if required:
                raise OSError(message)
            print(message, file=sys.stderr)
    return out


def qmp(sock_path, *cmds, pmemsaves=()):
    sock, call = qmp_session(sock_path)
    with closing(sock):
        return qmp_commands(call, cmds, pmemsaves)


def pause_for_final_capture(call):
    reply = call('stop')
    if reply.get('return') != {} or 'error' in reply:
        raise OSError(f'QMP stop failed: {reply}')
    reply = call('query-status')
    status = reply.get('return')
    if 'error' in reply or not isinstance(status, dict) or status.get('running') is not False:
        raise OSError(f'QMP could not confirm a stopped guest: {reply}')


def capture_final_symbols(call, out, dumps, slide):
    """Publish the requested set only after QMP and every byte count agree."""
    with TemporaryDirectory(dir=out) as tmp:
        saves = [(va + slide, size, str(Path(tmp) / f'{name}.bin'))
                 for name, va, size in dumps]
        qmp_commands(call, (), saves, required=True)
        for _, size, filename in saves:
            actual = os.path.getsize(filename)
            if actual != size:
                raise OSError(f'{filename}: expected {size} bytes, got {actual}')
        try:
            for _, _, filename in saves:
                path = Path(filename)
                path.replace(Path(out) / path.name)
        except OSError:
            for name, _, _ in dumps:
                (Path(out) / f'{name}.bin').unlink(missing_ok=True)
            raise


def _print_safe(text):
    """Print a startup diagnostic without ever failing the launch.

    The QEMU version banner or install path can hold characters the
    stdout stream cannot encode (issue #73: a CP1252 banner decoded
    with errors='replace' leaves U+FFFD, which a CP1252 stdout
    rejects; an accented install path does the same under ASCII
    stdout). The diagnostic is informational — the comment above it
    says never to fail the launch on it — so on UnicodeEncodeError
    re-print with backslashreplace against the stream's own encoding:
    the line always lands, as escapes, and the launch proceeds.
    """
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, 'encoding', None) or 'utf-8'
        print(text.encode(enc, 'backslashreplace').decode(enc), flush=True)


def _hmp_quote(path):
    """Quote a path for QEMU's HMP parser (issue #12).

    HMP splits an unquoted argument on spaces, so a path with a space
    is rejected as "extraneous characters at the end of line" — and
    QMP hands that monitor text back in the normal `return` field, not
    `error`, so an unquoted path used to look like success. Inside
    double quotes HMP treats backslash as an escape, so backslashes
    (every Windows separator) and double quotes are escaped first.
    """
    return '"' + path.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _logfile_ok(result, path):
    """True if a QMP reply to HMP `logfile` means QEMU switched files.

    A successful `logfile` returns an empty string. QEMU reports a
    rejected path the same way it reports any HMP diagnostic: as text
    in the normal `return` field (issue #12), so a non-empty return is
    a refusal even with no top-level `error`.
    """
    if 'error' in result:
        print(f'log rotate: QEMU refused logfile {path}: '
              f'{result["error"]}', file=sys.stderr)
        return False
    ret = result.get('return', '')
    if not isinstance(ret, str) or ret != '':
        print(f'log rotate: QEMU refused logfile {path}: '
              f'{ret!r}', file=sys.stderr)
        return False
    return True


def _fresh_rot_path(outdir):
    """A logfile switch target no earlier attempt created (issue #18).

    A previous run can leave its switch target behind when the switch
    back to qemu.log fails — QEMU keeps logging to it, so it holds the
    only copy of that run's post-switch diagnostics. The old code
    deleted that file up front (to keep the "QEMU created the target"
    check honest) and so erased the previous run's tail before even
    connecting to QMP. A fresh name per attempt keeps that check honest
    without touching anything an earlier attempt retained.
    """
    base = os.path.join(outdir, 'qemu.log.rot')
    for i in range(1000):
        candidate = f'{base}.{os.getpid()}.{i}'
        if not os.path.exists(candidate):
            return candidate
    return f'{base}.{os.getpid()}.{time.time_ns()}'


def rotate_log(mon, outdir, session_fn=None):
    """Rotate qemu.log through QEMU's HMP `logfile` command (issue #7).

    QEMU's `logfile <filename>` reopens the -d log at runtime (it has
    existed since QEMU 2.7), so the launcher can move the file out from
    under a running QEMU without restarting it:
      1. `logfile <tmp>` moves QEMU's writes off qemu.log,
      2. the now-closed qemu.log moves to qemu.log.1 (a rename of a
         closed file works on Windows too, which a rename of QEMU's
         open log would not),
      3. `logfile <qemu.log>` reopens a fresh log,
      4. anything QEMU wrote to the temp file in the switch window is
         appended to qemu.log.1, so no log line is silently dropped.
    Returns True on success, False on any failure — and a failure never
    raises: a log that cannot be rotated is the old behaviour (it keeps
    growing), not a reason to kill the run. main() stops retrying after
    the first failure, so a rejected rotation warns once instead of
    truncating the temp log every 2 s.
    The paths are HMP-quoted, a monitor diagnostic in the `return`
    field counts as a refusal, and the rename only happens after QEMU
    has actually created the switch target (issue #12) — otherwise the
    launcher could report success while QEMU kept writing to a file
    the launch loop no longer watches. The switch target is fresh per
    attempt (issue #18): output a previous run retained under
    qemu.log.rot is never deleted or folded, and only this attempt's
    file is folded into qemu.log.1 and removed after a successful
    switch back.
    """
    log = os.path.join(outdir, 'qemu.log')
    rotated = os.path.join(outdir, 'qemu.log.1')
    tmp = _fresh_rot_path(outdir)
    if not os.path.exists(log):
        return False
    try:
        open_session = session_fn or qmp_session
        s, call = open_session(mon)
        try:
            r = call('human-monitor-command',
                     **{'command-line': f'logfile {_hmp_quote(tmp)}'})
            if not _logfile_ok(r, tmp):
                return False
            if not os.path.exists(tmp):
                # QEMU said yes but created nothing: do not rename the
                # log it is still writing to.
                print(f'log rotate: QEMU accepted logfile {tmp} but '
                      f'created no file there', file=sys.stderr)
                return False
            os.replace(log, rotated)
            r = call('human-monitor-command',
                     **{'command-line': f'logfile {_hmp_quote(log)}'})
            if not _logfile_ok(r, log):
                # QEMU is still logging to tmp; leave it there (content
                # safe, odd name) instead of folding a live file away.
                return False
            if not os.path.exists(log):
                print(f'log rotate: QEMU accepted logfile {log} but '
                      f'created no file there', file=sys.stderr)
                return False
        finally:
            s.close()
    except Exception as e:  # noqa: BLE001 - best-effort rotation, never fatal
        print(f'log rotate: {type(e).__name__}: {e}', file=sys.stderr)
        return False
    try:
        if os.path.exists(tmp):
            with open(tmp, 'rb') as fh:
                tail = fh.read()
            if tail:
                with open(rotated, 'ab') as fh:
                    fh.write(tail)
            os.unlink(tmp)
    except OSError as e:
        print(f'log rotate: could not fold {tmp} into {rotated}: {e}',
              file=sys.stderr)
    return True


def macho_symbols(path):
    """Defined symbols of a little-endian Mach-O, for hosts without llvm-nm.

    Returns {name: vmaddr}; names keep their leading underscore like nm output.
    """
    data = open(path, 'rb').read()
    magic = data[:4]
    if magic not in (b'\xcf\xfa\xed\xfe', b'\xce\xfa\xed\xfe'):
        raise SystemExit(f'{path}: not a little-endian Mach-O file')
    is64 = magic == b'\xcf\xfa\xed\xfe'
    ncmds = struct.unpack_from('<I', data, 16)[0]
    off, symtab = (32 if is64 else 28), None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from('<II', data, off)
        if cmd == 0x2:	# LC_SYMTAB
            symtab = struct.unpack_from('<IIII', data, off + 8)
        off += cmdsize
    if not symtab:
        raise SystemExit(f'{path}: no LC_SYMTAB (stripped kernel?)')
    symoff, nsyms, stroff, _ = symtab
    entsize = 16 if is64 else 12
    symbols = {}
    for i in range(nsyms):
        base = symoff + i * entsize
        n_strx, n_type = struct.unpack_from('<IB', data, base)
        n_value = struct.unpack_from('<Q' if is64 else '<I', data, base + 8)[0]
        if n_strx == 0 or (n_type & 0xe0) or (n_type & 0x0e) == 0:	# N_STAB / N_UNDF
            continue
        end = data.index(b'\0', stroff + n_strx)
        symbols[data[stroff + n_strx:end].decode('utf-8', 'replace')] = n_value
    return symbols


def find_qemu(name='qemu-system-aarch64'):
    """QEMU is not on PATH on a stock Windows install; probe the usual places."""
    env = os.environ.get('QEMU_SYSTEM_AARCH64')
    if env and os.path.exists(env):
        return env
    p = shutil.which(name)
    if p:
        return p
    pf = os.environ.get('ProgramFiles', r'C:\Program Files')
    for d in (os.path.join(pf, 'QEMU'), os.path.join(pf, 'qemu'),
              r'C:\Program Files\QEMU', r'D:\QEMU', r'D:\qemu'):
        for exe in (name + '.exe', name):
            if os.path.exists(os.path.join(d, exe)):
                return os.path.join(d, exe)
    raise SystemExit(f'{name} not found: install QEMU or set QEMU_SYSTEM_AARCH64')
def find_qemu_img():
    exe = 'qemu-img.exe' if os.name == 'nt' else 'qemu-img'
    local = os.path.join(os.path.dirname(find_qemu()), exe)
    if os.path.exists(local):
        return local
    return exe


def check_qemu_img():
    """Fail cleanly when --overlay needs qemu-img and it is not installed.

    Run 46860894597 died with a FileNotFoundError traceback from the
    'qemu-img create' call because qemu-utils was installed after the
    smoke step; a one-line preflight turns that into a five-second
    diagnosis (issue #1). Checked here, before newest_snapshot() --
    that helper swallows OSError and returns None, which would
    misreport a missing qemu-img as '--resume: holds no snapshot'."""
    try:
        r = subprocess.run([find_qemu_img(), '--version'],
                           encoding='utf-8', errors='replace', capture_output=True, text=True, timeout=30)
    except OSError:
        hint = ('QEMU install (qemu-img ships with it)'
                if os.name == 'nt' else 'apt install qemu-utils')
        raise SystemExit(f'qemu-sweet: --overlay needs qemu-img ({hint})')
    if r.returncode != 0:
        raise SystemExit(f'qemu-sweet: qemu-img --version failed '
                         f'(rc={r.returncode})')




def newest_progress_mtime(outdir):
    """Newest mtime of the run outputs that prove the guest is progressing.

    Same watch set as tools/sweet-watchdog.py (serial.txt, qemu.log,
    metrics.json, mon.txt, fb-*.png, *.png/*.ppm); that tool owns the rule,
    this mirrors it so the launcher can check without a subprocess every
    0.2 s. None when no progress file exists yet."""
    names = ('serial.txt', 'qemu.log', 'metrics.json', 'mon.txt')
    newest = None
    for name in os.listdir(outdir):
        path = os.path.join(outdir, name)
        if not os.path.isfile(path):
            continue
        if name in names or name.startswith('fb-') or name.endswith(('.png', '.ppm')):
            mtime = os.path.getmtime(path)
            if newest is None or mtime > newest:
                newest = mtime
    return newest


def newest_snapshot(image):
    """Return the name of the last snapshot in a qcow2 image, or None.

    'qemu-img snapshot -l' prints a header, then one row per snapshot in
    creation order, so the last non-empty row is the newest one.
    """
    try:
        r = subprocess.run([find_qemu_img(), 'snapshot', '-l', image],
                           encoding='utf-8', errors='replace', capture_output=True, text=True)
    except OSError:
        return None
    if r.returncode != 0:
        return None
    rows = [ln.split() for ln in r.stdout.splitlines()[2:] if ln.strip()]
    if not rows:
        return None
    return rows[-1][1]


def effective_tb_size(tb_size, machine):
    """Effective TCG translation-cache size in MiB for this host.

    QEMU 11.1.3 caps the code-gen buffer at MAX_CODE_GEN_BUFFER_SIZE,
    which is 2 GiB on x86-64 (tcg/x86_64/tcg-target.h) and effectively
    unlimited on aarch64 (tcg/aarch64/tcg-target.h); tcg_region_init
    (tcg/region.c) clamps silently, with no warning in the QEMU log.
    So a requested 4096 MiB runs as 2048 MiB on an x86-64 host and as
    4096 MiB on an ARM64 host. See docs/TCG-TUNING.md section 3.
    """
    if machine in ('x86_64', 'AMD64') and tb_size > 2048:
        return 2048
    return tb_size


def load_settings_module():
    """The sweet-settings.py sibling (same importlib pattern as
    tools/sweet-runner.py): its load()/validate() own the schema, so the
    launcher never re-implements the key list or the ranges."""
    here = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(here, 'sweet-settings.py')
    if not os.path.exists(path):
        raise SystemExit(f'--settings needs {path} next to qemu-sweet.py')
    spec = importlib.util.spec_from_file_location('sweet_settings', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('payload'); ap.add_argument('outdir')
    ap.add_argument('--settings', metavar='FILE',
                    help='read runner settings (tools/sweet-settings.py) '
                         'from FILE and use them as defaults; an explicit '
                         'flag wins over the file. A missing file is an '
                         'error — a typo must not silently boot with '
                         'defaults; a bad file is refused by the settings '
                         'module itself.')
    ap.add_argument('--secs', type=float, default=20)
    ap.add_argument('--gdb', action='store_true', help='start halted, gdb stub on :1234, no timeout')
    ap.add_argument('--hmp', action='append', default=[], help='extra monitor command run after stop (repeatable), e.g. "x /8gx 0xfffffe..."')
    ap.add_argument('--smp', type=int, default=None,
                    help='vCPUs (the guest kernel must also be told cpus=N)')
    ap.add_argument('--tb-size', type=int, default=None,
                    help='TCG translation-cache size in MiB (default 4096; '
                         'docs/PERFORMANCE.md section 2: the laptop has the '
                         'RAM for 4 GiB, 2048 was the old value; on x86-64 '
                         'QEMU 11.1.3 silently clamps this to 2048, so the '
                         '4 GiB only takes effect on ARM64 hosts — see '
                         'docs/TCG-TUNING.md section 3)')
    ap.add_argument('--panel', metavar='WxH',
                    help='panel geometry; must match the ADT (mkadt.py --panel) and the sweetpanel boot-arg')
    ap.add_argument('--cpu', default=None)	# ARMv8.2 like Kryo 470, same ID_AA64MMFR0
    ap.add_argument('--kernel', help='matching unstripped kernel, for exact framebuffer text decoding (uses llvm-nm)')
    ap.add_argument('--display', choices=('sdl', 'gtk', 'egl-headless', 'none'), default=None,
                    help='graphics backend instead of -nographic; gives QEMU a QemuConsole so a '
                         'virtio-input device can be bound to it and driven by QMP')
    ap.add_argument('--gpu', action='store_true', default=None,
                    help='add virtio-gpu-pci,id=sweetgpu as an input injection entry point')
    ap.add_argument('--vnc', nargs='?', const=1, type=int, default=None, metavar='DISPLAY',
                    help='add a VNC console (127.0.0.1:DISPLAY) so pointer input has a handler; '
                         'required for QMP touch injection under -nographic')
    ap.add_argument('--input', choices=('both', 'tablet', 'keyboard'), default=None,
                    help='which virtio-input device to attach (0082 binds only the first)')
    ap.add_argument('--net', action='store_true',
                    help='attach a USB CDC-Ethernet adapter (qemu-xhci + '
                         'usb-net) on QEMU user NAT, so iOS binds it as ue0 '
                         '(docs/VIRTIO-NET.md approach 1); guest gets '
                         '10.0.2.15, no host setup')
    ap.add_argument('--net-virtio', action='store_true',
                    help='attach virtio-net on QEMU user NAT instead of '
                         'usb-net: -netdev user,id=net0 plus -device '
                         'virtio-net-device,netdev=net0 (mmio, not '
                         'virtio-net-pci). Needs the guest driver gated by '
                         'sweetnet=1; it names the interface vnet0. '
                         'Mutually exclusive with --net')
    ap.add_argument('--extra-args', metavar='ARGS', default='',
                    help='extra QEMU arguments appended verbatim to the '
                         'command line (shell-style quoting, e.g. '
                         '"--extra-args \'-device qemu-xhci,id=xhci2 '
                         '-netdev user,id=n1 -device usb-net,netdev=n1,'
                         'bus=xhci.2\'"); escape hatch for one-off device '
                         'experiments (issue #5) — appended last, so they '
                         'win where QEMU takes the last value. A hand-built '
                         'QEMU line loses the launcher plumbing (mon.txt, '
                         'fb.png, qemu.log), so experiment through this '
                         'flag instead')
    ap.add_argument('--bridge', action='store_true',
                    help='attach the virtio-console bridge channel '
                         '(virtio-serial + virtserialport org.sweet.bridge) '
                         'so sweetctl launch/install can reach the guest '
                         'helper; TCP loopback endpoint in '
                         'OUTDIR/bridge.txt; off until the helper ships '
                         '(docs/GUEST-BRIDGE.md rung 2)')
    ap.add_argument('--loadvm', metavar='NAME',
                    help='resume from a QEMU snapshot in the overlay (needs a qcow2 overlay with that snapshot)')
    ap.add_argument('--resume', action='store_true',
                    help='resume from the newest snapshot in the overlay: seconds instead of a '
                         'cold boot. Refused when the overlay does not exist yet.')
    ap.add_argument('--overlay', action='store_true',
                    help='write through a throwaway qcow2 overlay so the base '
                         'image survives hard kills (recommended for local boots)')
    ap.add_argument('--disk', help='raw disk image appended as virtio-blk on the first virtio-mmio transport (0x0a000000, kernel 0082+)')
    ap.add_argument('--dump-symbol', action='append', default=[], metavar='NAME:SIZE',
                    help='at snapshot time pmemsave the kernel global NAME (SIZE bytes, 0x.. ok) to OUTDIR/NAME.bin; repeatable, requires --kernel')
    ap.add_argument('--fail-on-panic', action='store_true', help='exit 2 for a visible panic, 3 for incomplete/blank decoding; requires --kernel')
    ap.add_argument('--snap-every', type=float, default=0, metavar='SECS',
                    help='save fb-NNNs.png every SECS seconds of guest time (0 = only the final one)')
    ap.add_argument('--watchdog', type=float, default=0, metavar='SECS',
                    help='stop QEMU early when no run output (serial.txt, '
                         'qemu.log, framebuffer dumps, metrics.json) has '
                         'changed for SECS seconds — the guest-hang watchdog '
                         '(tools/sweet-watchdog.py, same rule) wired into '
                         'the launcher; exit 4 with status watchdog_hung in '
                         'result.json; 0 disables (default); does not apply '
                         'with --gdb')
    ap.add_argument('--max-log', type=int, default=64, metavar='MB',
                    help='cap qemu.log at MB megabytes: when the file '
                         'passes the cap the launcher rotates it to '
                         'qemu.log.1 through QEMU (HMP logfile), keeping '
                         'one previous log (issue #7: one forgotten -d flag '
                         'grew a log to 14.68 GB); 0 disables the cap')
    a = ap.parse_args()
    if a.watchdog < 0:
        ap.error('--watchdog needs SECS >= 0')
    if a.max_log < 0:
        ap.error('--max-log needs MB >= 0')
    if a.fail_on_panic and not a.kernel:
        ap.error('--fail-on-panic requires --kernel')
    if a.dump_symbol and not a.kernel:
        ap.error('--dump-symbol requires --kernel')
    if a.net and a.net_virtio:
        ap.error('--net and --net-virtio are mutually exclusive '
                 '(both use net0)')
    settings = None
    if a.settings:
        if not os.path.exists(a.settings):
            ap.error(f'--settings: no such file: {a.settings}')
        # load() exits on bad JSON, an unknown key or an out-of-range
        # value, and fills in defaults for keys the file omits.
        settings = load_settings_module().load(a.settings)
        # Settings are defaults; an explicit flag wins over the file.
        if a.smp is None: a.smp = settings['smp']
        if a.tb_size is None: a.tb_size = settings['tb_size']
        if a.panel is None: a.panel = settings['panel']
        if a.cpu is None: a.cpu = settings['cpu']
        if a.display is None: a.display = settings['display']
        if a.input is None: a.input = settings['input']
        if a.gpu is None: a.gpu = settings['gpu']
        print(f'settings: {a.settings} (smp={a.smp}, panel={a.panel}, '
              f'tb-size={a.tb_size}, input={a.input}, display={a.display}, '
              f'cpu={a.cpu}, gpu={a.gpu}, ram_gib>={settings["ram_gib"]})',
              file=sys.stderr)
    if a.smp is None: a.smp = 1
    if a.tb_size is None: a.tb_size = 4096
    if a.cpu is None: a.cpu = 'cortex-a76'
    if a.input is None: a.input = 'both'
    if a.gpu is None: a.gpu = False
    payload = open(a.payload, 'rb').read()
    font = None
    symbols = {}
    if a.kernel:
        nm = shutil.which('llvm-nm')
        if nm:
            for line in subprocess.check_output([nm, '--defined-only', a.kernel], encoding='utf-8', errors='replace', text=True).splitlines():
                parts = line.split()
                if len(parts) >= 3:
                    symbols[parts[-1]] = int(parts[0], 16)
        else:
            symbols = macho_symbols(a.kernel)	# Windows: no llvm-nm installed
        fonts = [va for name, va in symbols.items() if name == '_iso_font']
        if len(fonts) != 1:
            ap.error('kernel must contain exactly one _iso_font symbol')
        font = payload_data(payload, fonts[0], 256 * 16)
    named_dumps = {}
    for spec in a.dump_symbol:
        name, _, size = spec.rpartition(':')
        if not name or not size:
            ap.error(f'--dump-symbol expects NAME:SIZE, got {spec!r}')
        if name not in symbols:
            name = '_' + name
        if name not in symbols:
            ap.error(f'symbol {spec!r} not in the kernel')
        basename = name.lstrip('_')
        if not basename or '/' in basename or '\\' in basename or ':' in basename:
            ap.error(f'unsafe dump filename for symbol {name!r}')
        named_dumps[basename] = (basename, symbols[name], int(size, 0))
    dumps = named_dumps.values()
    os.makedirs(a.outdir, exist_ok=True)
    out = os.path.abspath(a.outdir)
    q_out = out.replace('\\', '/')	# QEMU chardev paths: forward slashes on Windows

    # Invalidate final artifacts before launch, even if the guest exits before capture.
    for name in ('fb.png', 'fb.txt', 'fb.raw', 'regs.txt'):
        (Path(out) / name).unlink(missing_ok=True)

    # A requested log member must not pair with its counterpart from an old run.
    final_names = set(named_dumps)
    log_pair = {'sweet_log_ring', 'sweet_log_total'}
    if final_names & log_pair:
        final_names.update(log_pair)
    for name in final_names:
        (Path(out) / f'{name}.bin').unlink(missing_ok=True)

    phys_base, img, ba_pa, entry_pa, virt_base = build_image(payload)
    open(f'{out}/ram.bin', 'wb').write(img)
    open(f'{out}/stub.bin', 'wb').write(stub(ba_pa, entry_pa))
    print(f'phys_base={phys_base:#x} boot_args={ba_pa:#x} entry={entry_pa:#x}', file=sys.stderr)

    mon = f'{out}/mon.sock'
    if os.name == 'nt':
        # No usable AF_UNIX on Windows QEMU builds: pick a free TCP port.
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        mon_port = probe.getsockname()[1]
        probe.close()
        mon_arg = f'tcp:127.0.0.1:{mon_port},server,nowait'
        # qmp_session() reads this as the 'host;port' TCP form. Keeping
        # the outdir path in front (the old spelling) made the host a
        # filesystem path, so every QMP call -- including log rotation
        # and the shutdown dump -- failed to resolve. mon.txt below is
        # the canonical endpoint consumers already read.
        mon = f'127.0.0.1;{mon_port}'
        sock_path = None
    else:
        mon_arg = f'unix:{mon},server,nowait'
        sock_path = mon
    if sock_path and os.path.exists(sock_path):
        os.unlink(sock_path)
    # Host-side tools attach through this file.  Write the CANONICAL endpoint,
    # never QEMU's chardev argument: 'unix:/path,server,nowait' would make
    # every client connect to a path with ',server,nowait' glued on (ENOENT).
    endpoint = (f'tcp:127.0.0.1:{mon_port}' if os.name == 'nt'
                else f'unix:{mon}')
    open(f'{out}/mon.txt', 'w').write(endpoint + '\n')
    # virt RAM starts at 0x40000000: cover the payload's RAM (mkadt.py --highmem needs 8G).
    mem_size = struct.unpack_from('<Q', payload, 0x40)[0]
    ram_gib = max(4, -(-(phys_base + mem_size - 0x40000000) // (1 << 30)))
    if settings is not None:
        # ram_gib is a floor, not the final size: the payload decides the
        # real size, the settings file only asks for at least this much.
        ram_gib = max(ram_gib, settings['ram_gib'])
    qemu = find_qemu()
    global FB_W, FB_H, FB_STRIDE, FB_STRIDE_MAX
    if a.panel:
        _w, _h = a.panel.lower().split('x')
        FB_W, FB_H, FB_STRIDE = int(_w), int(_h), int(_w) * 4
        FB_STRIDE_MAX = int(_w) * 8
        print(f'panel {FB_W}x{FB_H} stride {FB_STRIDE}', flush=True)
    if a.display == 'gtk':
        # QEMU rescales the panel itself (zoom-to-fit): no per-frame copy
        # through QMP, which is what tools/sweet-view.py has to do.
        display_args = ['-display', 'gtk,zoom-to-fit=on']
    else:
        display_args = ['-display', a.display] if a.display else ['-nographic']
    tb_size = effective_tb_size(a.tb_size, platform.machine())
    if tb_size != a.tb_size:
        print(f'tb-size: requested {a.tb_size} MiB, effective {tb_size} MiB '
              f'on {platform.machine()} (QEMU 11.1.3 clamps x86-64 to 2048; '
              'docs/TCG-TUNING.md section 3)', flush=True)
    cmd = [qemu, '-M', 'virt,gic-version=3', '-cpu', a.cpu, '-smp', str(a.smp), '-m', f'{ram_gib}G',
           # iOS generates ~5 GB of translated code per boot; the 1 GiB
           # default code cache fills and flushes fully every few minutes
           # (vphone-linux measured 14 flushes in 49 min), retranslating
           # everything the guest runs next.  S1 (docs/PERFORMANCE.md
           # section 2): 4096 MiB requested, up from 2048 — but QEMU
           # 11.1.3 silently clamps it to 2048 on x86-64 hosts, so the
           # full 4096 only takes effect on ARM64 hosts.
           '-accel', f'tcg,tb-size={tb_size}']
    if a.gpu:
        # QMP input-send-event targets a *graphics device* (console owner) and
        # the console then routes the event to the guest's input device, so
        # the emulated GPU exists purely as an injection entry point.
        display_args += ['-device', 'virtio-gpu-pci,id=sweetgpu']
    # Issue #69: say which emulator is about to run, once, before it
    # starts. Run 47026742660 polled a 0.8 % panel for 48 min while the
    # guest was alive, and nothing in the log said which QEMU ran or what
    # display it was given: qemu_vphone defaults to false, so the fork
    # build step is skipped and find_qemu() silently falls back to the
    # apt 8.2.2 install; and the smoke passes --gpu with no --display, so
    # the launcher resolves -nographic. A black panel with chrome is
    # exactly what the wrong emulator (or a display with no GL) looks
    # like, so the next run has to show it. Never fail the launch on
    # this: a --version that cannot run is itself the diagnosis.
    try:
        _ver = subprocess.run([qemu, '--version'], encoding='utf-8',
                              errors='replace', capture_output=True,
                              text=True, timeout=30)
        _first = (_ver.stdout.splitlines()[0].strip()
                  if _ver.stdout else '(no output)')
    except (OSError, subprocess.SubprocessError):
        _first = '(could not run --version)'
    _print_safe(f'qemu: {qemu} ({_first})')
    _print_safe(f'display: {" ".join(display_args)}')
    if a.net_virtio:
        _print_safe('network: virtio-net-device on user NAT (guest '
                    '10.0.2.15, interface vnet0; needs the sweetnet=1 '
                    'boot arg)')
    cmd += display_args + [
           '-nodefaults', '-serial', f'file:{q_out}/serial.txt', '-qmp', mon_arg,
           # -d int is gone on purpose (issue #7): it logs every IRQ
           # exception entry, and this guest takes interrupts constantly,
           # so qemu.log grew 44 MB/min to 1.47 GB in one session.
           # guest_errors,unimp still catch the faults that matter.
           '-d', 'guest_errors,unimp', '-D', f'{out}/qemu.log', '-no-reboot',
           '-device', f'loader,file={out}/ram.bin,addr={phys_base:#x},force-raw=on',
           '-device', f'loader,file={out}/stub.bin,addr={STUB_PA:#x},force-raw=on',
           '-device', f'loader,addr={STUB_PA:#x},cpu-num=0']
    if a.disk:
        disk = a.disk
        if a.overlay:
            # All guest writes land in a throwaway qcow2 overlay; the base
            # image stays pristine no matter how the run ends. A hard-killed
            # QEMU with a mounted, dirty HFS+ volume corrupts the image for
            # good (no hfsprogs on this host to repair it), so every local
            # boot should run on an overlay and delete it afterwards.
            # Preflight first: --overlay cannot do anything without
            # qemu-img (create, snapshot -l), and without this the
            # failure is a FileNotFoundError traceback (issue #1).
            check_qemu_img()
            ov = f'{out}/rootfs-overlay.qcow2'
            if a.resume and not a.loadvm:
                # Instant-on path: pick the newest snapshot in this overlay.
                if not os.path.exists(ov):
                    ap.error(f'--resume: {ov} does not exist yet; boot once with '
                             '--overlay --snap-every to create snapshots')
                a.loadvm = newest_snapshot(ov)
                if not a.loadvm:
                    ap.error(f'--resume: {ov} holds no snapshot')
                print(f'--resume: newest snapshot is {a.loadvm!r}', flush=True)
            if a.loadvm and os.path.exists(ov):
                # Resuming: the snapshot lives in this overlay, keep it.
                print(f'resuming from {a.loadvm!r} in {ov}', flush=True)
            else:
                if os.path.exists(ov):
                    os.unlink(ov)
                subprocess.run([find_qemu_img(), 'create', '-f', 'qcow2', '-F',
                                'raw', '-b', disk, ov], check=True)
            disk = ov
        cmd += ['-drive', f'file={disk},format={"qcow2" if a.overlay else "raw"},if=none,id=hd0',
                '-device', 'virtio-blk-device,drive=hd0']
    # Input: the guest polls these two virtio-mmio devices (patch 0082) and
    # turns them into HID events; sweet-view.py injects via QMP.
    # kernel 0082 binds only the FIRST virtio-input it finds in the mmio
    # window, so attaching both means the keyboard wins and touch is dead.
    # --input picks which one is present until the driver takes several.
    want = a.input
    if want in ('both', 'tablet'):
        # the id is what QMP input-send-event targets: without a device name
        # the event goes to a display handler and never reaches the guest.
        cmd += ['-device', 'virtio-tablet-device,id=sweettab']
    if want in ('both', 'keyboard'):
        cmd += ['-device', 'virtio-keyboard-device']
    # Issue #5: a usb-net attached through --extra-args is a NIC too.
    # --net-virtio is a NIC as well: it must silence the "no network
    # device" notice even though it does not use AppleUSBEthernet.
    has_net = (a.net or a.net_virtio
               or bool(a.extra_args and 'usb-net' in a.extra_args))
    if a.net:
        # W2 (docs/VIRTIO-NET.md approach 1): iOS ships no virtio-net
        # driver, so give the guest a device it already knows — a USB
        # CDC-Ethernet adapter, which AppleUSBEthernet binds as ue0.
        # The virt machine has no USB bus by default, hence qemu-xhci.
        # -netdev user is QEMU's built-in NAT (guest 10.0.2.15, gateway
        # 10.0.2.2, DNS 10.0.2.3); no host setup, works on Windows too.
        # No hostfwd: inbound connections are not needed yet.
        cmd += ['-device', 'qemu-xhci,id=xhci',
                '-device', 'usb-net,netdev=net0',
                '-netdev', 'user,id=net0']
    if a.net_virtio:
        # W2, current path: the guest-side virtio-net driver (boot arg
        # sweetnet=1, interface vnet0) binds this mmio device. The virt
        # board has no PCI bus, so virtio-net-pci would be refused —
        # use the -device ...-device form like the other virtio devices
        # this launcher already attaches. Same -netdev user NAT as
        # --net: guest 10.0.2.15, gateway 10.0.2.2, DNS 10.0.2.3.
        cmd += ['-netdev', 'user,id=net0',
                '-device', 'virtio-net-device,netdev=net0']
    if not has_net:
        # Issue #5: without a NIC the guest shows Safari's blank page, and
        # a blank page reads like a render bug. Say so where the run starts,
        # with the fix attached, instead of leaving the user to guess.
        print('guest has no network device (see docs/VIRTIO-NET.md) - '
              'Safari will show a blank page; pass --net to attach usb-net',
              file=sys.stderr)
    if a.bridge:
        # W8 (docs/GUEST-BRIDGE.md rung 2, checklist item 1): the guest
        # bridge is a virtio-console channel, never the serial log port:
        # QEMU listens on a TCP socket chardev and the sweetbridge helper
        # opens the org.sweet.bridge port. sweetctl connects to that
        # endpoint and speaks length-prefixed JSON frames
        # (launch/install/clip/file). Off by default until the
        # guest-side helper ships; then the launcher turns it on and
        # sweetctl launch/install stop exiting 2. The endpoint is TCP
        # loopback on every host (issue #6): Windows QEMU has no
        # usable AF_UNIX, and one transport everywhere means no
        # os.name branch left to rot. The endpoint is written to
        # bridge.txt (mon.txt's convention) so sweetctl can find it
        # without a new flag.
        probe = socket.socket()
        probe.bind(('127.0.0.1', 0))
        bridge_port = probe.getsockname()[1]
        probe.close()
        bridge_endpoint = f'tcp:127.0.0.1:{bridge_port}'
        # QEMU has no 'tcp' chardev backend: -chardev tcp,... is refused
        # with "'tcp' is not a valid char driver name" (rootfs run
        # 46870937857, QEMU smoke test). The TCP listener is a 'socket'
        # chardev; the endpoint sweetctl connects to stays
        # tcp:127.0.0.1:PORT in bridge.txt.
        bridge_chardev = (f'socket,id=sweetbridge,host=127.0.0.1,'
                          f'port={bridge_port},server=on,wait=off')
        open(f'{out}/bridge.txt', 'w').write(bridge_endpoint + '\n')
        print(f'bridge endpoint: {bridge_endpoint}', file=sys.stderr)
        cmd += ['-chardev', bridge_chardev,
                '-device', 'virtio-serial-device',
                '-device', 'virtserialport,chardev=sweetbridge,'
                           'name=org.sweet.bridge']
    if a.loadvm:
        # QEMU restores RAM and devices from the qcow2 snapshot: the guest
        # continues where savevm was taken (seconds, not a 10 minute boot).
        cmd += ['-loadvm', a.loadvm]
    cmd += ['-global', 'virtio-mmio.force-legacy=false']
    if a.vnc is not None:
        # -nographic/-nodefaults leaves QEMU with no graphics console, so
        # QMP input-send-event has no handler for POINTER events and drops
        # them (keyboards still work: send-key uses the text console). A VNC
        # console exists only to give the input layer somewhere to route
        # pointer events to; nothing reads the VNC stream.
        cmd += ['-vnc', f'127.0.0.1:{a.vnc}']
    if a.gdb:
        cmd += ['-S', '-gdb', 'tcp::1234']
    if a.extra_args:
        # Escape hatch for one-off device experiments (issue #5): appended
        # last so these win where QEMU takes the last value; shlex keeps
        # quoted values intact.
        cmd += shlex.split(a.extra_args)
    print('RUN:', qemu, file=sys.stderr)
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL)
    if a.gdb:
        print('gdb stub on :1234; QMP socket:', mon, file=sys.stderr)
        p.wait()
        return
    t0 = time.time()
    next_snap = a.snap_every if a.snap_every > 0 else None
    hung, idle_s = False, 0.0
    last_progress, last_watch = t0, 0.0
    log_rotations, last_log_check, log_rotate_ok = 0, t0, True
    while p.poll() is None and time.time() - t0 < a.secs:
        time.sleep(0.2)
        if a.max_log and log_rotate_ok and time.time() - last_log_check >= 2:
            # Throttle the stat the same way as the watchdog scan: a log
            # passes the cap within 2 s of doing so, and a stat storm on
            # a slow Windows disk is not worth sub-second precision.
            last_log_check = time.time()
            try:
                log_size = os.path.getsize(f'{out}/qemu.log')
            except OSError:
                log_size = 0
            if log_size > a.max_log * 1024 * 1024:
                if rotate_log(mon, out):
                    log_rotations += 1
                    print(f'log rotate: qemu.log passed {a.max_log} MB '
                          f'({log_size // 1048576} MB); rotated to '
                          f'qemu.log.1 (rotation {log_rotations})',
                          file=sys.stderr)
                else:
                    # Best-effort: the run continues with the old
                    # behaviour (an unbounded log), just noisier.
                    log_rotate_ok = False
                    print('log rotate: failed; will not retry this run',
                          file=sys.stderr)
        if a.watchdog and time.time() - last_watch >= 2:
            # Throttle the directory scan: a hung guest is found within
            # 2 s of the deadline, and a stat storm on a slow Windows
            # disk is not worth sub-second precision.
            last_watch = time.time()
            newest = newest_progress_mtime(out)
            if newest is not None and newest > last_progress:
                last_progress = newest
            idle_s = time.time() - last_progress
            if idle_s > a.watchdog:
                print(f'watchdog: hung — no output for {idle_s:.0f}s '
                      f'(timeout {a.watchdog:.0f}s); stopping QEMU',
                      file=sys.stderr)
                hung = True
                break
        if next_snap is not None and time.time() - t0 >= next_snap:
            buf = f'{out}/fb-snap.raw'
            # Dump exactly the boot framebuffer: FB_STRIDE * FB_H. The
            # decoder uses the panel stride now, so the old FB_STRIDE_MAX
            # window (twice the panel, issue #113) only added I/O.
            ring_tag = f'-{int(next_snap):03d}s'

            saves = [(FB_BASE, FB_STRIDE * FB_H, buf)]
            # The kernel log ring rides in the same stop, so a run that is
            # killed still leaves a readable boot log at each snapshot.
            saves += [(va + phys_base - virt_base, size,
                       f'{out}/{name}{ring_tag}.bin')
                      for name, va, size in dumps]
            try:
                qmp(mon, 'stop', pmemsaves=saves)
                qmp(mon, 'cont')
                stride = fb_stride(out, ring_tag)
                write_png(f'{out}/fb-{int(next_snap):03d}s.png',
                          open(buf, 'rb').read(), stride)
                print(f'snapshot fb-{int(next_snap):03d}s.png '
                      f'(stride {stride})', file=sys.stderr)
                os.unlink(buf)
            except OSError as e:
                print(f'snapshot failed: {e}', file=sys.stderr)
            next_snap += a.snap_every
    if p.poll() is None:
        # The final stop/dump is the only source of fb.png, regs.txt and
        # the kernel ring. It must never decide whether QEMU gets reaped:
        # a monitor that stops answering (a metrics client still holding
        # the single-client endpoint, issue #144) used to raise here and
        # skip both p.kill() and result.json, leaving a locked overlay
        # for the next job (#141).
        framebuffer = f'{out}/fb.raw'
        try:
            try:
                sock, call = qmp_session(mon)
                with closing(sock):
                    pause_for_final_capture(call)
                    regs, = qmp_commands(call, ('info registers',), ())
                    symbol_error = None
                    if dumps:
                        try:
                            capture_final_symbols(call, out, dumps, phys_base - virt_base)
                        except OSError as e:
                            # The stopped guest can still supply independent frame evidence.
                            symbol_error = e
                    qmp_commands(call, (), [(FB_BASE, FB_STRIDE * FB_H, framebuffer)], required=True)
                    # User-supplied HMP commands can resume the guest.
                    extra = qmp_commands(call, a.hmp, ())
            finally:
                # Release the overlay before reading or rendering the saved frame.
                if p.poll() is None:
                    p.kill()
                p.wait()
            open(f'{out}/regs.txt', 'w').write(regs + ''.join(f'\n(qemu) {c}\n{r}' for c, r in zip(a.hmp, extra)))
            raw = Path(framebuffer).read_bytes()
            stride = fb_stride(out)
            write_png(f'{out}/fb.png', raw, stride)
            result = {'status': 'not_decoded', 'fb_stride': stride}
            if font is not None:
                screen, unknown = decode_screen(raw, font, stride)
                open(f'{out}/fb.txt', 'w').write(screen)
                result = screen_result(screen, unknown)
            if symbol_error is not None:
                raise symbol_error
        except Exception as e:
            print(f'final capture failed: {e}', file=sys.stderr)
            result = {'status': 'capture_failed', 'error': str(e)}
        finally:
            try:
                os.unlink(framebuffer)
            except OSError:
                pass
    else:
        result = {'status': 'qemu_exited', 'qemu_returncode': p.returncode}
        print(f'qemu exited early: {p.returncode}', file=sys.stderr)
    for f in ('ram.bin',):
        os.unlink(f'{out}/{f}')
    if hung:
        if result['status'] != 'capture_failed':
            result['status'] = 'watchdog_hung'
        result['watchdog_idle_s'] = round(idle_s, 1)
    if settings is not None:
        result['settings'] = {'file': a.settings, 'smp': a.smp,
                              'panel': a.panel, 'tb_size': a.tb_size,
                              'input': a.input, 'display': a.display,
                              'cpu': a.cpu, 'gpu': a.gpu,
                              'ram_gib': ram_gib}
    # Issue #5: the run record says whether the guest had a NIC, so a
    # blank Safari page in the log is traceable to the launch, not the app.
    result['network'] = ('virtio-net' if a.net_virtio else
                         ('usb-net' if has_net else 'none'))
    # Issue #7: the run record says what the log cap was and whether it
    # fired, so a small qemu.log.1 in the artifact is explained.
    result['log_max_mb'] = a.max_log
    result['log_rotations'] = log_rotations
    open(f'{out}/result.json', 'w').write(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result), file=sys.stderr)
    if 'error' not in result and 'qemu_returncode' not in result:
        print(f'{out}/fb.png  {out}/regs.txt  {out}/qemu.log', file=sys.stderr)
    if hung:
        return 4
    if a.fail_on_panic and result['status'] == 'panic':
        return 2
    if result['status'] in ('qemu_exited', 'capture_failed'):
        return 1


if __name__ == '__main__':
    sys.exit(main())
