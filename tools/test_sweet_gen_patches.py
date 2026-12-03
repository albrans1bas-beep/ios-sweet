#!/usr/bin/env python3
"""Tests for tools/_gen0096.py and tools/_gen0097.py (W9).

The two kernel-patch generators are the only record of how patches 0096
(the dead-port eat trace) and 0097 (the sweetpanel=WxH boot-arg) were
made, and until now they had no suite at all: they only ever ran by hand
on the author's Windows host against the real xnu tree. Both hard-code
that tree's path (D:/ios/buildtree/xnu/...) and write the patch relative
to the working directory, so the suite runs a rewritten copy against a
fake xnu file in a temp dir and pins the behaviour that matters:

  * 0096: exit 0, the patch lands at xnu/patches/0096-...patch with the
    a/osfmk/ipc/ipc_kmsg.c headers, and it carries the eat trace (the
    SWEET IPC eat line, the 120-log cap, the sweet_eat_done label) and
    the INVALID_DEST line;
  * 0097: exit 0, the patch lands at xnu/patches/0097-...patch with the
    a/bsd/dev/sweet_virtio.c headers, and it carries the boot-arg parser
    (sweetpanel, the 320..4096 / 320..5120 bounds, the SWEET VIRTIO
    panel line), the runtime replacements for all four constant uses,
    and the vin_panel_init() call on the sweetvio_test line;
  * both patches are well-formed: every context and removed line in the
    diff appears in the fake source, and running twice gives
    byte-identical output;
  * both generators create xnu/patches/ when it is missing;
  * loud failure, no traceback: a missing anchor, the wrong line after
    the inactive check (0096), a panel default that is not 1125 (0097:
    'apply patch 0093 first'), a missing panel define, a missing
    vin_scale or sweetvio_test anchor (0097), and a missing source file
    all exit 1 with one line.

25 checks. No guest, no QEMU, no xnu tree - temp files and subprocess
only, so it runs on Windows too.

Run: python tools/test_sweet_gen_patches.py
"""
import os
import re
import subprocess
import sys
import tempfile

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
GEN0096 = os.path.join(HERE, '_gen0096.py')
GEN0097 = os.path.join(HERE, '_gen0097.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


FAKE_KMSG = """\
/* ipc_kmsg.c (fake, anchors only) */
#include <ipc/ipc_kmsg.h>

kern_return_t
ipc_kmsg_send(kmsg, option)
{
\tif (error) {
\t\t/* Can't deliver to a dead port */
\t\tif (!ip_active(port)) {
\t\t\tip_mq_unlock(port);
\t\t\treturn;
\t\t}
\t}
\tif (error == MACH_SEND_INVALID_DEST) {
\t\tprintf("send failed\\n");
\t}
\treturn KERN_SUCCESS;
}
"""

FAKE_VIRTIO = """\
/* sweet_virtio.c (fake, anchors only) */
#define VIN_PANEL_W 1125
#define VIN_PANEL_H 2436

static int
vin_scale(uint32_t value, int axis)
{
\tint mid = axis ? VIN_PANEL_H / 2 : VIN_PANEL_W / 2;
\tint full = (axis ? VIN_PANEL_H : VIN_PANEL_W);
\tint last_w = VIN_PANEL_W - 1;
\tint last_h = VIN_PANEL_H - 1;
\treturn value * mid / full + last_w + last_h;
}

void
sweetvio_init(void)
{
\tif (PE_parse_boot_argn("sweetvio_test", &test, sizeof(test))) {
\t\treturn;
\t}
}
"""

# (generator path, windows path baked into it, fake source, patch name)
GEN0096_SPEC = (GEN0096, 'D:/ios/buildtree/xnu/osfmk/ipc/ipc_kmsg.c',
                FAKE_KMSG, '0096-sweet-ipc-inactive-eat-trace.patch')
GEN0097_SPEC = (GEN0097, 'D:/ios/buildtree/xnu/bsd/dev/sweet_virtio.c',
                FAKE_VIRTIO, '0097-sweet-panel-bootarg.patch')


def run_gen(spec, fake_text=None, precreate_patches=True):
    """Run a generator copy against a fake xnu file in a temp dir.

    The generator's baked-in Windows path is rewritten to the fake file.
    Returns (rc, stdout, stderr, patch_text or None).
    """
    gen_path, win_path, default_text, patch_name = spec
    tmp = tempfile.mkdtemp()
    with open(gen_path, encoding='utf-8') as f:
        gen_text = f.read()
    fake_src = os.path.join(tmp, 'fake.c')
    with open(fake_src, 'w', encoding='utf-8', newline='\n') as f:
        f.write(fake_text if fake_text is not None else default_text)
    rewritten = gen_text.replace("'" + win_path + "'", repr(fake_src))
    assert win_path not in rewritten, 'baked-in path not rewritten'
    gen_copy = os.path.join(tmp, os.path.basename(gen_path))
    with open(gen_copy, 'w', encoding='utf-8', newline='\n') as f:
        f.write(rewritten)
    if precreate_patches:
        os.makedirs(os.path.join(tmp, 'xnu', 'patches'))
    r = subprocess.run([sys.executable, gen_copy], cwd=tmp,
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
    patch_path = os.path.join(tmp, 'xnu', 'patches', patch_name)
    patch_text = None
    if os.path.exists(patch_path):
        with open(patch_path, encoding='utf-8') as f:
            patch_text = f.read()
    return r.returncode, r.stdout, r.stderr, patch_text


def diff_lines_accounted_for(patch_text, fake_text):
    """Every context (' ') and removed ('-') line of the diff must be a
    line of the fake source, so the patch could apply to that source."""
    src_lines = fake_text.split('\n')
    for line in patch_text.split('\n'):
        if line.startswith((' ', '-')) and not line.startswith(('---', '-- ')):
            if line[1:] not in src_lines:
                return False, line
    return True, ''


def main():
    # ---- 0096: happy path ----
    rc, out, err, patch = run_gen(GEN0096_SPEC)
    check('0096 exits 0 and names its patch',
          rc == 0 and 'regenerated xnu/patches/0096-sweet-ipc-inactive-eat-trace.patch' in out,
          f'rc={rc} out={out!r} err={err!r}')
    check('0096 writes the patch file', patch is not None)
    check('0096 patch has the ipc_kmsg.c diff headers',
          patch is not None
          and '--- a/osfmk/ipc/ipc_kmsg.c' in patch
          and '+++ b/osfmk/ipc/ipc_kmsg.c' in patch)
    check('0096 patch carries the eat trace',
          patch is not None
          and 'SWEET IPC: eat port' in patch
          and 'sweet_eat_total' in patch
          and 'sweet_eat_logged >= 120' in patch
          and 'sweet_eat_done:' in patch,
          'eat line / total / 120 cap / done label')
    check('0096 patch carries the INVALID_DEST line',
          patch is not None and 'SWEET IPC: send INVALID_DEST' in patch)
    ok, bad = diff_lines_accounted_for(patch, FAKE_KMSG) if patch else (False, '')
    check('0096 patch context lines all come from the fake source', ok, bad)
    _, _, _, patch2 = run_gen(GEN0096_SPEC)
    check('0096 regeneration is byte-identical',
          patch is not None and patch == patch2)
    rc, out, err, patch = run_gen(GEN0096_SPEC, precreate_patches=False)
    check('0096 creates xnu/patches when it is missing',
          rc == 0 and patch is not None, f'rc={rc} err={err!r}')

    # ---- 0096: loud failures ----
    rc, out, err, patch = run_gen(
        GEN0096_SPEC, fake_text=FAKE_KMSG.replace(
            "/* Can't deliver to a dead port */\n", ''))
    check('0096 missing dead-port anchor exits 1 with one line, no traceback',
          rc == 1 and 'not found' in err and 'Traceback' not in err
          and patch is None, f'rc={rc} err={err!r}')
    rc, out, err, patch = run_gen(
        GEN0096_SPEC, fake_text=FAKE_KMSG.replace(
            '\t\t\tip_mq_unlock(port);\n', '\t\t\tip_mq_lock(port);\n'))
    check('0096 wrong line after the inactive check exits 1 naming it',
          rc == 1 and 'unexpected line after the inactive check' in err
          and 'Traceback' not in err and patch is None, f'rc={rc} err={err!r}')
    tmp = tempfile.mkdtemp()
    gen_text = open(GEN0096, encoding='utf-8').read()
    missing = os.path.join(tmp, 'no-such-file.c')
    gen_copy = os.path.join(tmp, '_gen0096.py')
    with open(gen_copy, 'w', encoding='utf-8') as f:
        f.write(gen_text.replace(
            "'D:/ios/buildtree/xnu/osfmk/ipc/ipc_kmsg.c'", repr(missing)))
    r = subprocess.run([sys.executable, gen_copy], cwd=tmp,
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
    check('0096 missing source file exits 1 with one line, no traceback',
          r.returncode == 1 and 'Traceback' not in r.stderr
          and r.stderr.strip().count('\n') == 0,
          f'rc={r.returncode} err={r.stderr!r}')

    # ---- 0097: happy path ----
    rc, out, err, patch = run_gen(GEN0097_SPEC)
    check('0097 exits 0 and names its patch',
          rc == 0 and 'wrote xnu/patches/0097-sweet-panel-bootarg.patch' in out,
          f'rc={rc} out={out!r} err={err!r}')
    check('0097 writes the patch file', patch is not None)
    check('0097 patch has the sweet_virtio.c diff headers',
          patch is not None
          and '--- a/bsd/dev/sweet_virtio.c' in patch
          and '+++ b/bsd/dev/sweet_virtio.c' in patch)
    check('0097 patch carries the boot-arg parser',
          patch is not None
          and 'PE_parse_boot_argn("sweetpanel"' in patch
          and 'SWEET VIRTIO: panel' in patch
          and 'w < 320 || w > 4096' in patch
          and 'vin_panel_w = w;' in patch,
          'sweetpanel / panel line / bounds / assignment')
    check('0097 patch replaces all four constant uses',
          patch is not None
          and 'vin_panel_h / 2 : vin_panel_w / 2' in patch
          and '(axis ? vin_panel_h : vin_panel_w)' in patch
          and 'vin_panel_w - 1' in patch
          and 'vin_panel_h - 1' in patch)
    check('0097 patch calls the parser on the sweetvio_test line',
          patch is not None and any(
              'vin_panel_init();' in line and 'sweetvio_test' in line
              for line in patch.split('\n') if line.startswith('+')),
          'added line must hold both')
    ok, bad = diff_lines_accounted_for(patch, FAKE_VIRTIO) if patch else (False, '')
    check('0097 patch context lines all come from the fake source', ok, bad)
    _, _, _, patch2 = run_gen(GEN0097_SPEC)
    check('0097 regeneration is byte-identical',
          patch is not None and patch == patch2)
    rc, out, err, patch = run_gen(GEN0097_SPEC, precreate_patches=False)
    check('0097 creates xnu/patches when it is missing',
          rc == 0 and patch is not None, f'rc={rc} err={err!r}')

    # ---- 0097: loud failures ----
    rc, out, err, patch = run_gen(
        GEN0097_SPEC, fake_text=FAKE_VIRTIO.replace('1125', '750'))
    check('0097 panel default not 1125 exits 1 asking for patch 0093',
          rc == 1 and 'apply patch 0093 first' in err
          and 'Traceback' not in err and patch is None, f'rc={rc} err={err!r}')
    rc, out, err, patch = run_gen(
        GEN0097_SPEC, fake_text=FAKE_VIRTIO.replace(
            '#define VIN_PANEL_W 1125\n', ''))
    check('0097 missing panel define exits 1 naming it, no traceback',
          rc == 1 and 'VIN_PANEL_W' in err and 'Traceback' not in err
          and patch is None, f'rc={rc} err={err!r}')
    rc, out, err, patch = run_gen(
        GEN0097_SPEC, fake_text=FAKE_VIRTIO.replace(
            'vin_scale(uint32_t value, int axis)',
            'vin_scale32(uint32_t value, int axis)'))
    check('0097 missing vin_scale exits 1 naming it, no traceback',
          rc == 1 and 'vin_scale' in err and 'Traceback' not in err
          and patch is None, f'rc={rc} err={err!r}')
    rc, out, err, patch = run_gen(
        GEN0097_SPEC, fake_text=FAKE_VIRTIO.replace(
            'PE_parse_boot_argn("sweetvio_test"', 'PE_parse_boot_argn("other"'))
    check('0097 missing sweetvio_test anchor exits 1 naming it',
          rc == 1 and 'sweetvio_test anchor missing' in err
          and 'Traceback' not in err and patch is None, f'rc={rc} err={err!r}')
    tmp = tempfile.mkdtemp()
    gen_text = open(GEN0097, encoding='utf-8').read()
    missing = os.path.join(tmp, 'no-such-file.c')
    gen_copy = os.path.join(tmp, '_gen0097.py')
    with open(gen_copy, 'w', encoding='utf-8') as f:
        f.write(gen_text.replace(
            "'D:/ios/buildtree/xnu/bsd/dev/sweet_virtio.c'", repr(missing)))
    r = subprocess.run([sys.executable, gen_copy], cwd=tmp,
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
    check('0097 missing source file exits 1 with one line, no traceback',
          r.returncode == 1 and 'Traceback' not in r.stderr
          and r.stderr.strip().count('\n') == 0,
          f'rc={r.returncode} err={r.stderr!r}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
