# Regenerate 0096: on a dead-port eat, dump printable strings from the message
# body so the dead service can be identified.  Uses this XNU's accessors
# (ikm_inline_data) since `ikm_header`/`ikm_size` are not struct members here.
import difflib

path = 'D:/ios/buildtree/xnu/osfmk/ipc/ipc_kmsg.c'
src = open(path, encoding='utf-8', errors='replace').read().split('\n')

NL = chr(92) + 'n'


def idx(sub, start=0):
    for i in range(start, len(src)):
        if sub in src[i]:
            return i
    raise SystemExit('not found: ' + sub)


i1 = idx("if (!ip_active(port)) {", idx("Can't deliver to a dead port"))
i2 = idx('if (error == MACH_SEND_INVALID_DEST) {', i1)

ins1 = [
    "\t\t{",
    "\t\t\tstatic _Atomic uint32_t sweet_eat_total;",
    "\t\t\tstatic uint32_t sweet_eat_logged;",
    "\t\t\tuint32_t n;",
    "\t\t\tchar *base, *p;",
    "\t\t\tuint32_t scan, run, found;",
    "",
    "\t\t\tn = atomic_fetch_add_explicit(&sweet_eat_total, 1,",
    "\t\t\t    memory_order_relaxed) + 1;",
    "\t\t\t(void)n;",
    "\t\t\tif (sweet_eat_logged >= 250) {",
    "\t\t\t\tgoto sweet_eat_done;",
    "\t\t\t}",
    "\t\t\tsweet_eat_logged++;",
    "",
    "\t\t\tbase = (char *)ikm_inline_data(kmsg);",
    "\t\t\tif (MACH_MSGH_BITS_IS_COMPLEX(hdr->msgh_bits)) {",
    "\t\t\t\tmach_msg_body_t *body =",
    "\t\t\t\t    (mach_msg_body_t *)(base + sizeof(mach_msg_header_t));",
    "\t\t\t\tbase += sizeof(mach_msg_header_t) +",
    "\t\t\t\t    sizeof(mach_msg_body_t) +",
    "\t\t\t\t    body->msgh_descriptor_count *",
    "\t\t\t\t    sizeof(mach_msg_port_descriptor_t);",
    "\t\t\t} else {",
    "\t\t\t\tbase += sizeof(mach_msg_header_t);",
    "\t\t\t}",
    "\t\t\tscan = (hdr->msgh_size >=",
    "\t\t\t    (uint32_t)(base - (char *)ikm_inline_data(kmsg))) ?",
    "\t\t\t    hdr->msgh_size -",
    "\t\t\t    (uint32_t)(base - (char *)ikm_inline_data(kmsg)) : 0;",
    "\t\t\tif (scan > 768) {",
    "\t\t\t\tscan = 768;",
    "\t\t\t}",
    "\t\t\tp = base;",
    "\t\t\tfound = 0;",
    '\t\t\tprintf("SWEET IPC: eat port %p msgh_id %d bits %#x pid %d' + NL + '",',
    "\t\t\t    (void *)port, hdr->msgh_id, hdr->msgh_bits,",
    "\t\t\t    task_pid(current_task()));",
    "\t\t\tfor (run = 0; run < scan && found < 3; ) {",
    "\t\t\t\tchar tmp[64];",
    "\t\t\t\tuint32_t len = 0;",
    "",
    "\t\t\t\twhile (run + len < scan && len < 63 &&",
    "\t\t\t\t    p[run + len] >= 0x20 && p[run + len] < 0x7f) {",
    "\t\t\t\t\tlen++;",
    "\t\t\t\t}",
    "\t\t\t\tif (len >= 8) {",
    "\t\t\t\t\tbcopy(p + run, tmp, len);",
    "\t\t\t\t\ttmp[len] = 0;",
    '\t\t\t\t\tprintf("SWEET IPC:   str %s' + NL + '", tmp);',
    "\t\t\t\t\tfound++;",
    "\t\t\t\t\trun += len;",
    "\t\t\t\t} else {",
    "\t\t\t\t\trun++;",
    "\t\t\t\t}",
    "\t\t\t}",
    "\t\t}",
    "sweet_eat_done:",
    ";",
]
ins2 = [
    '\t\tprintf("SWEET IPC: send INVALID_DEST port %p msgh_id %d pid %d' + NL
    + '", (void *)port,',
    "\t\t    hdr->msgh_id, task_pid(current_task()));",
]

new = list(src)
assert 'ip_mq_unlock(port);' in new[i1 + 1], new[i1 + 1]
new[i1 + 2:i1 + 2] = ins1
j2 = i2 + len(ins1)
new[j2 + 1:j2 + 1] = ins2

# keep the diff context stable
diff = difflib.unified_diff(src, new, 'a/osfmk/ipc/ipc_kmsg.c',
    'b/osfmk/ipc/ipc_kmsg.c', lineterm='', n=3)
out = 'xnu/patches/0096-sweet-ipc-inactive-eat-trace.patch'
open(out, 'w', encoding='utf-8', newline='\n').write('\n'.join(diff) + '\n')
print('regenerated', out)
