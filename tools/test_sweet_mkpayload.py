#!/usr/bin/env python3
"""Tests for tools/mkpayload.py (pack a kernel Mach-O + ADT into payload.bin).

The tool is the step rootfs.yml runs to pack the payload the sweet shim
boots - it walks the kernel's chained fixups and rewrites every pointer
to its unslid target, then lays out the SWEETXNU payload. Until now it
had no suite at all: it only ever ran in CI against a real kernel and
ADT. These checks pin the behaviour with a fake Mach-O and a fake ADT
built in the test, so no kernel, no IPSW and no guest is needed.

Checks:
  1. parse_macho reads two segments and the entry pc;
  2. parse_macho reads the fixups range;
  3. parse_macho returns entry None when there is no LC_UNIXTHREAD;
  4. parse_macho rejects a bad magic;
  5. decode fmt 2 (DYLD_CHAINED_PTR_64) rebuilds target + high8;
  6. decode fmt 6 adds the image base;
  7. decode fmt 8 (KERNEL_CACHE) adds the image base to the low 30 bits;
  8. decode fmt 1 (arm64e, no auth) rebuilds the 43-bit target;
  9. decode fmt 7 adds the image base with stride 4;
 10. decode fmt 9 adds the image base with stride 8;
 11. decode fmt 12 adds the image base with stride 4;
 12. decode fmt 1 with auth takes the low 32 bits + image base;
 13. decode fmt 2 with the bind bit set is refused;
 14. decode fmt 2 reports the next-pointer stride;
 15. decode rejects an unknown pointer format;
 16. apply_chained_fixups returns 0 and changes nothing without fixups;
 17. apply_chained_fixups refuses a kernel with binds (imports_count);
 18. apply_chained_fixups rewrites a two-pointer chain and counts both;
 19. apply_chained_fixups refuses DYLD_CHAINED_PTR_START_MULTI;
 20. adt_dram reads dram-base / dram-size from /chosen;
 21. adt_dram fails loudly when dram-size is missing;
 22. add_ramdisk_to_adt adds the RAMDisk prop to /chosen/memory-map;
 23. add_ramdisk_to_adt refuses an ADT that already has a RAMDisk;
 24. build writes the SWEETXNU header, entry and cmdline;
 25. build lays the segments and the ADT out per the segment table;
 26. build rewrites the chained pointers inside the packed payload;
 27. build with a ramdisk adds a third segment and the RAMDisk prop;
 28. build truncates a long cmdline at 607 bytes without touching the table;
 29. build reports the fixup count and payload size in info;
 30. the CLI packs kernel + ADT to a payload file and prints info;
 31. the CLI packs with --ramdisk and reports it;
 32. the CLI fails on a missing kernel;
 33. --help exits 0.

Run: python tools/test_sweet_mkpayload.py
Exit status is 0 when every check passes. No kernel, no guest, no
QEMU, so it runs on Windows too.
"""
import importlib.util
import os
import struct
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'mkpayload.py')

TEXT_VA = 0xfffffff007004000
DATA_VA = 0xfffffff007008000
ENTRY = 0xfffffff007004100
PHYS_BASE = 0x80000000
MEM_SIZE = 0x100000000
PAGE = 0x4000

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


