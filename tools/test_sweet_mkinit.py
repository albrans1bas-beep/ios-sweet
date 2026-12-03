#!/usr/bin/env python3
"""Tests for tools/mkinit.py (wrap sweet-init.S into a signed arm64 Mach-O).

The tool is the step that turns the assembled init object into the static
executable the kernel boots as PID 1: it pulls __text out of the object,
lays out __PAGEZERO/__TEXT/__LINKEDIT with an LC_UNIXTHREAD entry point,
and signs __TEXT with an ad-hoc SHA-256 CodeDirectory. Until now it had
no suite at all: it only ever ran on the author's host against the real
clang-built object. These checks pin the behaviour with fake Mach-O
objects built in the test, so no compiler, no IPSW and no guest is
needed, and they run on Windows too.

Checks:
  1.     text_of returns the __text bytes and a _start at offset 0;
  2.     text_of honours a _start at a nonzero offset;
  3-5.   text_of refuses a bad magic, a non-arm64 cpu and a non-object
         filetype;
  6.     text_of refuses a __text section with relocations;
  7.     text_of refuses a non-empty section other than __text;
  8.     an empty extra section is allowed;
  9.     text_of refuses an object with no __text at all;
  10.    text_of refuses an object with no symbol table;
  11.    text_of refuses an object with no _start symbol;
  12.    text_of refuses a _start that is not an external symbol;
  13.    segment packs the command, size, name and address fields;
  14.    segment appends a section after the 72-byte command;
  15.    code_signature is a one-entry SuperBlob with an ad-hoc
         CodeDirectory version 0x20400;
  16.    the CodeDirectory page hashes are the SHA-256 of each 4K page;
  17.    the ident, code limit, slot count and hash/ident offsets are exact;
  18.    with entitlements the SuperBlob has two entries, slot -5 holds
         the entitlements hash and the blob follows the directory;
  19.    code_signature is deterministic;
  20.    a smaller code limit gives fewer slots and a shorter directory;
  21.    build writes an MH_EXECUTE header with five load commands;
  22.    the segment table is PAGEZERO / TEXT / LINKEDIT at the right
         addresses;
  23.    the code lands at 0x400 byte-identical and the rest of the page
         is zero;
  24.    the LC_UNIXTHREAD pc is BASE + 0x400 + _start;
  25.    the LC_CODE_SIGNATURE offset is 0x4000 and the total size is
         0x4000 + signature;
  26.    the signature in a built image verifies against the image pages;
  27.    build with entitlements carries the entitlements bytes and a
         two-entry SuperBlob;
  28.    build is deterministic;
  29.    build refuses code that does not fit in one __TEXT page;
  30.    the CLI writes the built executable and reports its size;
  31.    the CLI with an entitlements plist carries the entitlements;
  32.    no arguments prints usage and exits 2 with no traceback;
  33.    a missing input file exits 2 with one line and no traceback;
  34.    a bad object exits 2 with one line and no traceback.

Run: python tools/test_sweet_mkinit.py
"""
import hashlib
import importlib.util
import os
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'mkinit.py')

spec = importlib.util.spec_from_file_location('mkinit', TOOL)
mkinit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mkinit)

MH_MAGIC_64, CPU_TYPE_ARM64 = 0xfeedfacf, 0x0100000c
LC_SEGMENT_64, LC_SYMTAB, LC_UNIXTHREAD, LC_CODE_SIGNATURE = 0x19, 0x2, 0x5, 0x1d
BASE, SEG, CODE_OFF = 0x100000000, 0x4000, 0x400
CODE = bytes(range(256)) * 2  # 512 bytes of __text
IDENT = b'org.sweet.init\0'

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def run_cli(args):
    return subprocess.run([sys.executable, TOOL] + args,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)


