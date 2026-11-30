# Regenerate 0096 as a per-port HIT COUNTER: the stall eat is a repeated
# complex message to ONE dead port, so log a port on its 1st, 2nd, 4th, 8th,
# 16th ... eat instead of filtering by msgh_id (the earlier id-69 filter
# suppressed every eat, which means id 69 is the dominant pattern, not noise).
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
    "\t\t\tstatic uint32_t sweet_eat_key[8];",
    "\t\t\tstatic uint32_t sweet_eat_hits[8];",
    "\t\t\tstatic uint32_t sweet_eat_logged;",
    "\t\t\tuint32_t n, key, hits, i, slot;",
    "\t\t\tint logit;",
    "",
    "\t\t\tn = atomic_fetch_add_explicit(&sweet_eat_total, 1,",
    "\t\t\t    memory_order_relaxed) + 1;",
    "\t\t\tkey = (uint32_t)(uintptr_t)port;",
    "\t\t\tslot = 8;",
    "\t\t\tfor (i = 0; i < 8; i++) {",
    "\t\t\t\tif (sweet_eat_key[i] == key) {",
    "\t\t\t\t\tslot = i;",
    "\t\t\t\t\tbreak;",
    "\t\t\t\t}",
    "\t\t\t}",
    "\t\t\tif (slot == 8) {",
    "\t\t\t\tfor (i = 0; i < 8; i++) {",
    "\t\t\t\t\tif (sweet_eat_key[i] == 0) {",
    "\t\t\t\t\t\tslot = i;",
    "\t\t\t\t\t\tbreak;",
    "\t\t\t\t\t}",
    "\t\t\t\t}",
    "\t\t\t}",
    "\t\t\tif (slot == 8) {",
    "\t\t\t\tslot = n & 7;",
    "\t\t\t}",
    "\t\t\tif (sweet_eat_key[slot] != key) {",
    "\t\t\t\tsweet_eat_key[slot] = key;",
    "\t\t\t\tsweet_eat_hits[slot] = 0;",
    "\t\t\t}",
    "\t\t\tsweet_eat_hits[slot]++;",
    "\t\t\thits = sweet_eat_hits[slot];",
    "\t\t\t/* 1, 2, 4, 8, 16 ... : a hot dead port stands out */",
    "\t\t\tlogit = (hits == 1) || ((hits & (hits - 1)) == 0);",
    "\t\t\tif (logit && sweet_eat_logged < 400) {",
    "\t\t\t\tsweet_eat_logged++;",
    '\t\t\t\tprintf("SWEET IPC: eat port %p msgh_id %d bits %#x "',
    '\t\t\t\t    "pid %d hit %u of %u' + NL + '", (void *)port,',
    "\t\t\t\t    hdr->msgh_id, hdr->msgh_bits,",
    "\t\t\t\t    task_pid(current_task()), hits, n);",
    "\t\t\t}",
    "\t\t}",
]
ins2 = [
    '\t\tprintf("SWEET IPC: send INVALID_DEST port %p msgh_id %d'
    ' pid %d' + NL + '", (void *)port,',
    "\t\t    hdr->msgh_id, task_pid(current_task()));",
]

new = list(src)
assert 'ip_mq_unlock(port);' in new[i1 + 1]
new[i1 + 2:i1 + 2] = ins1
j2 = i2 + len(ins1)
new[j2 + 1:j2 + 1] = ins2

diff = difflib.unified_diff(src, new, 'a/osfmk/ipc/ipc_kmsg.c',
    'b/osfmk/ipc/ipc_kmsg.c', lineterm='', n=3)
out = 'xnu/patches/0096-sweet-ipc-inactive-eat-trace.patch'
open(out, 'w', encoding='utf-8', newline='\n').write('\n'.join(diff) + '\n')
print('regenerated', out)
