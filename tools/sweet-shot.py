#!/usr/bin/env python3
"""Take a one-shot screenshot of a running SWEET guest over QMP.

  sweet-shot.py [--mon tcp:127.0.0.1:PORT] [--out shot.png] [--panel WxH]
                [--fail-on-blank] [--min-lit PCT] [--keep-raw]

Same framebuffer read as sweet-view.py (stop, pmemsave, cont), but a
single frame to a file instead of a live window — for CI gates, the
metric gate, and progress screenshots. The raw BGRA frame is written
next to the PNG and deleted unless --keep-raw; the PNG itself is
written by qemu-sweet.write_png, so it matches the viewer exactly.

Without --mon the endpoint is read from OUTDIR/mon.txt (default
D:\\ios\\run\\out). --panel overrides the framebuffer size and must
match the guest's sweetpanel=WxH; default 1125x2436.

Exit codes: 0 shot saved; 1 QMP/usage error; 3 blank frame with
--fail-on-blank (lit fraction below --min-lit, default 1%).
"""
import argparse, datetime, importlib.util, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))

# The Windows embeddable Python runtime can omit the script directory
# from sys.path. Load the installed sibling just as we load qemu-sweet.py.
_brightness_spec = importlib.util.spec_from_file_location(
    'sweet_brightness', os.path.join(HERE, 'sweet_brightness.py'))
_brightness = importlib.util.module_from_spec(_brightness_spec)
_brightness_spec.loader.exec_module(_brightness)


def load_qemu_sweet():
    spec = importlib.util.spec_from_file_location('qemu_sweet', os.path.join(HERE, 'qemu-sweet.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_endpoint(text):
    """Accept 'tcp:127.0.0.1:PORT[,server,nowait]' or a unix socket path."""
    text = text.strip()
    m = re.match(r'tcp:([^:,]+):(\d+)', text)
    if m:
        return f'{m.group(1)};{m.group(2)}'  # qemu-sweet's Windows convention
    # mon.txt used to hold QEMU's chardev argument
    # ('unix:/path/mon.sock,server,nowait'): drop the option list.
    if text.startswith('unix:'):
        return text[5:].split(',')[0]
    return text.split(',')[0]


def read_endpoint(args):
    if args.mon:
        return parse_endpoint(args.mon)
    path = os.path.join(args.outdir, 'mon.txt')
    if not os.path.exists(path):
        sys.exit(f'no monitor endpoint: {path} missing (pass --mon tcp:127.0.0.1:PORT)')
    return parse_endpoint(open(path).read())


def lit_fraction(raw):
    """Fraction of sampled pixels that are visibly bright.

    A pixel counts only when its channels sum to at least 24 (mean >= 8):
    a dark iOS wallpaper still sets every byte to a small nonzero value,
    so the old "any channel set" test called a nearly-black lock screen
    100 % lit (run 47621812614) and made the 20-45 % home band
    meaningless. The threshold separates that frame (~75 %) from the
    home screen's icons/dock (~28 %).

    Samples every 16th pixel: enough to tell a live SpringBoard screen
    (tens of percent lit) from a black frame, without scanning 2.7 M
    pixels in Python.
    """
    lit = total = 0
    for i in range(0, len(raw) - 2, 64):
        total += 1
        if _brightness.is_lit(raw[i + 2], raw[i + 1], raw[i]):
            lit += 1
    return lit / total if total else 0.0


def grab(qs, ep, raw_path):
    """One consistent frame: stop, pmemsave, cont - short-lived session.

    The guest is resumed even if pmemsave fails: a failed screenshot
    must never leave the VM stopped.
    """
    s, call = qs.qmp_session(ep)
    try:
        r = call('stop')
        if isinstance(r, dict) and 'error' in r:
            raise RuntimeError(f"stop failed: {r['error']}")
        try:
            r = call('pmemsave', val=qs.FB_BASE, size=qs.FB_STRIDE * qs.FB_H,
                     filename=raw_path)
            if isinstance(r, dict) and 'error' in r:
                raise RuntimeError(f"pmemsave failed: {r['error']}")
        finally:
            try:
                call('cont')
            except Exception:
                pass  # resume is best-effort; the original error matters
    finally:
        try:
            s.close()
        except OSError:
            pass
    raw = open(raw_path, 'rb').read()
    want = qs.FB_STRIDE * qs.FB_H
    if len(raw) != want:
        raise RuntimeError(f'truncated frame: got {len(raw)} bytes, want {want}')
    return raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--outdir', default=r'D:\ios\run\out',
                    help='where mon.txt lives and shots go by default')
    ap.add_argument('--out', help='PNG path (default: OUTDIR/fb-YYYYMMDD-HHMMSS.png)')
    ap.add_argument('--panel', help='framebuffer size WxH (default 1125x2436)')
    ap.add_argument('--fail-on-blank', action='store_true',
                    help='exit 3 when the lit fraction is below --min-lit')
    ap.add_argument('--min-lit', type=float, default=1.0,
                    help='lit percent below which the frame counts as blank (default 1.0)')
    ap.add_argument('--keep-raw', action='store_true',
                    help='keep the raw BGRA frame next to the PNG')
    a = ap.parse_args()

    qs = load_qemu_sweet()
    if a.panel:
        m = re.fullmatch(r'(\d+)x(\d+)', a.panel)
        if not m:
            sys.exit(f'bad --panel {a.panel!r}: want WxH like 750x1334')
        qs.FB_W, qs.FB_H = int(m.group(1)), int(m.group(2))
        qs.FB_STRIDE = qs.FB_W * 4
    ep = read_endpoint(a)
    os.makedirs(a.outdir, exist_ok=True)
    out = a.out or os.path.join(
        a.outdir, 'fb-' + datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S') + '.png')
    raw_path = os.path.splitext(out)[0] + '.raw'

    try:
        raw = grab(qs, ep, raw_path)
    except (OSError, RuntimeError, TimeoutError) as e:
        print(f'shot failed: {type(e).__name__}: {e}', file=sys.stderr)
        return 1
    lit = lit_fraction(raw) * 100
    qs.write_png(out, raw)
    if not a.keep_raw:
        try:
            os.unlink(raw_path)
        except OSError:
            pass
    print(f'shot {out} {qs.FB_W}x{qs.FB_H} lit={lit:.1f}%', flush=True)
    if lit < a.min_lit:
        print(f'warning: frame is blank (lit {lit:.1f}% < {a.min_lit}%)', file=sys.stderr)
        if a.fail_on_blank:
            return 3
    return 0


if __name__ == '__main__':
    sys.exit(main())