def fake_object(code=CODE, start=0, extra=(), with_text=True, with_symtab=True,
                start_external=True, start_present=True,
                magic=MH_MAGIC_64, cpu=CPU_TYPE_ARM64, ftype=1, relocs=0):
    """A minimal arm64 MH_OBJECT with one __text section and a _start symbol."""
    sections = []
    if with_text:
        sections.append(('__text', '__TEXT', code, relocs))
    sections += list(extra)
    nsects = len(sections)
    seg_size = 72 + 80 * nsects
    sym_size = 24 if with_symtab else 0
    ncmds = 1 + (1 if with_symtab else 0)
    sizeofcmds = seg_size + sym_size
    off = 32 + sizeofcmds
    sects, blobs = [], []
    for name, segname, data, nr in sections:
        sects.append((name, segname, data, off, nr))
        blobs.append(data)
        off += len(data)
    symoff = off
    strtab = b'\x00_start\x00'
    stroff = symoff + (16 if start_present else 0)
    out = struct.pack('<8I', magic, cpu, 0, ftype, ncmds, sizeofcmds, 0, 0)
    total = off - (32 + sizeofcmds)
    out += struct.pack('<II16sQQQQIIII', LC_SEGMENT_64, seg_size, b'__TEXT',
                       0, total, 0, total, 7, 7, nsects, 0)
    for name, segname, data, soff, nr in sects:
        flags = mkinit.S_ATTR_CODE if (segname, name) == ('__TEXT', '__text') else 0
        out += struct.pack('<16s16sQQIIIIIIII', name.encode(), segname.encode(),
                           0, len(data), soff, 2, 0, nr, flags, 0, 0, 0)
    if with_symtab:
        out += struct.pack('<6I', LC_SYMTAB, 24, symoff,
                           1 if start_present else 0, stroff, len(strtab))
    for data in blobs:
        out += data
    if start_present:
        out += struct.pack('<IBBHQ', 1, 0x0f if start_external else 0x0e, 1, 0, start)
        out += strtab
    return out


def expect_raises(fn, kinds):
    try:
        fn()
    except kinds as e:
        return e
    except Exception as e:  # noqa: BLE001 - a different failure is a fail, not a pass
        return None
    return None


# --- text_of ---------------------------------------------------------------

code, start = mkinit.text_of(fake_object())
check('text_of returns the __text bytes and start 0',
      code == CODE and start == 0)

code, start = mkinit.text_of(fake_object(start=8))
check('text_of honours a nonzero _start offset', code == CODE and start == 8)

for label, kw in (('bad magic', dict(magic=0xfeedface)),
                  ('non-arm64 cpu', dict(cpu=0x01000007)),
                  ('non-object filetype', dict(ftype=2))):
    check(f'text_of refuses {label}',
          expect_raises(lambda kw=kw: mkinit.text_of(fake_object(**kw)),
                        AssertionError) is not None)

check('text_of refuses a __text section with relocations',
      expect_raises(lambda: mkinit.text_of(fake_object(relocs=2)),
                    AssertionError) is not None)

check('text_of refuses a non-empty section other than __text',
      expect_raises(lambda: mkinit.text_of(
          fake_object(extra=[('__data', '__DATA', b'ABCD', 0)])),
          AssertionError) is not None)

try:
    code, _ = mkinit.text_of(fake_object(extra=[('__data', '__DATA', b'', 0)]))
    ok = code == CODE
except Exception:  # noqa: BLE001
    ok = False
check('an empty extra section is allowed', ok)

check('text_of refuses an object with no __text at all',
      expect_raises(lambda: mkinit.text_of(fake_object(with_text=False)),
                    AssertionError) is not None)

check('text_of refuses an object with no symbol table',
      expect_raises(lambda: mkinit.text_of(fake_object(with_symtab=False)),
                    AssertionError) is not None)

check('text_of refuses an object with no _start symbol',
      expect_raises(lambda: mkinit.text_of(fake_object(start_present=False)),
                    SystemExit) is not None)

check('text_of refuses a _start that is not an external symbol',
      expect_raises(lambda: mkinit.text_of(fake_object(start_external=False)),
                    SystemExit) is not None)


# --- segment ---------------------------------------------------------------

sect = struct.pack('<16s16sQQIIIIIIII', b'__text', b'__TEXT', BASE, 4, 0, 2, 0, 0, 0, 0, 0, 0)
cmd = mkinit.segment('__TEXT', BASE, SEG, 0, SEG, 5, [sect])
cmd_no, size, name, vmaddr, vmsize, fileoff, filesize, maxprot, initprot, nsects, _fl = \
    struct.unpack_from('<II16sQQQQIIII', cmd, 0)
check('segment packs command, size, name and address fields',
      cmd_no == LC_SEGMENT_64 and size == 72 + 80 and
      name.rstrip(b'\0') == b'__TEXT' and vmaddr == BASE and vmsize == SEG and
      fileoff == 0 and filesize == SEG and maxprot == 5 and initprot == 5 and
      nsects == 1)
check('segment appends a section after the 72-byte command',
      cmd[72:] == sect and len(cmd) == 72 + 80)


# --- code_signature ---------------------------------------------------------

