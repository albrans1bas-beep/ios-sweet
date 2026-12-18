#!/usr/bin/env python3
"""Send a touch or a key to a running SWEET guest over QMP.

  sweet-input.py [--mon tcp:127.0.0.1:PORT] tap X Y
  sweet-input.py [--mon ...] swipe X1 Y1 X2 Y2 [--steps N] [--ms M]
  sweet-input.py [--mon ...] long-press X Y [--hold SECS]
  sweet-input.py [--mon ...] back
  sweet-input.py [--mon ...] home
  sweet-input.py [--mon ...] key home|power|volumeup|volumedown

Pinch is NOT here on purpose: the virtio-tablet path carries one pointer,
so a two-finger pinch cannot be expressed through input-send-event.
It needs multi-touch support in the guest input driver first (W5 open
question), not a second sequential swipe pretending to be a pinch.

Measured on live7 (kernel p0097b, 1125x2436 panel) — a fast short swipe
is silently ignored by SpringBoard:

  gesture | sent as                              | guest reaction
  tap     | down, 50 ms, up                      | works everywhere
  swipe   | 16 steps x 12 ms                     | ignored
  swipe   | 30 steps x 30 ms                     | ignored
  swipe   | 60 steps x 45 ms (562,2380->562,400) | Home gesture fires
  swipe   | same distance, from y=2150           | ignored: must start
          |                                      | at the very bottom edge

That is why the defaults are the slow values: --ms 45, and steps scaled
with distance. A default that silently does nothing is worse than a
slow default — the user concludes the UI is frozen (40 minutes on
live7, and a retracted NOTES.md entry). Anyone who measured something
faster can still pass --steps/--ms explicitly.

Coordinates are panel pixels (1080x2400). The guest side is patch 0082:
qemu-sweet.py attaches virtio-tablet-device/virtio-keyboard-device and the
kernel polls them, so QEMU's input layer reaches backboardd's HID services.
Without --mon the endpoint is read from OUTDIR/mon.txt (default D:\\ios\\run\\out).
"""
import argparse, importlib.util, math, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
AXIS_MAX = 0x7fff
# Only an explicit QMP rejection lets sweet-wait-guest.sh retry power early.
POWER_REJECTED = 42

# The working gesture, measured (see the table in the docstring). The
# Home gesture only fires from the very bottom edge, slow and stepped.
SWIPE_MS_DEFAULT = 45
SWIPE_STEPS_MIN = 12
SWIPE_STEPS_DIVISOR = 25
# issue #30 item 4: QEMU's usb-kbd polls at 10 ms and holds a 16-entry queue, so
# injection faster than that is dropped or coalesced - the guest sees one jump
# instead of a drag and SpringBoard rejects the gesture (#4: 16- and 30-step
# swipes were ignored, the 60-step 45 ms drag worked). A floor is a refusal, not
# a clamp: a caller asking for 5 ms wants the number they asked for, and silently
# producing 12 ms would make a fast swipe look tested when it was never run.
SWIPE_MS_MIN = 12
HOME_GESTURE = (562, 2380, 562, 400, 60, 45)


