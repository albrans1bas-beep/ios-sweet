import os, socket, json, sys, re, datetime
if len(sys.argv) != 3:
    print("usage: _ringprobe.py HOST:PORT OUTDIR", file=sys.stderr)
    sys.exit(2)
ep, out = sys.argv[1], sys.argv[2]
host, port = ep.rsplit(':', 1)
try:
    s = socket.create_connection((host, int(port)), timeout=15)
    f = s.makefile('rw'); json.loads(f.readline())
    def cmd(c):
        f.write(json.dumps(c) + '\n'); f.flush()
        while True:
            r = json.loads(f.readline())
            if 'return' in r or 'error' in r: return r
    cmd({'execute': 'qmp_capabilities'})
    r = cmd({'execute': 'pmemsave', 'arguments': {'val': 0xb1c525f8, 'size': 0x200000,
        'filename': os.path.join(out, 'ring-mon.bin')}})
    if 'error' in r:
        raise RuntimeError('pmemsave failed: %s' % (r['error'],))
    s.close()
    d = open(os.path.join(out, 'ring-mon.bin'), 'rb').read().rstrip(b'\0').decode('utf-8', 'replace')
    now = datetime.datetime.now().strftime('%H:%M:%S')
    print(f'{now} execSB={d.count(chr(10)+"exec SpringBoard")} '
          f'crashSB={d.count("CRASH SpringBoard")} displayOn={d.count("display on")} '
          f'hid={d.count("SWEET HID: touch")}')
except Exception as e:
    print(f"{datetime.datetime.now().strftime('%H:%M:%S')} PROBE-FAIL {type(e).__name__}: {e}")
    sys.exit(1)