def load_tool():
    spec = importlib.util.spec_from_file_location('sweet_mkpayload', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_adt():
    spec = importlib.util.spec_from_file_location('sweet_adt', os.path.join(HERE, 'adt.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def seg_cmd(name, vmaddr, vmsize, fileoff, filesize):
    out = struct.pack('<II', 0x19, 72)
    out += name.encode().ljust(16, b'\0')[:16]
    out += struct.pack('<4Q', vmaddr, vmsize, fileoff, filesize)
    out += struct.pack('<4I', 0, 0, 0, 0)
    return out


def thread_cmd(entry):
    state = [0] * 33
    state[32] = entry
    return (struct.pack('<II', 0x5, 280) + struct.pack('<II', 6, 33)
            + struct.pack('<33Q', *state))


def fake_kernel(with_fixups=False, imports_count=0, multi_start=False,
                with_thread=True):
    cmds = seg_cmd('__TEXT', TEXT_VA, PAGE, 0, PAGE)
    cmds += seg_cmd('__DATA', DATA_VA, PAGE, PAGE, PAGE)
    if with_thread:
        cmds += thread_cmd(ENTRY)
    ncmds = 3 if with_thread else 2
    if with_fixups:
        cmds += struct.pack('<II', 0x80000034, 16) + struct.pack('<II', PAGE, 64)
        ncmds += 1
    header = struct.pack('<8I', 0xfeedfacf, 0x0100000c, 0, 2, ncmds, len(cmds), 0, 0)
    data = bytearray(PAGE)  # __DATA content, at fileoff PAGE
    if with_fixups:
        struct.pack_into('<7I', data, 0, 1, 28, 0, 0, imports_count, 0, 0)
        struct.pack_into('<I', data, 28, 2)
        struct.pack_into('<2I', data, 32, 0, 12)
        start = 0x8000 if multi_start else 0x100
        struct.pack_into('<IHHQIH', data, 40, 24, PAGE, 2, 0, 0, 1)
        struct.pack_into('<H', data, 62, start)
        # Two-pointer chain: stride is 4, so nxt=2 puts the second
        # 8-byte entry 8 bytes on, with no overlap (nxt=1 would overlap
        # the entries by 4 bytes, which no real chain does).
        struct.pack_into('<Q', data, 0x100, 0x1000 | (2 << 51))
        struct.pack_into('<Q', data, 0x108, 0x2000)
    buf = bytearray(header + cmds)
    buf += b'\0' * (PAGE - len(buf))  # __TEXT content: header + cmds + pad
    buf += data
    return bytes(buf)


def fake_adt(adt, with_dram_size=True):
    root = adt.Node()
    root.props = [('name', 0, b'/\0')]
    chosen = adt.Node()
    chosen.props = [('name', 0, b'chosen\0'),
                    ('dram-base', 0, struct.pack('<Q', PHYS_BASE))]
    if with_dram_size:
        chosen.props.append(('dram-size', 0, struct.pack('<Q', MEM_SIZE)))
    mmap = adt.Node()
    mmap.props = [('name', 0, b'memory-map\0')]
    chosen.children = [mmap]
    root.children = [chosen]
    return adt.serialize(root)


def header_fields(payload):
    magic, version, nsegs = struct.unpack_from('<8sII', payload, 0)
    virt_base, entry, adt_off, adt_size, kernel_end, phys, mem = \
        struct.unpack_from('<7Q', payload, 0x10)
    return dict(magic=magic, version=version, nsegs=nsegs, virt_base=virt_base,
                entry=entry, adt_off=adt_off, adt_size=adt_size,
                kernel_end=kernel_end, phys=phys, mem=mem)


def main():
    mk = load_tool()
    adt = load_adt()
    passed = 0

    # 1-3: parse_macho.
    m = mk.parse_macho(fake_kernel())
    check('parse_macho reads segments + entry',
          [s['name'] for s in m['segs']] == ['__TEXT', '__DATA']
          and m['entry'] == ENTRY and m['fixups'] is None,
          f"segs={[s['name'] for s in m['segs']]}, entry={hex(m['entry'] or 0)}")
    m = mk.parse_macho(fake_kernel(with_fixups=True))
    check('parse_macho reads the fixups range',
          m['fixups'] == (PAGE, 64), f"fixups={m['fixups']}")
    m = mk.parse_macho(fake_kernel(with_thread=False))
    check('parse_macho returns entry None without LC_UNIXTHREAD',
          m['entry'] is None)
    try:
        mk.parse_macho(b'\x00' * 64)
        ok = False
    except AssertionError:
        ok = True
    check('parse_macho rejects a bad magic', ok)

    # 4-14: decode.
    base = TEXT_VA
    check('decode fmt 2 rebuilds target + high8',
          mk.decode(0xFF007008000, 2, base) == (0xff00000007008000, 0, 4))
    check('decode fmt 6 adds the image base',
          mk.decode(0x1000, 6, base) == (base + 0x1000, 0, 4))
    check('decode fmt 8 adds the image base to the low 30 bits',
          mk.decode(0x2000, 8, base) == (base + 0x2000, 0, 4))
    check('decode fmt 1 rebuilds the 43-bit target',
          mk.decode(0x1234 | (0xab << 43), 1, base) == (0xab00000000001234, 0, 8))
    check('decode fmt 7 adds the image base with stride 4',
          mk.decode(0x1000, 7, base) == (base + 0x1000, 0, 4))
    check('decode fmt 9 adds the image base with stride 8',
          mk.decode(0x1000, 9, base) == (base + 0x1000, 0, 8))
    check('decode fmt 12 adds the image base with stride 4',
          mk.decode(0x1000, 12, base) == (base + 0x1000, 0, 4))
    check('decode fmt 1 with auth takes low 32 bits + image base',
          mk.decode((1 << 63) | 0x1000, 1, base) == (base + 0x1000, 0, 8))
    try:
        mk.decode(1 << 63, 2, base)
        ok = False
    except AssertionError:
        ok = True
    check('decode fmt 2 with the bind bit set is refused', ok)
    check('decode fmt 2 reports the next-pointer stride',
          mk.decode(0x1000 | (3 << 51), 2, base) == (0x1000, 3, 4))
    try:
        mk.decode(0x1000, 99, base)
        ok = False
    except ValueError:
        ok = True
    check('decode rejects an unknown pointer format', ok)

    # 15-18: apply_chained_fixups.
    buf = bytearray(fake_kernel())
    m = mk.parse_macho(buf)
    check('apply_chained_fixups returns 0 without fixups',
          mk.apply_chained_fixups(buf, m) == 0
          and bytes(buf) == fake_kernel())
    buf = bytearray(fake_kernel(with_fixups=True, imports_count=1))
    m = mk.parse_macho(buf)
    try:
        mk.apply_chained_fixups(buf, m)
        ok = False
    except AssertionError:
        ok = True
    check('apply_chained_fixups refuses a kernel with binds', ok)
    buf = bytearray(fake_kernel(with_fixups=True))
    m = mk.parse_macho(buf)
    nfix = mk.apply_chained_fixups(buf, m)
    first, second = struct.unpack_from('<QQ', buf, PAGE + 0x100)
    check('apply_chained_fixups rewrites a two-pointer chain',
          nfix == 2 and first == 0x1000 and second == 0x2000,
          f'nfix={nfix}, first={hex(first)}, second={hex(second)}')
    buf = bytearray(fake_kernel(with_fixups=True, multi_start=True))
    m = mk.parse_macho(buf)
    try:
        mk.apply_chained_fixups(buf, m)
        ok = False
    except AssertionError:
        ok = True
    check('apply_chained_fixups refuses START_MULTI', ok)

    # 19-22: ADT helpers.
    blob = fake_adt(adt)
    check('adt_dram reads dram-base / dram-size from /chosen',
          mk.adt_dram(blob) == (PHYS_BASE, MEM_SIZE))
    try:
        mk.adt_dram(fake_adt(adt, with_dram_size=False))
        ok = False
    except Exception:
        ok = True
    check('adt_dram fails loudly when dram-size is missing', ok)
    out = mk.add_ramdisk_to_adt(blob, 0x80100000, 0x8000)
    root, _ = adt.parse(out)
    chosen = next(c for c in root.children if c.name == 'chosen')
    mmap = next(c for c in chosen.children if c.name == 'memory-map')
    check('add_ramdisk_to_adt adds the RAMDisk prop',
          mmap.prop('RAMDisk') == struct.pack('<2Q', 0x80100000, 0x8000))
    try:
        mk.add_ramdisk_to_adt(out, 0x80100000, 0x8000)
        ok = False
    except AssertionError:
        ok = True
    check('add_ramdisk_to_adt refuses an ADT with a RAMDisk', ok)

    # 23-28: build.
    with tempfile.TemporaryDirectory() as d:
        kpath = os.path.join(d, 'kernel')
        apath = os.path.join(d, 'adt.bin')
        open(kpath, 'wb').write(fake_kernel(with_fixups=True))
        open(apath, 'wb').write(blob)
        payload, info = mk.build(kpath, apath, 'debug=0x1 serial=3')
        h = header_fields(payload)
        virt_base = TEXT_VA & ~(0x2000000 - 1)
        check('build writes the SWEETXNU header, entry and cmdline',
              h['magic'] == b'SWEETXNU' and h['version'] == 1
              and h['nsegs'] == 2 and h['entry'] == ENTRY
              and h['virt_base'] == virt_base
              and h['virt_base'] % 0x2000000 == 0
              and h['phys'] == PHYS_BASE and h['mem'] == MEM_SIZE
              and payload[0x48:0x48 + 18] == b'debug=0x1 serial=3'
              and payload[0x48 + 18] == 0,
              f"virt_base={hex(h['virt_base'])}, entry={hex(h['entry'])}")
        table = [struct.unpack_from('<4Q', payload, 0x2a8 + 32 * i)
                 for i in range(h['nsegs'])]
        kernel = fake_kernel(with_fixups=True)
        check('build lays segments and ADT out per the segment table',
              table[0][:2] == (TEXT_VA, PAGE)
              and payload[table[0][2]:table[0][2] + table[0][3]] == kernel[:PAGE]
              and table[1][:2] == (DATA_VA, PAGE)
              and payload[h['adt_off']:h['adt_off'] + h['adt_size']] == blob
              and h['kernel_end'] == DATA_VA + PAGE,
              f"table={[(hex(t[0]), t[2]) for t in table]}")
        data_off = table[1][2]
        first, second = struct.unpack_from('<QQ', payload, data_off + 0x100)
        check('build rewrites chained pointers inside the payload',
              first == 0x1000 and second == 0x2000,
              f'first={hex(first)}, second={hex(second)}')
        # Ramdisk variant.
        rd = bytes(range(256)) * 20  # 0x1400 bytes, pads to 0x4000
        rdpath = os.path.join(d, 'ramdisk.img')
        open(rdpath, 'wb').write(rd)
        payload2, info2 = mk.build(kpath, apath, 'rd=md0', rdpath)
        h2 = header_fields(payload2)
        rd_va = DATA_VA + PAGE
        rd_size = (len(rd) + PAGE - 1) & ~(PAGE - 1)
        rd_pa = rd_va - virt_base + PHYS_BASE
        table2 = [struct.unpack_from('<4Q', payload2, 0x2a8 + 32 * i)
                  for i in range(h2['nsegs'])]
        root2, _ = adt.parse(payload2[h2['adt_off']:h2['adt_off'] + h2['adt_size']])
        chosen2 = next(c for c in root2.children if c.name == 'chosen')
        mmap2 = next(c for c in chosen2.children if c.name == 'memory-map')
        check('build with a ramdisk adds a segment and the RAMDisk prop',
              h2['nsegs'] == 3 and table2[2][:2] == (rd_va, rd_size)
              and payload2[table2[2][2]:table2[2][2] + len(rd)] == rd
              and h2['kernel_end'] == rd_va + rd_size
              and mmap2.prop('RAMDisk') == struct.pack('<2Q', rd_pa, rd_size),
              f"rd_pa={hex(rd_pa)}, kernel_end={hex(h2['kernel_end'])}")
        payload3, _ = mk.build(kpath, apath, 'x' * 700)
        check('build truncates a long cmdline at 607 bytes',
              payload3[0x48:0x48 + 607] == b'x' * 607
              and payload3[0x48 + 607] == 0
              and struct.unpack_from('<Q', payload3, 0x2a8)[0] == TEXT_VA)
        check('build reports fixups and size in info',
              info['fixups'] == 2 and info['size'] == len(payload)
              and info['entry'] == hex(ENTRY)
              and info['segs'][0][0] == '__TEXT',
              f"fixups={info['fixups']}, size={info['size']}")

        # 29-32: CLI.
        outpath = os.path.join(d, 'payload.bin')
        r = subprocess.run([sys.executable, TOOL, kpath, apath, outpath],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        blob_out = open(outpath, 'rb').read() if os.path.exists(outpath) else b''
        check('CLI packs kernel + ADT and prints info',
              r.returncode == 0 and blob_out[:8] == b'SWEETXNU'
              and 'size:' in r.stdout and 'virt_base:' in r.stdout,
              f'rc={r.returncode}, stderr={r.stderr[:120]}')
        outpath2 = os.path.join(d, 'payload-rd.bin')
        r = subprocess.run([sys.executable, TOOL, kpath, apath, outpath2,
                            '--ramdisk', rdpath, '--cmdline', 'rd=md0'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        check('CLI packs with --ramdisk and reports it',
              r.returncode == 0 and 'ramdisk:' in r.stdout,
              f'rc={r.returncode}, stderr={r.stderr[:120]}')
        r = subprocess.run([sys.executable, TOOL, os.path.join(d, 'nope'),
                            apath, outpath], capture_output=True, text=True, encoding='utf-8', errors='replace')
        check('CLI fails on a missing kernel', r.returncode != 0)
        r = subprocess.run([sys.executable, TOOL, '--help'],
                           capture_output=True, text=True, encoding='utf-8', errors='replace')
        check('--help exits 0', r.returncode == 0)

    passed = sum(1 for _, ok in results if ok)
    print(f'\n{passed}/{len(results)} checks passed')
    return 0 if passed == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
