#!/usr/bin/env python3
"""Tests for tools/mkadt.py + tools/adt.py (the ADT the SWEET xnu boots on).

mkadt.py builds the minimal Apple Device Tree from constants: the /chosen
identity (dram base/size, ECID, chip-id, display scale, boot-manifest
hash), the 8-core CPU topology, the GIC, the display canvas and the
framebuffer console, plus the QEMU-virt variant (one CPU, QEMU GIC
addresses, virtio-mmio instead of UFS). Until now it had no suite at
all: it only ever ran on the author's host and in CI against the real
payload packer. These checks pin the behaviour with fake trees built in
the test, so no kernel, no IPSW and no guest is needed.

Checks:
  1. adt parse/serialize round-trips a small tree;
  2. a 5-byte prop value pads to 8 and parses back as 5 bytes;
  3. the placeholder flag (size bit 31) survives a round-trip;
  4. Node.name reads the first prop, prop() returns None when missing;
  5. fmt renders a cstr, a u32 and a u64 pair;
  6. fmt renders a long blob as hex plus a byte count;
  7. der parses a short-form and a long-form length;
  8. im4p_payload unwraps a hand-built DER IM4P;
  9. load returns raw bytes for a plain ADT file;
 10. load unwraps an IM4P file;
 11. dump prints the tree;
 12. build default root is device-tree / D22AP / iPhone10,3;
 13. build default /chosen dram-base/size are the phone bank;
 14. build default has 8 cpus, cpu0 running, the rest stopped;
 15. build default GIC reg uses the phone addresses;
 16. build default disp0 canvas and fbcon are 1125x2436;
 17. build default has the ufs node and no virtio node;
 18. build qemu has 1 cpu, QEMU GIC addresses and vtimer-intid 27;
 19. build qemu has the virtio node and no ufs node;
 20. build highmem moves dram-base/size to the upper bank;
 21. build with a fixed seed serializes byte-identical twice;
 22. serialize(parse(build())) round-trips the whole tree;
 23. build /chosen carries the manifest hash, display-scale 3, chip-id;
 24. d22ap_product returns None for a missing file;
 25. d22ap_product returns /product props minus name/phandle/placeholders;
 26. CLI writes an ADT file that parses back to device-tree;
 27. CLI --qemu writes the virtio node, no ufs node;
 28. CLI --panel=750x1334 sets the canvas and the fbcon stride;
 29. CLI --dump prints the tree;
 30. CLI with no output argument fails.

Run: python tools/test_sweet_mkadt.py
Exit status is 0 when every check passes. No kernel, no guest, no
QEMU, so it runs on Windows too.
"""
import contextlib
import importlib.util
import io
import os
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
MKADT = os.path.join(HERE, 'mkadt.py')
ADT = os.path.join(HERE, 'adt.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_mod(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def child(root, name):
    for c in root.children:
        if c.name == name:
            return c
    return None


def prop_u32(node, name):
    v = node.prop(name)
    return struct.unpack('<I', v)[0] if v is not None else None


def prop_u64(node, name):
    v = node.prop(name)
    return struct.unpack('<Q', v)[0] if v is not None else None


def der_elem(tag, value):
    if len(value) < 128:
        return bytes([tag, len(value)]) + value
    ln = len(value).to_bytes(2, 'big')
    return bytes([tag, 0x82]) + ln + value


def fake_im4p(payload, ptype=b'dtre', desc=b'sweet-test'):
    body = (der_elem(0x04, b'IM4P') + der_elem(0x04, ptype)
            + der_elem(0x04, desc) + der_elem(0x04, payload))
    return der_elem(0x30, body)


def main():
    # mkadt.py reads --panel= from sys.argv at import time; pin the argv
    # so the import sees the plain defaults.
    sys.argv = ['test_sweet_mkadt.py']
    adt = load_mod(ADT, 'sweet_adt')
    mkadt = load_mod(MKADT, 'sweet_mkadt')

    # 1-3: parse/serialize round-trip, padding, placeholder flag.
    root = adt.Node()
    root.props = [('name', 0, b'root\0'), ('five', 0, b'abcde'),
                  ('flagged', 1, b'xx')]
    kid = adt.Node()
    kid.props = [('name', 0, b'kid\0'), ('n', 0, struct.pack('<I', 7))]
    root.children = [kid]
    blob = adt.serialize(root)
    back, end = adt.parse(blob)
    check('adt parse/serialize round-trips a small tree',
          end == len(blob) and back.name == 'root'
          and back.prop('five') == b'abcde'
          and len(back.children) == 1 and back.children[0].name == 'kid'
          and back.children[0].prop('n') == struct.pack('<I', 7),
          f'end={end}, len={len(blob)}')
    check('a 5-byte prop value pads to 8 and parses back as 5 bytes',
          len(blob) > 0 and back.prop('five') == b'abcde')
    check('the placeholder flag survives a round-trip',
          [f for n, f, v in back.props if n == 'flagged'] == [1]
          and [f for n, f, v in back.props if n == 'five'] == [0])

    # 4-6: Node helpers and fmt.
    check('Node.name reads the first prop, prop() is None when missing',
          back.name == 'root' and back.prop('nope') is None)
    check('fmt renders a cstr, a u32 and a u64 pair',
          adt.fmt(b'hello\0') == "'hello'"
          and adt.fmt(struct.pack('<I', 0x1234)) == '0x1234'
          and adt.fmt(struct.pack('<2Q', 1, 2)) == '<0x1 0x2>')
    long_blob = bytes(range(70))
    check('fmt renders a long blob as hex plus a byte count',
          adt.fmt(long_blob).endswith('(70 bytes)')
          and adt.fmt(long_blob).startswith('000102'))

    # 7-8: DER + IM4P.
    buf = der_elem(0x30, der_elem(0x04, b'ab') + der_elem(0x04, b'c' * 200))
    tag, s, e = adt.der(buf, 0)
    tag2, s2, e2 = adt.der(buf, s)
    check('der parses a short-form and a long-form length',
          tag == 0x30 and e - s == len(buf) - 4
          and tag2 == 0x04 and buf[s2:e2] == b'ab')
    payload = b'FAKE-ADT-BYTES'
    raw, info = adt.im4p_payload(fake_im4p(payload))
    check('im4p_payload unwraps a hand-built DER IM4P',
          raw == payload and info['type'] == 'dtre'
          and info['desc'] == 'sweet-test' and info['encrypted'] is False,
          f"info={info}")

    with tempfile.TemporaryDirectory() as d:
        # 9-11: load / dump.
        plain = os.path.join(d, 'plain.adt')
        open(plain, 'wb').write(blob)
        check('load returns raw bytes for a plain ADT file',
              adt.load(plain) == blob)
        wrapped = os.path.join(d, 'wrapped.im4p')
        open(wrapped, 'wb').write(fake_im4p(payload))
        check('load unwraps an IM4P file', adt.load(wrapped) == payload)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            adt.dump(back)
        check('dump prints the tree',
              'root {' in out.getvalue() and 'kid {' in out.getvalue()
              and 'five' in out.getvalue())

        # Point the D22AP lookup at a guaranteed-missing file so build()
        # never depends on the Apple artifact kept out of git.
        mkadt.D22AP_ADT = os.path.join(d, 'no-d22ap.adt')
        seed = b'S' * 64

        def quiet_build(**kw):
            with contextlib.redirect_stderr(io.StringIO()):
                return mkadt.build(seed=seed, **kw)

        # 12-17: default (phone) build.
        tree = quiet_build()
        chosen = child(tree, 'chosen')
        cpus = child(tree, 'cpus')
        arm_io = child(tree, 'arm-io')
        gic = child(arm_io, 'gic')
        disp0 = child(arm_io, 'disp0')
        fbcon = child(tree, 'sweet-fbcon')
        check('build default root is device-tree / D22AP / iPhone10,3',
              tree.name == 'device-tree'
              and tree.prop('model') == b'iPhone10,3\0'
              and tree.prop('compatible').startswith(b'D22AP\0iPhone10,3\0'))
        check('build default /chosen dram-base/size are the phone bank',
              prop_u64(chosen, 'dram-base') == 0xb0000000
              and prop_u64(chosen, 'dram-size') == 0x4d000000,
              f"base={hex(prop_u64(chosen, 'dram-base') or 0)}")
        states = [c.prop('state') for c in cpus.children]
        check('build default has 8 cpus, cpu0 running, the rest stopped',
              len(cpus.children) == 8 and states[0] == b'running\0'
              and all(s == b'stopped\0' for s in states[1:]),
              f'n={len(cpus.children)}')
        gic_reg = struct.unpack('<4Q', gic.prop('reg'))
        check('build default GIC reg uses the phone addresses',
              gic_reg[0] == 0x17a00000 - 0x01000000
              and gic_reg[2] == 0x17a60000 - 0x01000000,
              f'reg={[hex(x) for x in gic_reg]}')
        check('build default disp0 canvas and fbcon are 1125x2436',
              prop_u32(disp0, 'canvas-width') == 1125
              and prop_u32(disp0, 'canvas-height') == 2436
              and prop_u32(fbcon, 'width') == 1125
              and prop_u32(fbcon, 'height') == 2436
              and prop_u32(fbcon, 'stride') == 1125 * 4)
        check('build default has the ufs node and no virtio node',
              child(tree, 'sweet-ufs') is not None
              and child(tree, 'sweet-virtio') is None)

        # 18-19: qemu build.
        qtree = quiet_build(qemu=True)
        qcpus = child(qtree, 'cpus')
        qgic = child(child(qtree, 'arm-io'), 'gic')
        qreg = struct.unpack('<4Q', qgic.prop('reg'))
        check('build qemu has 1 cpu, QEMU GIC addresses, vtimer 27',
              len(qcpus.children) == 1
              and qreg[0] == 0x08000000 - 0x01000000
              and qreg[2] == 0x080a0000 - 0x01000000
              and prop_u32(qgic, 'virtual-timer-intid') == 27,
              f'reg={[hex(x) for x in qreg]}')
        check('build qemu has the virtio node and no ufs node',
              child(qtree, 'sweet-virtio') is not None
              and child(qtree, 'sweet-ufs') is None)

        # 20-23: highmem, determinism, whole-tree round-trip, /chosen.
        htree = quiet_build(highmem=True)
        hchosen = child(htree, 'chosen')
        check('build highmem moves dram-base/size to the upper bank',
              prop_u64(hchosen, 'dram-base') == 0x100000000
              and prop_u64(hchosen, 'dram-size') == 0xfcc00000)
        b1 = adt.serialize(quiet_build())
        b2 = adt.serialize(quiet_build())
        check('build with a fixed seed serializes byte-identical twice',
              b1 == b2, f'len={len(b1)}')
        parsed, pend = adt.parse(b1)
        check('serialize(parse(build())) round-trips the whole tree',
              pend == len(b1)
              and adt.serialize(parsed) == b1
              and parsed.name == 'device-tree')
        check('build /chosen carries manifest hash, scale 3, chip-id',
              chosen.prop('boot-manifest-hash') == mkadt.BOOT_MANIFEST_HASH
              and len(chosen.prop('boot-manifest-hash')) == 48
              and prop_u32(chosen, 'display-scale') == 3
              and prop_u32(chosen, 'chip-id') == 0x8015
              and prop_u64(chosen, 'unique-chip-id') == mkadt.SWEET_ECID)

        # 24-25: d22ap_product.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            missing = mkadt.d22ap_product(os.path.join(d, 'nope.adt'))
        check('d22ap_product returns None for a missing file',
              missing is None and 'missing' in err.getvalue())
        prod = adt.Node()
        prod.props = [('name', 0, b'product\0'),
                      ('model-number', 0, b'MQA62\0'),
                      ('AAPL,phandle', 0, struct.pack('<I', 9)),
                      ('hidden', 1, b'zz')]
        proot = adt.Node()
        proot.props = [('name', 0, b'device-tree\0')]
        proot.children = [prod]
        fake_d22 = os.path.join(d, 'd22ap.adt')
        open(fake_d22, 'wb').write(adt.serialize(proot))
        got = mkadt.d22ap_product(fake_d22)
        check('d22ap_product returns /product props minus name/phandle/placeholders',
              got == [('model-number', b'MQA62\0')], f'got={got}')

        # 26-30: CLI end to end.
        out1 = os.path.join(d, 'out.adt')
        r = subprocess.run([sys.executable, MKADT, out1],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        ok = r.returncode == 0 and os.path.exists(out1)
        if ok:
            t1, _ = adt.parse(open(out1, 'rb').read())
            ok = t1.name == 'device-tree' and t1.prop('model') == b'iPhone10,3\0'
        check('CLI writes an ADT file that parses back to device-tree',
              ok, f'rc={r.returncode}, stderr={r.stderr[:120]}')
        out2 = os.path.join(d, 'out-qemu.adt')
        r = subprocess.run([sys.executable, MKADT, out2, '--qemu'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        ok = r.returncode == 0 and os.path.exists(out2)
        if ok:
            t2, _ = adt.parse(open(out2, 'rb').read())
            ok = (child(t2, 'sweet-virtio') is not None
                  and child(t2, 'sweet-ufs') is None)
        check('CLI --qemu writes the virtio node, no ufs node',
              ok, f'rc={r.returncode}, stderr={r.stderr[:120]}')
        out3 = os.path.join(d, 'out-panel.adt')
        r = subprocess.run([sys.executable, MKADT, out3, '--panel=750x1334'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        ok = r.returncode == 0 and os.path.exists(out3)
        if ok:
            t3, _ = adt.parse(open(out3, 'rb').read())
            d3 = child(child(t3, 'arm-io'), 'disp0')
            f3 = child(t3, 'sweet-fbcon')
            ok = (prop_u32(d3, 'canvas-width') == 750
                  and prop_u32(d3, 'canvas-height') == 1334
                  and prop_u32(f3, 'stride') == 750 * 4)
        check('CLI --panel=750x1334 sets the canvas and fbcon stride',
              ok, f'rc={r.returncode}, stderr={r.stderr[:120]}')
        r = subprocess.run([sys.executable, MKADT, out1, '--dump'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        check('CLI --dump prints the tree',
              r.returncode == 0 and 'device-tree {' in r.stdout
              and 'chosen {' in r.stdout,
              f'rc={r.returncode}, stderr={r.stderr[:120]}')
        r = subprocess.run([sys.executable, MKADT],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        check('CLI with no output argument fails', r.returncode != 0)

    passed = sum(1 for _, ok in results if ok)
    print(f'\n{passed}/{len(results)} checks passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
