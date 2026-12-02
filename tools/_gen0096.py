# Regenerate 0096: on a dead-port eat, log the message size and a 16-byte hex
# dump of the body so the message can be identified offline.
import difflib
import os

path = 'D:/ios/buildtree/xnu/osfmk/ipc/ipc_kmsg.c'
try:
    src = open(path, encoding='utf-8', errors='replace').read().split('\n')
except OSError:
    raise SystemExit('cannot read ' + path) from None

NL = chr(92) + 'n'


def idx(sub, start=0):
    for i in range(start, len(src)):
        if sub in src[i]:
            return i
    raise SystemExit('not found: ' + sub)


i1 = idx("if (!ip_active(port)) {", idx("Can't deliver to a dead port"))
i2 = idx('if (error == MACH_SEND_INVALID_DEST) {', i1)

ins1 = [
    '\t\t{',
    '\t\t\tstatic _Atomic uint32_t sweet_eat_total;',
    '\t\t\tstatic uint32_t sweet_eat_logged;',
    '\t\t\tuint32_t n, scan, run;',
    '\t\t\tchar *base, *p;',
    '',
    '\t\t\tn = atomic_fetch_add_explicit(&sweet_eat_total, 1,',
    '\t\t\t    memory_order_relaxed) + 1;',
    '\t\t\t(void)n;',
    '\t\t\tif (sweet_eat_logged >= 120) {',
    '\t\t\t\tgoto sweet_eat_done;',
    '\t\t\t}',
    '\t\t\tsweet_eat_logged++;',
    '',
    '\t\t\tbase = (char *)ikm_inline_data(kmsg) + sizeof(mach_msg_header_t);',
    '\t\t\tscan = hdr->msgh_size > sizeof(mach_msg_header_t) ?',
    '\t\t\t    hdr->msgh_size - sizeof(mach_msg_header_t) : 0;',
    '\t\t\tif (scan > 768) {',
    '\t\t\t\tscan = 768;',
    '\t\t\t}',
    '\t\t\tp = base;',
    '\t\t\tprintf("SWEET IPC: eat port %p msgh_id %d bits %#x pid %d'
    + NL + '",',
    '\t\t\t    (void *)port, hdr->msgh_id, hdr->msgh_bits,',
    '\t\t\t    task_pid(current_task()));',
'			printf("SWEET IPC:   body size %u scan %u:' + NL + '",',
'			    (unsigned)hdr->msgh_size, (unsigned)scan);',
    '\t\t\tfor (run = 0; run < 16 && run < scan; run++) {',
    '\t\t\t\tprintf(" %02x", (unsigned char)p[run]);',
    '\t\t\t}',
    '\t\t\tprintf("'
    + NL + '");',
    '\t\t}',
    'sweet_eat_done:',
    '\t\t;',
]
ins2 = [
    '\t\tprintf("SWEET IPC: send INVALID_DEST port %p msgh_id %d pid %d'
    + NL + '", (void *)port,',
    '\t\t    hdr->msgh_id, task_pid(current_task()));',
]

new = list(src)
if 'ip_mq_unlock(port);' not in new[i1 + 1]:
    raise SystemExit('unexpected line after the inactive check')
new[i1 + 2:i1 + 2] = ins1
j2 = i2 + len(ins1)
new[j2 + 1:j2 + 1] = ins2

diff = difflib.unified_diff(src, new, 'a/osfmk/ipc/ipc_kmsg.c',
    'b/osfmk/ipc/ipc_kmsg.c', lineterm='', n=3)
out = 'xnu/patches/0096-sweet-ipc-inactive-eat-trace.patch'
os.makedirs(os.path.dirname(out), exist_ok=True)
open(out, 'w', encoding='utf-8', newline='\n').write('\n'.join(diff) + '\n')
print('regenerated', out)