def parse_cd(cd):
    magic, length, version, flags, hash_off, ident_off, nspecial, nslots, code_limit = \
        struct.unpack_from('>9I', cd, 0)
    hash_size, hash_type, _plat, page_size = struct.unpack_from('>4B', cd, 36)
    _spare2, = struct.unpack_from('>I', cd, 40)
    _sc, _tm, _sp3 = struct.unpack_from('>3I', cd, 44)
    _cl64, _base, exec_limit, cd_flags = struct.unpack_from('>4Q', cd, 56)
    return dict(magic=magic, length=length, version=version, flags=flags,
                hash_off=hash_off, ident_off=ident_off, nspecial=nspecial,
                nslots=nslots, code_limit=code_limit, hash_size=hash_size,
                hash_type=hash_type, page_size=page_size,
                exec_limit=exec_limit, cd_flags=cd_flags,
                ident=cd[ident_off:ident_off + len(IDENT)],
                # Code-slot hashes start at hashOffset; the special slots
                # (slot -k) live before it, at hashOffset - k * hashSize.
                hashes=cd[hash_off:hash_off + 32 * nslots],
                specials=cd[ident_off + len(IDENT):hash_off])


def parse_superblob(blob):
    magic, length, count = struct.unpack_from('>3I', blob, 0)
    index = [struct.unpack_from('>II', blob, 12 + 8 * i) for i in range(count)]
    return magic, length, count, index


image = bytearray(SEG)
for i in range(SEG):
    image[i] = (i * 7) & 0xff
sig = mkinit.code_signature(bytes(image), SEG, SEG)
magic, length, count, index = parse_superblob(sig)
check('code_signature is a one-entry SuperBlob with an ad-hoc CD 0x20400',
      magic == 0xfade0cc0 and count == 1 and index[0][0] == 0 and
      length == len(sig) and
      parse_cd(sig[index[0][1]:]).get('version') == 0x20400 and
      parse_cd(sig[index[0][1]:]).get('flags') == 0x2)

cd = parse_cd(sig[index[0][1]:])
expected = b''.join(hashlib.sha256(bytes(image[o:o + 4096])).digest()
                    for o in range(0, SEG, 4096))
check('the CodeDirectory page hashes are the SHA-256 of each 4K page',
      cd['hashes'] == expected and cd['nslots'] == 4)
check('the ident, code limit, slot count and offsets are exact',
      cd['ident'] == IDENT and cd['code_limit'] == SEG and
      cd['hash_size'] == 32 and cd['hash_type'] == 2 and cd['page_size'] == 12 and
      cd['hash_off'] == cd['ident_off'] + len(IDENT) + 32 * cd['nspecial'] and
      cd['length'] == cd['ident_off'] + len(IDENT) + len(cd['specials']) + len(cd['hashes']) and
      cd['exec_limit'] == SEG and cd['cd_flags'] == 1)

ents = b'<?xml version="1.0"?><plist><dict/></plist>'
sig_e = mkinit.code_signature(bytes(image), SEG, SEG, ents)
magic, length, count, index = parse_superblob(sig_e)
cd_e = parse_cd(sig_e[index[0][1]:])
ent_blob = sig_e[index[1][1]:] if count == 2 and index[1][0] == 5 else b''
check('with entitlements the SuperBlob has two entries and slot -5 holds the entitlements hash',
      magic == 0xfade0cc0 and count == 2 and index[1][0] == 5 and
      ent_blob[:8] == struct.pack('>II', 0xfade7171, 8 + len(ents)) and
      ent_blob[8:] == ents and
      cd_e['nspecial'] == 5 and
      cd_e['specials'][:32] == hashlib.sha256(ent_blob).digest() and
      cd_e['specials'][32:] == bytes(128) and
      cd_e['hashes'] == expected)

check('code_signature is deterministic',
      mkinit.code_signature(bytes(image), SEG, SEG) ==
      mkinit.code_signature(bytes(image), SEG, SEG))

sig_small = mkinit.code_signature(bytes(image), 0x2000, 0x2000)
cd_small = parse_cd(sig_small[parse_superblob(sig_small)[3][0][1]:])
check('a smaller code limit gives fewer slots and a shorter directory',
      cd_small['nslots'] == 2 and cd_small['length'] == 88 + len(IDENT) + 64)


# --- build ------------------------------------------------------------------

def parse_exec(image):
    magic, cpu, _sub, ftype, ncmds, sizeofcmds, _fl, _res = \
        struct.unpack_from('<8I', image, 0)
    cmds, off = [], 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<II', image, off)
        cmds.append((cmd, size, image[off:off + size]))
        off += size
    return dict(magic=magic, cpu=cpu, ftype=ftype, ncmds=ncmds), cmds


built = mkinit.build(fake_object(start=8))
hdr, cmds = parse_exec(built)
check('build writes an MH_EXECUTE header with five load commands',
      hdr['magic'] == MH_MAGIC_64 and hdr['cpu'] == CPU_TYPE_ARM64 and
      hdr['ftype'] == 2 and hdr['ncmds'] == 5)