def default_steps(x1, y1, x2, y2):
    """Steps for a swipe of this distance: slow enough for SpringBoard
    to see it, scaled so short drags stay quick. The 1980 px home drag
    gets 79 steps; anything under 300 px gets the 12-step minimum."""
    dist = int(math.hypot(x2 - x1, y2 - y1))
    return max(SWIPE_STEPS_MIN, dist // SWIPE_STEPS_DIVISOR)


def resolve_swipe(steps, ms, x1, y1, x2, y2):
    """Effective (steps, ms) for a swipe: explicit flags win, otherwise
    the slow defaults. Kept as a function so the test suite can assert
    the defaults match the documented constants.

    A --ms below SWIPE_MS_MIN exits with the reason (issue #30 item 4):
    usb-kbd's 10 ms HID poll and 16-entry queue drop or coalesce faster
    injection, so the gesture is rejected and the run looks like a
    rendering bug instead of an input one.
    """
    effective_ms = ms if ms is not None else SWIPE_MS_DEFAULT
    if effective_ms < SWIPE_MS_MIN:
        sys.exit(f'sweet-input: --ms {effective_ms} is below the {SWIPE_MS_MIN} ms floor; '
                 f'usb-kbd polls at 10 ms with a 16-entry queue, so faster injection is '
                 f'dropped or coalesced and the guest sees one jump instead of a drag '
                 f'(see issue #4)')
    return (steps if steps is not None else default_steps(x1, y1, x2, y2), effective_ms)


def load_qemu_sweet():
    spec = importlib.util.spec_from_file_location('qemu_sweet', os.path.join(HERE, 'qemu-sweet.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_endpoint(text):
    text = text.strip()
    m = re.match(r'tcp:([^:,]+):(\d+)', text)
    if m:
        return f'{m.group(1)};{m.group(2)}'
    # mon.txt used to hold QEMU's chardev argument
    # ('unix:/path/mon.sock,server,nowait'): drop the option list.
    if text.startswith('unix:'):
        return text[5:].split(',')[0]
    return text.split(',')[0]


class Touch:
    def __init__(self, qs, ep, device=None, panel=(1125, 2436)):
        self.qs, self.sess = qs, qs.qmp_session(ep)
        self.panel_w, self.panel_h = panel
        self.device = device

    def abs(self, x, y):
        # x/y are panel pixels; map them onto QEMU tablet's 0..32767 range.
        # The basis must be the real panel (sweetpanel=WxH), not 1080x2400:
        # otherwise the guest receives a scaled, wrong position.
        w = max(1, self.panel_w - 1)
        h = max(1, self.panel_h - 1)
        return [
            {'type': 'abs', 'data': {'axis': 'x', 'value': int(x * AXIS_MAX / w)}},
            {'type': 'abs', 'data': {'axis': 'y', 'value': int(y * AXIS_MAX / h)}},
        ]

    def send(self, events):
        args = {'events': events}
        if self.device:
            args['device'] = self.device
        r = self.sess[1]('input-send-event', **args)
        if 'error' in r:
            sys.exit(f'input-send-event: {r["error"]}')
        return r

    def tap(self, x, y):
        self.send(self.abs(x, y) + [{'type': 'btn', 'data': {'down': True, 'button': 'left'}}])
        time.sleep(0.05)
        self.send([{'type': 'btn', 'data': {'down': False, 'button': 'left'}}])

    def swipe(self, x1, y1, x2, y2, steps, ms):
        self.send(self.abs(x1, y1) + [{'type': 'btn', 'data': {'down': True, 'button': 'left'}}])
        for i in range(1, steps + 1):
            time.sleep(ms / 1000.0)
            self.send(self.abs(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps))
        time.sleep(0.05)
        self.send([{'type': 'btn', 'data': {'down': False, 'button': 'left'}}])

    def long_press(self, x, y, hold=0.8):
        # iOS treats ~0.5 s held as a long press (context menus, icon
        # jiggle). Down, hold still, up: no movement in between.
        self.send(self.abs(x, y) + [{'type': 'btn', 'data': {'down': True, 'button': 'left'}}])
        time.sleep(hold)
        self.send([{'type': 'btn', 'data': {'down': False, 'button': 'left'}}])

    def back(self, steps=None, ms=None):
        # Edge-back: swipe in from the left edge at mid-height, the
        # gesture iOS uses to go back in navigation stacks. It used to
        # hard-code 12 steps x 16 ms — the same fast values SpringBoard
        # silently ignores — so it now takes the same slow defaults as
        # swipe (12 steps x 45 ms for its 300 px distance).
        y = self.panel_h // 2
        steps, ms = resolve_swipe(steps, ms, 0, y, 300, y)
        self.swipe(0, y, 300, y, steps, ms)

    def home(self):
        # The measured Home gesture, whole: bottom edge to mid-screen,
        # 60 steps x 45 ms. One call so the CI gate, the runner and any
        # scripted demo never re-derive it.
        self.swipe(*HOME_GESTURE)

    def key(self, qcode):
        r = self.sess[1]('send-key', keys=[{'type': 'qcode', 'data': qcode}],
                         **{'hold-time': 100})
        if 'error' in r:
            message = f'send-key {qcode}: {r["error"]}'
            if qcode == 'power':
                print(message, file=sys.stderr)
                sys.exit(POWER_REJECTED)
            sys.exit(message)


def main():
    ap = argparse.ArgumentParser(
        epilog='Measured on live7 (1125x2436): 16 steps x 12 ms ignored, '
               '30 steps x 30 ms ignored, 60 steps x 45 ms from the very '
               'bottom edge (562,2380 -> 562,400) fires the Home gesture; '
               'starting at y=2150 instead of y=2380 is ignored. A fast '
               'short swipe is silently ignored by SpringBoard, so the '
               'defaults are the slow values: --ms 45 and steps scaled '
               'with distance (max(12, distance // 25)).')
    ap.add_argument('--mon', help='QMP endpoint (default: OUTDIR/mon.txt)')
    ap.add_argument('--device', default='sweetgpu',
                    help='QMP device id to inject into: the graphics device that owns a '
                         'QemuConsole (qemu-sweet.py --gpu, default sweetgpu). Naming the '
                         'virtio-tablet fails with "not bound to a QemuConsole".')
    ap.add_argument('--outdir', default=r'D:\ios\run\out')
    ap.add_argument('--panel', metavar='WxH', default='1125x2436',
                    help='panel geometry, must match the sweetpanel boot-arg')
    ap.add_argument('--steps', type=int, default=None,
                    help='swipe steps (default: auto, scaled with distance: '
                         'max(12, distance // 25))')
    ap.add_argument('--ms', type=int, default=None,
                    help='delay between swipe points in ms (default 45)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    t = sub.add_parser('tap')
    t.add_argument('x', type=int)
    t.add_argument('y', type=int)
    s = sub.add_parser('swipe')
    for n in ('x1', 'y1', 'x2', 'y2'):
        s.add_argument(n, type=int)
    lp = sub.add_parser('long-press')
    lp.add_argument('x', type=int)
    lp.add_argument('y', type=int)
    lp.add_argument('--hold', type=float, default=0.8,
                    help='seconds held down (default 0.8; iOS needs ~0.5)')
    sub.add_parser('back')
    sub.add_parser('home', help='the measured Home gesture: 562,2380 -> 562,400, 60 steps, 45 ms')
    k = sub.add_parser('key')
    k.add_argument('qcode')
    a = ap.parse_args()

    # issue #77: validate the swipe/back interval before reading mon.txt
    # or connecting to QMP. resolve_swipe refuses a --ms below the floor,
    # and that refusal is a local argument error: it must come out as the
    # pacing diagnostic, not as a connection traceback from a monitor that
    # was never the problem. back is the same 300 px edge swipe, so it is
    # validated with the same call; its coordinates do not affect the ms
    # check. tap, long-press, home and key do not use --ms, so they skip
    # this.
    if a.cmd == 'swipe':
        steps, ms = resolve_swipe(a.steps, a.ms, a.x1, a.y1, a.x2, a.y2)
    elif a.cmd == 'back':
        steps, ms = resolve_swipe(a.steps, a.ms, 0, 0, 300, 0)
    else:
        steps = ms = None

    ep = parse_endpoint(a.mon) if a.mon else parse_endpoint(
        open(os.path.join(a.outdir, 'mon.txt')).read())
    qs = load_qemu_sweet()
    _w, _h = a.panel.lower().split('x')
    touch = Touch(qs, ep, a.device or None, (int(_w), int(_h)))
    if a.cmd == 'tap':
        print(f'tap {a.x},{a.y}')
        touch.tap(a.x, a.y)
    elif a.cmd == 'swipe':
        print(f'swipe {a.x1},{a.y1} -> {a.x2},{a.y2} in {steps} steps x {ms} ms')
        touch.swipe(a.x1, a.y1, a.x2, a.y2, steps, ms)
    elif a.cmd == 'long-press':
        print(f'long-press {a.x},{a.y} hold {a.hold}s')
        touch.long_press(a.x, a.y, a.hold)
    elif a.cmd == 'back':
        print('back (edge swipe from the left edge)')
        touch.back(a.steps, a.ms)
    elif a.cmd == 'home':
        print('home (edge swipe 562,2380 -> 562,400, 60 steps x 45 ms)')
        touch.home()
    else:
        print(f'key {a.qcode}')
        touch.key(a.qcode)


if __name__ == '__main__':
    sys.exit(main())
