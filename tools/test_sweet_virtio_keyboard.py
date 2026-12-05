#!/usr/bin/env python3
"""Guest keyboard delivery for the scripted Safari drive (issue #114).

The host half of W5 (`tools/sweet-keys.py`) was already covered; this suite
covers the guest half: patch 0099 adds a keyboard-primary IOHIDEventService
and translates the Linux key codes QEMU's virtio keyboard delivers into USB
HID usages. Before it, the virtio input driver forwarded only Home, power and
volume, so `--type example.com` reached QEMU and died in `vin_event`.

Run: python tools/test_sweet_virtio_keyboard.py
Exit 0 when every check passes. No guest, no QEMU, no socket: the patch text
and the host tools are read as files.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PATCH = os.path.join(ROOT, 'xnu/patches/0100-sweet-virtio-keyboard-hid.patch')
QEMU = os.path.join(HERE, 'qemu-sweet.py')
WORKFLOW = os.path.join(ROOT, '.github/workflows/rootfs.yml')
KEYS = os.path.join(HERE, 'sweet-keys.py')

results = []


def check(name, ok, detail=''):
    results.append((name, bool(ok)))
    print(('PASS' if ok else 'FAIL') + ' - ' + name
          + (('  [' + detail + ']') if detail else ''))


def linux_map(text):
    """{linux key code: HID usage} out of the patch's designated table."""
    body = text.split('vin_hid_map[128] = {', 1)[1].split('};', 1)[0]
    out = {}
    for code, usage in re.findall(r'\[(\d+)\]\s*=\s*0x([0-9a-fA-F]+)', body):
        out[int(code)] = int(usage, 16)
    return out


def main():
    text = open(PATCH, encoding='utf-8').read()

    check('patch 0099 modifies the HID service, config table and virtio input',
          '--- a/iokit/Kernel/arm/hid/SweetHID.cpp' in text
          and '--- a/iokit/KernelConfigTables.cpp' in text
          and '--- a/bsd/dev/sweet_virtio.c' in text
          and '+++ b/iokit/Kernel/arm/hid/SweetHID.cpp' in text)

    check('a keyboard-primary IOHIDEventService is registered',
          'class SweetHIDKeyboard : public IOHIDEventService' in text
          and "'IOClass'         = SweetHIDKeyboard;" in text
          and "'IOProviderClass' = IOResources;" in text
          and 'kHIDPage_GenericDesktop' in text
          and 'kHIDUsage_GD_Keyboard' in text)

    check('keyboard events use the USB HID keyboard page and release',
          'IOHIDEvent::keyboardEvent(mach_absolute_time(),' in text
          and 'kHIDPage_KeyboardOrKeypad, usage, down' in text
          and 'sweet_hid_keyboard(uint32_t usage, int down)' in text
          and 'gSweetKeyboard->key(usage, down != 0)' in text)

    check('the virtio driver calls the keyboard entry from the key default',
          'extern void sweet_hid_keyboard(uint32_t usage, int down);' in text
          and 'sweet_hid_keyboard(usage, value != 0);' in text
          and 'uint8_t usage = vin_hid_usage(code);' in text)

    m = linux_map(text)
    url = [18, 45, 30, 50, 25, 38, 18, 52, 46, 24, 50]
    want = [0x08, 0x1b, 0x04, 0x10, 0x13, 0x0f, 0x08, 0x37, 0x06, 0x12, 0x10]
    got = [m.get(c) for c in url]
    check('example.com maps to HID E X A M P L E . C O M',
          got == want, f'{got}')

    check('Enter maps to HID 0x28',
          m.get(28) == 0x28, f'{m.get(28):#x}' if m.get(28) else 'missing')

    check('both shifts map to HID 0xe1 / 0xe5',
          m.get(42) == 0xe1 and m.get(54) == 0xe5,
          f'{m.get(42):#x}/{m.get(54):#x}')

    check('keypad multiply maps to HID 0x55, not Print Screen (#120)',
          m.get(55) == 0x55, f'{m.get(55):#x}' if m.get(55) else 'missing')

    check('Home stays the iOS Home button, not a text key',
          102 not in m
          and 'Home (102) is deliberately absent' in text)

    check('an unmapped code is ignored instead of typing a random key',
          'return code < sizeof(vin_hid_map) ? vin_hid_map[code] : 0;' in text
          and 'if (usage != 0)' in text)

    qemu = open(QEMU, encoding='utf-8').read()
    check('the launcher attaches the virtio keyboard for the input path',
          "'-device', 'virtio-keyboard-device'" in qemu)

    keys = open(KEYS, encoding='utf-8').read()
    check('sweet-keys --type maps dots and Return to the qcodes above',
          "'.': ('dot', False)" in keys and "'\\n': ('ret', False)" in keys)

    wf = open(WORKFLOW, encoding='utf-8').read()
    check('the smoke types example.com and presses Return after the Safari tap',
          'sweet-input.py' in wf and 'tap 562 2265' in wf
          and 'tap 562 2320' in wf
          and '--type "example.com"' in wf
          and 'sweet-keys.py --mon "$MON" --outdir qemu-out ret' in wf)

    xnu = open(os.path.join(ROOT, '.github/workflows/xnu.yml'),
               encoding='utf-8').read()
    check('the xnu build verifies the keyboard, vnet and fbdbg markers',
          'SweetHIDKeyboard' in xnu and 'SWEET VNET:' in xnu
          and 'sweet_fbdbg' in xnu)

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
