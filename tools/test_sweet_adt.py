#!/usr/bin/env python3
"""Tests for tools/adt.py (Apple Device Tree dump / IM4P unwrap).

adt.py is the little tool the image builder chain leans on: it parses the
ADT mkadt.py builds, dumps one for inspection, and unwraps an IM4P-wrapped
DeviceTree out of the IPSW. The mkadt suite already exercises parse /
serialize / der / im4p incidentally through the builder; this suite pins
adt.py on its own terms — its own CLI (dump / unwrap), the DER and IM4P
corners mkadt never touches (the 0x81 long form, the KBAG encrypted flag,
the bvx2 lzfse decode), the fmt edge cases, and the clean failures — so a
regression in the dump or unwrap shows up here instead of in a failed
image build.

Checks:
  1. der parses a short-form length;
  2. der parses the 0x81 one-byte long form;
  3. der parses the 0x82 two-byte long form;
  4. der on a non-sequence first tag fails loudly (im4p_payload);
  5. im4p_payload refuses a first item that is not IM4P;
  6. im4p_payload reports encrypted when a KBAG octet string trails;
  7. im4p_payload decodes a bvx2 payload through lzfse (fake one on PATH);
  8. im4p_payload reports encrypted False with no KBAG;
  9. load refuses an encrypted IM4P;
 10. load on a missing file fails with FileNotFoundError, not a hang;
 11. parse round-trips a node with no props and no children;
 12. a zero-length prop value round-trips as zero bytes;
 13. a 3-byte prop value pads to 4 and parses back as 3 bytes;
 14. a prop name longer than 32 bytes is truncated to 32;
 15. Node.name is '?' when there is no name prop;
 16. fmt with hexall forces the angle-bracket form for a u32;
 17. fmt renders an 8-byte value as a hex int;
 18. fmt renders a 12-byte value as three hex words;
 19. fmt renders an empty value as '<>';
 20. fmt renders a >64-byte word-aligned blob as hex plus a byte count;
 21. fmt renders a non-printable value as hex, not a quoted string;
 22. dump marks a placeholder prop with '[placeholder]';
 23. dump with hexall renders a u32 in angle brackets;
 24. CLI dump prints the tree and exits 0;
 25. CLI dump --hex prints the u32 in angle brackets;
 26. CLI unwrap writes the raw IM4P payload and exits 0;
 27. CLI unwrap of a plain ADT copies the bytes through;
 28. CLI dump of a missing file exits nonzero;
 29. _windows_batch leaves a missing helper alone (the .bat routing pin).

Run: python tools/test_sweet_adt.py
Exit status is 0 when every check passes. No kernel, no guest, no
QEMU, no IPSW, so it runs on Windows too.
"""
import contextlib
import importlib.util
import io
import os
import stat
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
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


def der_elem(tag, value):
    if len(value) < 128:
        return bytes([tag, len(value)]) + value
    ln = len(value).to_bytes(2, 'big')
    return bytes([tag, 0x82]) + ln + value


def fake_im4p(payload, ptype=b'dtre', desc=b'sweet-test', extra=b''):
    body = (der_elem(0x04, b'IM4P') + der_elem(0x04, ptype)
            + der_elem(0x04, desc) + der_elem(0x04, payload) + extra)
    return der_elem(0x30, body)