segs = {}
for cmd, _size, raw in cmds:
    if cmd == LC_SEGMENT_64:
        _c, _s, name, vmaddr, vmsize, fileoff, filesize, _mp, _ip, _ns, _f = \
            struct.unpack_from('<II16sQQQQIIII', raw, 0)
        segs[name.rstrip(b'\0')] = (vmaddr, vmsize, fileoff, filesize)
check('the segment table is PAGEZERO / TEXT / LINKEDIT at the right addresses',
      segs.get(b'__PAGEZERO') == (0, BASE, 0, 0) and
      segs.get(b'__TEXT') == (BASE, SEG, 0, SEG) and
      segs.get(b'__LINKEDIT') == (BASE + SEG, SEG, SEG, len(built) - SEG))

check('the code lands at 0x400 byte-identical and the rest of the page is zero',
      built[CODE_OFF:CODE_OFF + len(CODE)] == CODE and
      built[CODE_OFF + len(CODE):SEG] == bytes(SEG - CODE_OFF - len(CODE)))

thread = next(raw for cmd, _s, raw in cmds if cmd == LC_UNIXTHREAD)
flavor, count = struct.unpack_from('<II', thread, 8)
pc, = struct.unpack_from('<Q', thread, 16 + 32 * 8)
check('the LC_UNIXTHREAD pc is BASE + 0x400 + _start',
      flavor == 6 and count == 68 and pc == BASE + CODE_OFF + 8)

sig_cmd = next(raw for cmd, _s, raw in cmds if cmd == LC_CODE_SIGNATURE)
_c, _s, dataoff, datasize = struct.unpack_from('<4I', sig_cmd, 0)
check('the LC_CODE_SIGNATURE offset is 0x4000 and the total size is 0x4000 + signature',
      dataoff == SEG and datasize == len(built) - SEG and
      datasize == len(mkinit.code_signature(bytes(SEG), SEG, SEG)))

sig_blob = built[dataoff:dataoff + datasize]
_magic, _len, _count, index = parse_superblob(sig_blob)
cd_b = parse_cd(sig_blob[index[0][1]:])
expected_b = b''.join(hashlib.sha256(built[o:o + 4096]).digest()
                      for o in range(0, SEG, 4096))
check('the signature in a built image verifies against the image pages',
      cd_b['hashes'] == expected_b and cd_b['code_limit'] == SEG)

built_e = mkinit.build(fake_object(), ents)
check('build with entitlements carries the entitlements bytes and a two-entry SuperBlob',
      ents in built_e and
      parse_superblob(built_e[SEG:])[2] == 2)

check('build is deterministic',
      mkinit.build(fake_object()) == mkinit.build(fake_object()))

check('build refuses code that does not fit in one __TEXT page',
      expect_raises(lambda: mkinit.build(fake_object(code=b'\0' * (SEG - CODE_OFF + 1))),
                    AssertionError) is not None)


# --- CLI ---------------------------------------------------------------------

with tempfile.TemporaryDirectory() as d:
    obj_path = os.path.join(d, 'init.o')
    out_path = os.path.join(d, 'init')
    with open(obj_path, 'wb') as f:
        f.write(fake_object())
    r = run_cli([obj_path, out_path])
    ok = r.returncode == 0 and os.path.exists(out_path)
    if ok:
        with open(out_path, 'rb') as f:
            ok = f.read() == mkinit.build(fake_object())
    check('the CLI writes the built executable and reports its size',
          ok and r.stdout.strip() == f'{out_path}: {len(mkinit.build(fake_object()))} bytes')

    ent_path = os.path.join(d, 'ents.plist')
    with open(ent_path, 'wb') as f:
        f.write(ents)
    r = run_cli([obj_path, out_path, ent_path])
    ok = r.returncode == 0
    if ok:
        with open(out_path, 'rb') as f:
            ok = ents in f.read()
    check('the CLI with an entitlements plist carries the entitlements', ok)

    r = run_cli([])
    check('no arguments prints usage and exits 2 with no traceback',
          r.returncode == 2 and 'usage' in r.stderr and 'Traceback' not in r.stderr)

    r = run_cli([os.path.join(d, 'missing.o'), out_path])
    check('a missing input file exits 2 with one line and no traceback',
          r.returncode == 2 and r.stderr.count('\n') == 1 and
          'Traceback' not in r.stderr)

    bad_path = os.path.join(d, 'bad.o')
    with open(bad_path, 'wb') as f:
        f.write(fake_object(magic=0xfeedface))
    r = run_cli([bad_path, out_path])
    check('a bad object exits 2 with one line and no traceback',
          r.returncode == 2 and r.stderr.count('\n') == 1 and
          'Traceback' not in r.stderr)


n = len(results)
passed = sum(1 for _, ok in results if ok)
print(f'{passed}/{n} checks passed')
sys.exit(0 if passed == n else 1)
