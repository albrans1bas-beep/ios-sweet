"""Generate 0097: sweetpanel=WxH boot-arg drives the touch coordinate mapping.

Run with the tree clean (patch 0097 not applied).  Writes
xnu/patches/0097-sweet-panel-bootarg.patch.
"""
import difflib

SRC = 'D:/ios/buildtree/xnu/bsd/dev/sweet_virtio.c'
OUT = 'xnu/patches/0097-sweet-panel-bootarg.patch'
BS = chr(92)          # backslash
TAB = chr(9)


def main():
    src = open(SRC, encoding='utf-8', errors='replace').read().split('\n')

    # 1. panel defaults
    i = next(k for k, l in enumerate(src) if '#define VIN_PANEL_W' in l)
    if '1080' not in src[i]:
        raise SystemExit('unexpected VIN_PANEL_W line: ' + src[i])
    new = list(src)
    new[i] = '#define VIN_PANEL_W          1125'
    new[i + 1] = '#define VIN_PANEL_H          2436'

    # 2. runtime values + boot-arg parser, inserted before static vin_scale
    sig = next(k for k, l in enumerate(new) if 'vin_scale(uint32_t value, int axis)' in l)
    j = sig - 1
    while not new[j].startswith('static'):
        j -= 1
    nl_escape = BS + 'n'
    parser = [
        '/*',
        ' * Panel geometry.  The UI size comes from the ADT (SweetFramebuffer',
        ' * reads canvas-width/height), so the touch mapper has to agree with it.',
        ' * One "sweetpanel=WxH" boot-arg drives both.',
        ' */',
        'static int vin_panel_w = VIN_PANEL_W;',
        'static int vin_panel_h = VIN_PANEL_H;',
        '',
        'static void',
        'vin_panel_init(void)',
        '{',
        TAB + 'char want[32];',
        TAB + 'char *sep, *p;',
        TAB + 'int w = 0, h = 0;',
        '',
        TAB + 'if (!PE_parse_boot_argn("sweetpanel", want, sizeof(want))) {',
        TAB + TAB + 'return;',
        TAB + '}',
        TAB + "sep = strchr(want, 'x');",
        TAB + 'if (sep == NULL) {',
        TAB + TAB + 'return;',
        TAB + '}',
        TAB + 'for (p = want; p < sep; p++) {',
        TAB + TAB + "if (*p < '0' || *p > '9') {",
        TAB + TAB + TAB + 'return;',
        TAB + TAB + '}',
        TAB + TAB + "w = w * 10 + (*p - '0');",
        TAB + '}',
        TAB + 'for (p = sep + 1; *p != 0; p++) {',
        TAB + TAB + "if (*p < '0' || *p > '9') {",
        TAB + TAB + TAB + 'return;',
        TAB + TAB + '}',
        TAB + TAB + "h = h * 10 + (*p - '0');",
        TAB + '}',
        TAB + 'if (w < 320 || w > 4096 || h < 320 || h > 5120) {',
        TAB + TAB + 'return;',
        TAB + '}',
        TAB + 'vin_panel_w = w;',
        TAB + 'vin_panel_h = h;',
        TAB + 'printf("SWEET VIRTIO: panel %dx%d (touch mapping)' + nl_escape + '", w, h);',
        '}',
        '',
    ]
    new[j:j] = parser

    # 3. use the runtime values everywhere the constants were used
    for k, l in enumerate(new):
        if 'VIN_PANEL_H / 2 : VIN_PANEL_W / 2' in l:
            new[k] = l.replace('VIN_PANEL_H / 2 : VIN_PANEL_W / 2',
                               'vin_panel_h / 2 : vin_panel_w / 2')
        elif '(axis ? VIN_PANEL_H : VIN_PANEL_W)' in l:
            new[k] = l.replace('(axis ? VIN_PANEL_H : VIN_PANEL_W)',
                               '(axis ? vin_panel_h : vin_panel_w)')
        elif 'VIN_PANEL_W - 1' in l:
            new[k] = l.replace('VIN_PANEL_W - 1', 'vin_panel_w - 1')
        elif 'VIN_PANEL_H - 1' in l:
            new[k] = l.replace('VIN_PANEL_H - 1', 'vin_panel_h - 1')

    # 4. call the parser next to the other boot-args
    for k, l in enumerate(new):
        if 'PE_parse_boot_argn("sweetvio_test"' in l:
            new[k] = TAB + 'vin_panel_init();' + l
            break
    else:
        raise SystemExit('sweetvio_test anchor missing')

    diff = difflib.unified_diff(src, new, 'a/bsd/dev/sweet_virtio.c',
                                'b/bsd/dev/sweet_virtio.c', lineterm='', n=3)
    text = '\n'.join(diff) + '\n'
    open(OUT, 'w', encoding='utf-8', newline='\n').write(text)
    print('wrote', OUT, len(text), 'bytes')


if __name__ == '__main__':
    main()