def main():
    adt = load_mod(ADT, 'sweet_adt')

    # 1-3: DER lengths.
    buf = der_elem(0x04, b'ab')
    tag, s, e = adt.der(buf, 0)
    check('der parses a short-form length',
          tag == 0x04 and buf[s:e] == b'ab')
    buf81 = bytes([0x04, 0x81, 0x05]) + b'hello'
    tag, s, e = adt.der(buf81, 0)
    check('der parses the 0x81 one-byte long form',
          tag == 0x04 and buf81[s:e] == b'hello')
    buf82 = der_elem(0x04, b'c' * 200)
    tag, s, e = adt.der(buf82, 0)
    check('der parses the 0x82 two-byte long form',
          tag == 0x04 and len(buf82[s:e]) == 200)

    # 4-8: im4p_payload corners.
    try:
        adt.im4p_payload(bytes([0x31, 0x00]))
        ok4 = False
    except AssertionError as ex:
        ok4 = 'not a DER sequence' in str(ex)
    check('der on a non-sequence first tag fails loudly', ok4)
    try:
        adt.im4p_payload(fake_im4p(b'x').replace(b'IM4P', b'XXXX', 1))
        ok5 = False
    except AssertionError:
        ok5 = True
    check('im4p_payload refuses a first item that is not IM4P', ok5)
    _, info = adt.im4p_payload(fake_im4p(b'pay', extra=der_elem(0x04, b'KBAG')))
    check('im4p_payload reports encrypted when a KBAG octet string trails',
          info['encrypted'] is True)
    _, info2 = adt.im4p_payload(fake_im4p(b'pay'))
    check('im4p_payload reports encrypted False with no KBAG',
          info2['encrypted'] is False)

    with tempfile.TemporaryDirectory() as d:
        # 7: bvx2 goes through lzfse. The fake one just marks the bytes so
        # the test proves the decode step ran instead of passing the
        # compressed payload through untouched. On Windows the fake cannot
        # be a shebang script: CreateProcess finds no PATHEXT match for
        # the extensionless file (the sweep showed FileNotFoundError
        # [WinError 2]), so it is a .bat that runs the same Python payload
        # with the interpreter running this suite, and adt.py routes .bat
        # helpers through cmd /c.
        bindir = os.path.join(d, 'bin')
        os.mkdir(bindir)
        fake_src = ('import sys\n'
                    'sys.stdout.buffer.write(b"DECODED:" + sys.stdin.buffer.read())\n')
        if os.name == 'nt':
            with open(os.path.join(bindir, 'lzfse.py'), 'w') as f:
                f.write(fake_src)
            fake_lzfse = os.path.join(bindir, 'lzfse.bat')
            with open(fake_lzfse, 'w') as f:
                f.write(f'@"{sys.executable}" "%~dp0lzfse.py" %*\n')
        else:
            fake_lzfse = os.path.join(bindir, 'lzfse')
            with open(fake_lzfse, 'w') as f:
                f.write('#!/usr/bin/env python3\n' + fake_src)
            os.chmod(fake_lzfse, os.stat(fake_lzfse).st_mode | stat.S_IXUSR)
        old_path = os.environ.get('PATH', '')
        os.environ['PATH'] = bindir + os.pathsep + old_path
        try:
            raw, _ = adt.im4p_payload(fake_im4p(b'bvx2-compressed'))
        finally:
            os.environ['PATH'] = old_path
        check('im4p_payload decodes a bvx2 payload through lzfse',
              raw == b'DECODED:bvx2-compressed', f'raw={raw[:20]!r}')

        # 9-10: load failures.
        enc = os.path.join(d, 'enc.im4p')
        open(enc, 'wb').write(fake_im4p(b'pay', extra=der_elem(0x04, b'KBAG')))
        try:
            adt.load(enc)
            ok9 = False
        except AssertionError as ex:
            ok9 = 'encrypted' in str(ex)
        check('load refuses an encrypted IM4P', ok9)
        try:
            adt.load(os.path.join(d, 'nope.adt'))
            ok10 = False
        except FileNotFoundError:
            ok10 = True
        check('load on a missing file fails with FileNotFoundError', ok10)

        # 11-15: parse / serialize corners.
        empty = adt.Node()
        blob = adt.serialize(empty)
        back, end = adt.parse(blob)
        check('parse round-trips a node with no props and no children',
              end == len(blob) and back.props == [] and back.children == []
              and back.name == '?')
        root = adt.Node()
        root.props = [('name', 0, b'root\0'), ('empty', 0, b''),
                      ('three', 0, b'abc'),
                      ('a' * 40, 0, struct.pack('<I', 1))]
        blob = adt.serialize(root)
        back, end = adt.parse(blob)
        check('a zero-length prop value round-trips as zero bytes',
              back.prop('empty') == b'')
        check('a 3-byte prop value pads to 4 and parses back as 3 bytes',
              back.prop('three') == b'abc')
        check('a prop name longer than 32 bytes is truncated to 32',
              back.prop('a' * 32) == struct.pack('<I', 1)
              and back.prop('a' * 40) is None)
        check("Node.name is '?' when there is no name prop",
              adt.Node().name == '?')

        # 16-21: fmt edge cases.
        check('fmt with hexall forces the angle-bracket form for a u32',
              adt.fmt(struct.pack('<I', 0x1234), hexall=True) == '<0x1234>')
        check('fmt renders an 8-byte value as a hex int',
              adt.fmt(struct.pack('<Q', 5)) == '0x5')
        check('fmt renders a 12-byte value as three hex words',
              adt.fmt(struct.pack('<3I', 1, 2, 3)) == '<0x1 0x2 0x3>')
        check("fmt renders an empty value as '<>'", adt.fmt(b'') == '<>')
        big = bytes(range(68))
        check('fmt renders a >64-byte word-aligned blob as hex plus a byte count',
              adt.fmt(big).endswith('(68 bytes)')
              and adt.fmt(big).startswith('000102'))
        check('fmt renders a non-printable value as hex, not a quoted string',
              adt.fmt(b'\x01\x02\x03\x00').startswith('0x')
              and "'" not in adt.fmt(b'\x01\x02\x03\x00'))

        # 22-23: dump.
        node = adt.Node()
        node.props = [('name', 0, b'n\0'), ('flagged', 1, b'xx'),
                      ('n', 0, struct.pack('<I', 7))]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            adt.dump(node)
        check("dump marks a placeholder prop with '[placeholder]'",
              '[placeholder]' in out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            adt.dump(node, hexall=True)
        check('dump with hexall renders a u32 in angle brackets',
              '<0x7>' in out.getvalue())

        # 24-28: the adt.py CLI itself.
        plain = os.path.join(d, 'plain.adt')
        open(plain, 'wb').write(blob)
        r = subprocess.run([sys.executable, ADT, 'dump', plain],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        check('CLI dump prints the tree and exits 0',
              r.returncode == 0 and 'root {' in r.stdout
              and 'three' in r.stdout,
              f'rc={r.returncode}, stderr={r.stderr[:120]}')
        r = subprocess.run([sys.executable, ADT, 'dump', plain, '--hex'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        check('CLI dump --hex prints the u32 in angle brackets',
              r.returncode == 0 and '<0x1>' in r.stdout,
              f'rc={r.returncode}, stderr={r.stderr[:120]}')
        wrapped = os.path.join(d, 'wrapped.im4p')
        open(wrapped, 'wb').write(fake_im4p(b'PAYLOAD-BYTES'))
        unwrapped = os.path.join(d, 'out.adt')
        r = subprocess.run([sys.executable, ADT, 'unwrap', wrapped, unwrapped],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        check('CLI unwrap writes the raw IM4P payload and exits 0',
              r.returncode == 0 and os.path.exists(unwrapped)
              and open(unwrapped, 'rb').read() == b'PAYLOAD-BYTES',
              f'rc={r.returncode}, stderr={r.stderr[:120]}')
        copied = os.path.join(d, 'copy.adt')
        r = subprocess.run([sys.executable, ADT, 'unwrap', plain, copied],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        check('CLI unwrap of a plain ADT copies the bytes through',
              r.returncode == 0 and os.path.exists(copied)
              and open(copied, 'rb').read() == blob,
              f'rc={r.returncode}, stderr={r.stderr[:120]}')
        r = subprocess.run([sys.executable, ADT, 'dump', os.path.join(d, 'nope.adt')],
                           capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=d)
        check('CLI dump of a missing file exits nonzero',
              r.returncode != 0, f'rc={r.returncode}')

        # 29: the .bat routing pin — a helper that is not on PATH at all
        # comes back unchanged on every platform, so the check runs on
        # Windows too and fails if _windows_batch ever mangles argv.
        check('_windows_batch leaves a missing helper alone',
              adt._windows_batch(['lzfse-missing-xyz', '-decode'])
              == ['lzfse-missing-xyz', '-decode'])

    passed = sum(1 for _, ok in results if ok)
    print(f'\n{passed}/{len(results)} checks passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
