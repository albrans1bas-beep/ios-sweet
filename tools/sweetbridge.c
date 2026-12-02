/*
 * SWEET guest-side bridge helper — `sweetbridge` (W8 rung 2, checklist item 3).
 *
 * One daemon, one channel, three users: W8 bridge commands (`launch` /
 * `install` / `ping`), W5 clipboard (`clip-set` / `clip-get`) and W5 file
 * drop (`file-put`). It speaks the length-prefixed framing decided in
 * `docs/GUEST-BRIDGE.md` and already spoken by `tools/sweetctl.py`:
 *
 *   frame = 4-byte big-endian length N, then N bytes:
 *           UTF-8 JSON header, then the binary payload (if any).
 *   The header is the first complete JSON object in the body (a byte scan
 *   finds its closing brace, so binary payload bytes can never break the
 *   split). Every command gets one framed acknowledgement
 *   ({"ok": true, ...} or {"ok": false, "error": "..."}). A payload
 *   command arrives as one frame per 64 KiB chunk, each chunk header
 *   carrying `seq`, `chunks` and the chunk's `sha256`; the helper acks
 *   each chunk but the last with a progress ack {"ok": true, "seq": i},
 *   and the final ack after the last chunk is the command's answer.
 *
 * Commands (header -> answer):
 *   ping      {"cmd": "ping"}                                  -> {"ok": true, "version": "1"}
 *   launch    {"cmd": "launch", "bundle_id": "..."}            -> {"ok": true} or error
 *   install   {"cmd": "install", "name": "Foo.app.zip",
 *              "size": N, "seq": i, "chunks": K,
 *              "sha256": "<chunk hex>"}                        -> {"ok": true} or error
 *   clip-set  {"cmd": "clip-set", "text": "..."}               -> {"ok": true} or error
 *   clip-get  {"cmd": "clip-get"}                              -> {"ok": true, "text": "..."} or error
 *   file-put  {"cmd": "file-put", "path": "name", "size": N,
 *              "seq": i, "chunks": K, "sha256": "<chunk hex>"}  -> {"ok": true, "sha256": "..."} or error
 *
 * Install: the streamed bundle must be a `.zip` (the host zips an `.app`
 * directory to `<Name>.app.zip` first). It is staged under
 * `/var/mobile/Media/.sweet-stage/`, unzipped into
 * `/Applications/<Name>.app`, and answered `ok` only once the files are
 * in place; a half-installed bundle is removed, never left behind. The
 * answer carries a `note` when the SpringBoard rescan trigger is still
 * unknown (see below) — the trigger question is open until a booted
 * guest answers it, and a respring may still be needed before the app
 * shows up.
 *
 * Launch: first attempt is `LSApplicationWorkspace
 * openApplicationWithBundleID:` (dlopen'd, so a missing class is an
 * honest error, not a link failure). If the daemon context cannot open
 * apps at all, that is a rung-2 finding, not a protocol failure — the
 * helper reports it and the host falls back to driving the tap
 * (`sweet-input.py`), which already works.
 *
 * Clipboard: `UIPasteboard` general pasteboard, dlopen'd from UIKit.
 * Whether a root daemon can write it is an open question (see
 * `docs/GUEST-BRIDGE.md`); if it cannot, the answer is an error and the
 * clipboard half splits out into a small `mobile` helper later. Do not
 * guess; test in a booted guest.
 *
 * Signing: how this binary is signed/trusted so launchd will run it is
 * the open question shared with `sweetgestalthelp`
 * (`docs/GESTALT-STANDIN.md`). Whatever answer W3 finds applies here
 * too. Install is at image build time by `tools/sweet-root-tweaks.py`
 * (rung-2 checklist item 4, not this file); start is a launchd job
 * using the same repurposed-job pattern as `mgprobe`.
 *
 * Device: the helper opens the virtio-console port. Which `/dev` node
 * iOS exposes for it is an open question — the default candidates are
 * tried in order, overridable with the `SWEET_BRIDGE_DEV` environment
 * variable or a command-line argument. If no console device enumerates
 * after one kernel-patch attempt, the stop rule in `docs/GUEST-BRIDGE.md`
 * applies (ship QMP-only control) — do not build a second channel.
 *
 * Build (macOS runner, same pattern as `tools/mgprobe.c` — iphoneos SDK,
 * arm64e; wired into `.github/workflows/xnu.yml`, step "Build the guest
 * bridge helper", which publishes the binary to the `kernel-latest`
 * rolling release so rootfs.yml can fetch it like `mgprobe`):
 *   xcrun -sdk iphoneos clang -arch arm64e -O2 -Wall -Wextra \
 *     -o sweetbridge tools/sweetbridge.c \
 *     -framework CoreFoundation -framework Foundation -lz
 *
 * Host test build (no iOS SDK needed; the bridge becomes a TCP
 * loopback endpoint so the real `sweetctl.py` can talk to it, and
 * launch/clipboard use honest stubs — see SWEETBRIDGE_HOST_TEST
 * below):
 *   gcc -DSWEETBRIDGE_HOST_TEST -Wall -Wextra -O2 \
 *     -o /tmp/sweetbridge-test tools/sweetbridge.c -lz
 *   SWEETBRIDGE_TEST_ROOT=/tmp/sb-root ./sweetbridge-test tcp:127.0.0.1:0
 *
 * Stateless between commands: each frame is self-contained, the helper
 * keeps no session, so a killed channel loses at most one command and
 * the next `ping` re-proves the bridge.
 */

#include <sys/types.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <arpa/inet.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifdef SWEETBRIDGE_HOST_TEST
/* Host test build: no iOS frameworks, no virtio-console device. The
 * bridge is a TCP loopback endpoint (tcp:host:port, issue #6 — the
 * same wire sweetctl.py speaks on every host, so the host-test build
 * runs on Windows too) and file paths are rooted under
 * SWEETBRIDGE_TEST_ROOT, so the real sweetctl.py can exercise the
 * whole wire protocol (ping / clip round-trip / chunked file-put /
 * chunked install) on a Linux host. launch answers an honest error
 * and the clipboard is in-memory — both are labelled as test stubs,
 * never shipped. */
#define SB_TEST 1
#else
#include <dlfcn.h>
#include <zlib.h>
#if defined(__APPLE__)
#include <objc/runtime.h>
#include <objc/message.h>
#include <CoreFoundation/CoreFoundation.h>
#endif
#endif

#ifdef SB_TEST
#include <zlib.h>
#endif

#define SB_VERSION "1"
#define SB_MAX_FRAME (64 * 1024 * 1024)   /* guard: a corrupt length prefix must not OOM us */
#define SB_CHUNK 65536                    /* one frame per 64 KiB of payload (sweetctl.py) */
#define SB_STAGE_DIR "/var/mobile/Media/.sweet-stage"
#define SB_MEDIA_DIR "/var/mobile/Media"
#define SB_DOWNLOADS_DIR "/var/mobile/Media/Downloads"
#define SB_APPS_DIR "/Applications"

/* ------------------------------------------------------------------ */
/* Logging                                                             */
/* ------------------------------------------------------------------ */

static void sb_log(const char *fmt, ...)
{
    va_list ap;
    char ts[32];
    time_t now = time(NULL);
    struct tm tm;

    localtime_r(&now, &tm);
    strftime(ts, sizeof(ts), "%H:%M:%S", &tm);
    fprintf(stderr, "[sweetbridge %s] ", ts);
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    fflush(stderr);
}

/* ------------------------------------------------------------------ */
/* Paths: on the device every path is absolute as written; in the host */
/* test build they are rooted under SWEETBRIDGE_TEST_ROOT.              */
/* ------------------------------------------------------------------ */

static char g_root[PATH_MAX] = "";

static void sb_path(char *out, size_t outsz, const char *rel)
{
    snprintf(out, outsz, "%s%s", g_root, rel);
}

/* mkdir -p (0755). Returns 0 on success. */
static int sb_mkdir_p(const char *path)
{
    char tmp[PATH_MAX];
    char *p;
    size_t len;

    if (path == NULL || *path == '\0')
        return -1;
    len = strlen(path);
    if (len >= sizeof(tmp))
        return -1;
    memcpy(tmp, path, len + 1);
    if (len > 1 && tmp[len - 1] == '/')
        tmp[len - 1] = '\0';
    for (p = tmp + 1; *p != '\0'; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0755) != 0 && errno != EEXIST)
                return -1;
            *p = '/';
        }
    }
    if (mkdir(tmp, 0755) != 0 && errno != EEXIST)
        return -1;
    return 0;
}

/* Reject a name that would escape its directory: absolute, or any ".."
 * component. Returns 0 when safe. */
static int sb_name_safe(const char *name)
{
    const char *p;

    if (name == NULL || *name == '\0')
        return -1;
    if (name[0] == '/')
        return -1;
    for (p = name; *p != '\0'; p++) {
        if (p[0] == '.' && p[1] == '.' &&
            (p == name || p[-1] == '/') &&
            (p[2] == '/' || p[2] == '\0'))
            return -1;
    }
    return 0;
}

static const char *sb_basename(const char *path)
{
    const char *slash = strrchr(path, '/');
    return slash != NULL ? slash + 1 : path;
}

/* ------------------------------------------------------------------ */
/* SHA-256 (FIPS 180-4, self-contained: no CommonCrypto dependency,    */
/* so the helper also builds wherever the SDK headers are thin).       */
/* ------------------------------------------------------------------ */

typedef struct {
    uint32_t h[8];
    uint64_t len;
    unsigned char buf[64];
    size_t buflen;
} sb_sha256;

static const uint32_t sb_k[64] = {
    0x428a2f98u, 0x71374491u, 0xb5c0fbcfu, 0xe9b5dba5u,
    0x3956c25bu, 0x59f111f1u, 0x923f82a4u, 0xab1c5ed5u,
    0xd807aa98u, 0x12835b01u, 0x243185beu, 0x550c7dc3u,
    0x72be5d74u, 0x80deb1feu, 0x9bdc06a7u, 0xc19bf174u,
    0xe49b69c1u, 0xefbe4786u, 0x0fc19dc6u, 0x240ca1ccu,
    0x2de92c6fu, 0x4a7484aau, 0x5cb0a9dcu, 0x76f988dau,
    0x983e5152u, 0xa831c66du, 0xb00327c8u, 0xbf597fc7u,
    0xc6e00bf3u, 0xd5a79147u, 0x06ca6351u, 0x14292967u,
    0x27b70a85u, 0x2e1b2138u, 0x4d2c6dfcu, 0x53380d13u,
    0x650a7354u, 0x766a0abbu, 0x81c2c92eu, 0x92722c85u,
    0xa2bfe8a1u, 0xa81a664bu, 0xc24b8b70u, 0xc76c51a3u,
    0xd192e819u, 0xd6990624u, 0xf40e3585u, 0x106aa070u,
    0x19a4c116u, 0x1e376c08u, 0x2748774cu, 0x34b0bcb5u,
    0x391c0cb3u, 0x4ed8aa4au, 0x5b9cca4fu, 0x682e6ff3u,
    0x748f82eeu, 0x78a5636fu, 0x84c87814u, 0x8cc70208u,
    0x90befffau, 0xa4506cebu, 0xbef9a3f7u, 0xc67178f2u
};

#define SB_ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

static void sb_sha256_block(sb_sha256 *c, const unsigned char *p)
{
    uint32_t w[64];
    uint32_t a, b, cc, d, e, f, g, h, t1, t2;
    int i;

    for (i = 0; i < 16; i++)
        w[i] = ((uint32_t)p[i * 4] << 24) | ((uint32_t)p[i * 4 + 1] << 16) |
               ((uint32_t)p[i * 4 + 2] << 8) | (uint32_t)p[i * 4 + 3];
    for (i = 16; i < 64; i++) {
        uint32_t s0 = SB_ROR(w[i - 15], 7) ^ SB_ROR(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = SB_ROR(w[i - 2], 17) ^ SB_ROR(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    a = c->h[0]; b = c->h[1]; d = c->h[3]; e = c->h[4];
    f = c->h[5]; g = c->h[6]; h = c->h[7];
    /* c->h[2] is carried in the loop as `cc` below via the rotation. */
    cc = c->h[2];
    for (i = 0; i < 64; i++) {
        uint32_t s1 = SB_ROR(e, 6) ^ SB_ROR(e, 11) ^ SB_ROR(e, 25);
        uint32_t ch = (e & f) ^ (~e & g);
        t1 = h + s1 + ch + sb_k[i] + w[i];
        {
            uint32_t s0 = SB_ROR(a, 2) ^ SB_ROR(a, 13) ^ SB_ROR(a, 22);
            uint32_t maj = (a & b) ^ (a & cc) ^ (b & cc);
            t2 = s0 + maj;
        }
        h = g; g = f; f = e; e = d + t1;
        d = cc; cc = b; b = a; a = t1 + t2;
    }
    c->h[0] += a; c->h[1] += b; c->h[2] += cc; c->h[3] += d; c->h[4] += e;
    c->h[5] += f; c->h[6] += g; c->h[7] += h;
}

static void sb_sha256_init(sb_sha256 *c)
{
    c->h[0] = 0x6a09e667u; c->h[1] = 0xbb67ae85u;
    c->h[2] = 0x3c6ef372u; c->h[3] = 0xa54ff53au;
    c->h[4] = 0x510e527fu; c->h[5] = 0x9b05688cu;
    c->h[6] = 0x1f83d9abu; c->h[7] = 0x5be0cd19u;
    c->len = 0;
    c->buflen = 0;
}

static void sb_sha256_update(sb_sha256 *c, const void *data, size_t len)
{
    const unsigned char *p = (const unsigned char *)data;

    c->len += len;
    while (len > 0) {
        size_t take = 64 - c->buflen;
        if (take > len)
            take = len;
        memcpy(c->buf + c->buflen, p, take);
        c->buflen += take;
        p += take;
        len -= take;
        if (c->buflen == 64) {
            sb_sha256_block(c, c->buf);
            c->buflen = 0;
        }
    }
}

static void sb_sha256_final(sb_sha256 *c, unsigned char out[32])
{
    uint64_t bits = c->len * 8;
    unsigned char pad = 0x80;
    unsigned char zero = 0;
    unsigned char lenbuf[8];
    int i;

    sb_sha256_update(c, &pad, 1);
    while (c->buflen != 56)
        sb_sha256_update(c, &zero, 1);
    for (i = 0; i < 8; i++)
        lenbuf[i] = (unsigned char)(bits >> (56 - 8 * i));
    /* buflen is 56 here, so the 8 length bytes complete the block. */
    memcpy(c->buf + c->buflen, lenbuf, 8);
    c->buflen += 8;
    if (c->buflen == 64) {
        sb_sha256_block(c, c->buf);
        c->buflen = 0;
    }
    for (i = 0; i < 8; i++) {
        out[i * 4] = (unsigned char)(c->h[i] >> 24);
        out[i * 4 + 1] = (unsigned char)(c->h[i] >> 16);
        out[i * 4 + 2] = (unsigned char)(c->h[i] >> 8);
        out[i * 4 + 3] = (unsigned char)c->h[i];
    }
}

static void sb_sha256_hex(const unsigned char digest[32], char out[65])
{
    static const char hexd[] = "0123456789abcdef";
    int i;

    for (i = 0; i < 32; i++) {
        out[i * 2] = hexd[digest[i] >> 4];
        out[i * 2 + 1] = hexd[digest[i] & 0x0f];
    }
    out[64] = '\0';
}

/* SHA-256 of a whole buffer (chunk verification). */
static void sb_sha256_buf(const void *data, size_t len, char out[65])
{
    sb_sha256 c;
    unsigned char digest[32];

    sb_sha256_init(&c);
    sb_sha256_update(&c, data, len);
    sb_sha256_final(&c, digest);
    sb_sha256_hex(digest, out);
}

/* ------------------------------------------------------------------ */
/* Minimal JSON: the headers are flat objects with string / number    */
/* values, so a small field extractor is enough — no JSON library in   */
/* the guest.                                                          */
/* ------------------------------------------------------------------ */

/* Find `"key"` then `:` then a JSON string value; unescape \" and \\.
 * Returns 0 on success. */
static int sb_json_get_string(const char *json, const char *key,
                              char *out, size_t outsz)
{
    char pat[128];
    const char *p, *s, *e;
    size_t oi = 0;

    if (json == NULL || key == NULL || out == NULL || outsz == 0)
        return -1;
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    p = strstr(json, pat);
    if (p == NULL)
        return -1;
    p += strlen(pat);
    while (*p == ' ' || *p == '\t')
        p++;
    if (*p != ':')
        return -1;
    p++;
    while (*p == ' ' || *p == '\t')
        p++;
    if (*p != '"')
        return -1;
    s = p + 1;
    e = s;
    while (*e != '\0') {
        if (*e == '\\' && e[1] != '\0') {
            e += 2;
            continue;
        }
        if (*e == '"')
            break;
        e++;
    }
    if (*e != '"')
        return -1;
    p = s;
    while (p < e && oi + 1 < outsz) {
        if (*p == '\\' && p + 1 < e) {
            p++;
            switch (*p) {
            case 'n': out[oi++] = '\n'; break;
            case 't': out[oi++] = '\t'; break;
            case 'r': out[oi++] = '\r'; break;
            default: out[oi++] = *p; break;
            }
            p++;
        } else {
            out[oi++] = *p++;
        }
    }
    out[oi] = '\0';
    return 0;
}

/* Find `"key"` then `:` then an unsigned number. Returns 0 on success. */
static int sb_json_get_u64(const char *json, const char *key, uint64_t *out)
{
    char pat[128];
    const char *p;
    char *end;

    if (json == NULL || key == NULL || out == NULL)
        return -1;
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    p = strstr(json, pat);
    if (p == NULL)
        return -1;
    p += strlen(pat);
    while (*p == ' ' || *p == '\t')
        p++;
    if (*p != ':')
        return -1;
    p++;
    while (*p == ' ' || *p == '\t')
        p++;
    if (*p < '0' || *p > '9')
        return -1;
    *out = strtoull(p, &end, 10);
    if (end == p)
        return -1;
    return 0;
}

/* Escape a string for inclusion in a JSON string value. */
static void sb_json_escape(const char *in, char *out, size_t outsz)
{
    size_t oi = 0;
    const char *p;

    if (in == NULL)
        in = "";
    for (p = in; *p != '\0' && oi + 1 < outsz; p++) {
        switch (*p) {
        case '"': case '\\':
            if (oi + 2 < outsz) { out[oi++] = '\\'; out[oi++] = *p; }
            break;
        case '\n':
            if (oi + 2 < outsz) { out[oi++] = '\\'; out[oi++] = 'n'; }
            break;
        case '\r':
            if (oi + 2 < outsz) { out[oi++] = '\\'; out[oi++] = 'r'; }
            break;
        case '\t':
            if (oi + 2 < outsz) { out[oi++] = '\\'; out[oi++] = 't'; }
            break;
        default:
            out[oi++] = *p;
            break;
        }
    }
    out[oi] = '\0';
}

/* ------------------------------------------------------------------ */
/* Frames: the exact wire format sweetctl.py speaks.                   */
/* ------------------------------------------------------------------ */

static int sb_read_exact(int fd, void *buf, size_t n)
{
    unsigned char *p = (unsigned char *)buf;
    size_t got = 0;

    while (got < n) {
        ssize_t r = read(fd, p + got, n - got);
        if (r == 0)
            return -1;              /* EOF */
        if (r < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        got += (size_t)r;
    }
    return 0;
}

static int sb_write_all(int fd, const void *buf, size_t n)
{
    const unsigned char *p = (const unsigned char *)buf;
    size_t sent = 0;

    while (sent < n) {
        ssize_t r = write(fd, p + sent, n - sent);
        if (r < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        sent += (size_t)r;
    }
    return 0;
}

/* Byte offset just past the first complete JSON object in body — the
 * same scan as sweetctl.py `_json_object_end`: UTF-8 continuation
 * bytes never equal the ASCII braces, quote or backslash tracked here,
 * so a binary payload after the header can never break the split.
 * Returns (size_t)-1 when the object never closes. */
static size_t sb_json_object_end(const unsigned char *body, size_t len)
{
    size_t i;
    int depth = 0, in_str = 0, esc = 0;

    for (i = 0; i < len; i++) {
        unsigned char b = body[i];
        if (in_str) {
            if (esc)
                esc = 0;
            else if (b == 0x5c)
                esc = 1;
            else if (b == 0x22)
                in_str = 0;
        } else {
            if (b == 0x22)
                in_str = 1;
            else if (b == 0x7b)
                depth++;
            else if (b == 0x7d) {
                depth--;
                if (depth == 0)
                    return i + 1;
            }
        }
    }
    return (size_t)-1;
}

/* Read one frame. On success *body_out holds a malloc'd N-byte body
 * (not NUL-terminated; the caller adds one) and returns 0. Returns -1
 * on EOF, a bad length, or a short read. */
static int sb_read_frame(int fd, unsigned char **body_out, size_t *len_out)
{
    unsigned char lenbuf[4];
    uint32_t n;
    unsigned char *body;

    if (sb_read_exact(fd, lenbuf, 4) != 0)
        return -1;
    n = ((uint32_t)lenbuf[0] << 24) | ((uint32_t)lenbuf[1] << 16) |
        ((uint32_t)lenbuf[2] << 8) | (uint32_t)lenbuf[3];
    if (n == 0 || n > SB_MAX_FRAME)
        return -1;
    body = (unsigned char *)malloc(n + 1);
    if (body == NULL)
        return -1;
    if (sb_read_exact(fd, body, n) != 0) {
        free(body);
        return -1;
    }
    body[n] = '\0';
    *body_out = body;
    *len_out = n;
    return 0;
}

/* Split a frame body into header JSON and payload pointer/length.
 * The header is copied into a fresh malloc'd NUL-terminated buffer:
 * NUL-terminating in place would overwrite the first payload byte
 * (the header ends exactly where the payload begins). The caller frees
 * both *header_out and the frame body. Returns 0 on success. */
static int sb_split_frame(unsigned char *body, size_t len,
                          char **header_out,
                          unsigned char **payload_out, size_t *payload_len)
{
    size_t end;
    char *header;

    if (len == 0 || body[0] != '{')
        return -1;
    end = sb_json_object_end(body, len);
    if (end == (size_t)-1)
        return -1;
    header = (char *)malloc(end + 1);
    if (header == NULL)
        return -1;
    memcpy(header, body, end);
    header[end] = '\0';
    *header_out = header;
    *payload_out = body + end;
    *payload_len = len - end;
    return 0;
}

/* Send one frame: header JSON + payload bytes. */
static int sb_send_frame(int fd, const char *header_json,
                         const void *payload, size_t payload_len)
{
    size_t hlen = strlen(header_json);
    size_t total = hlen + payload_len;
    unsigned char lenbuf[4];

    if (total > SB_MAX_FRAME)
        return -1;
    lenbuf[0] = (unsigned char)((total >> 24) & 0xff);
    lenbuf[1] = (unsigned char)((total >> 16) & 0xff);
    lenbuf[2] = (unsigned char)((total >> 8) & 0xff);
    lenbuf[3] = (unsigned char)(total & 0xff);
    if (sb_write_all(fd, lenbuf, 4) != 0)
        return -1;
    if (sb_write_all(fd, header_json, hlen) != 0)
        return -1;
    if (payload_len > 0 && sb_write_all(fd, payload, payload_len) != 0)
        return -1;
    return 0;
}

/* Send {"ok": true, ...extra} or {"ok": false, "error": "..."}.
 * `extra` is already-formatted `, "key": value` JSON (or NULL). */
static int sb_send_ack(int fd, int ok, const char *error, const char *extra)
{
    char buf[4096];
    char esc[2048];

    if (ok) {
        if (extra != NULL)
            snprintf(buf, sizeof(buf), "{\"ok\": true%s}", extra);
        else
            snprintf(buf, sizeof(buf), "{\"ok\": true}");
    } else {
        sb_json_escape(error != NULL ? error : "unknown error",
                       esc, sizeof(esc));
        snprintf(buf, sizeof(buf), "{\"ok\": false, \"error\": \"%s\"}", esc);
    }
    return sb_send_frame(fd, buf, NULL, 0);
}

/* ------------------------------------------------------------------ */
/* launch — LSApplicationWorkspace openApplicationWithBundleID:        */
/* Clipboard — UIPasteboard general pasteboard. Both are dlopen'd so   */
/* a missing class is an honest error, not a link failure. On the host */
/* test build they are labelled stubs: launch errors, clipboard is    */
/* in-memory.                                                          */
/* ------------------------------------------------------------------ */

#ifdef SB_TEST
static char g_clip[65536] = "";

static int sb_do_launch(const char *bundle_id, char *err, size_t errsz)
{
    (void)bundle_id;
    snprintf(err, errsz,
             "launch unavailable in host test build (no iOS runtime)");
    return -1;
}

static int sb_do_clip_set(const char *text, char *err, size_t errsz)
{
    if (strlen(text) >= sizeof(g_clip)) {
        snprintf(err, errsz, "clipboard text too long");
        return -1;
    }
    strcpy(g_clip, text);
    return 0;
}

static int sb_do_clip_get(char *out, size_t outsz, char *err, size_t errsz)
{
    (void)err; (void)errsz;
    snprintf(out, outsz, "%s", g_clip);
    return 0;
}

#else /* device build */

#if defined(__APPLE__)
/* Build an NSString from UTF-8 without linking Foundation at build
 * time: the class is looked up at runtime, like everything else here. */
static void *sb_nsstring(const char *utf8)
{
    Class cls = objc_getClass("NSString");
    SEL sel;
    if (cls == Nil)
        return NULL;
    sel = sel_registerName("stringWithUTF8String:");
    return ((void *(*)(Class, SEL, const char *))objc_msgSend)(cls, sel, utf8);
}

static int sb_do_launch(const char *bundle_id, char *err, size_t errsz)
{
    void *ws_cls, *ws, *bid;
    SEL sel_default, sel_open;
    BOOL opened;

    /* LSApplicationWorkspace lives in MobileCoreServices on iOS 16. */
    dlopen("/System/Library/Frameworks/MobileCoreServices.framework/MobileCoreServices",
           RTLD_LAZY);
    ws_cls = (void *)objc_getClass("LSApplicationWorkspace");
    if (ws_cls == NULL) {
        snprintf(err, errsz,
                 "LSApplicationWorkspace unavailable (no class)");
        return -1;
    }
    sel_default = sel_registerName("defaultWorkspace");
    ws = ((void *(*)(void *, SEL))objc_msgSend)(ws_cls, sel_default);
    if (ws == NULL) {
        snprintf(err, errsz, "defaultWorkspace returned nil");
        return -1;
    }
    bid = sb_nsstring(bundle_id);
    if (bid == NULL) {
        snprintf(err, errsz, "could not build NSString for bundle id");
        return -1;
    }
    sel_open = sel_registerName("openApplicationWithBundleID:");
    opened = ((BOOL(*)(void *, SEL, void *))objc_msgSend)(ws, sel_open, bid);
    if (!opened) {
        snprintf(err, errsz,
                 "openApplicationWithBundleID: refused %s", bundle_id);
        return -1;
    }
    return 0;
}

static int sb_do_clip_set(const char *text, char *err, size_t errsz)
{
    void *pb_cls, *pb, *ns;
    SEL sel_general, sel_set;

    dlopen("/System/Library/Frameworks/UIKit.framework/UIKit", RTLD_LAZY);
    pb_cls = (void *)objc_getClass("UIPasteboard");
    if (pb_cls == NULL) {
        snprintf(err, errsz, "UIPasteboard unavailable (no class)");
        return -1;
    }
    sel_general = sel_registerName("generalPasteboard");
    pb = ((void *(*)(void *, SEL))objc_msgSend)(pb_cls, sel_general);
    if (pb == NULL) {
        snprintf(err, errsz, "generalPasteboard returned nil");
        return -1;
    }
    ns = sb_nsstring(text);
    if (ns == NULL) {
        snprintf(err, errsz, "could not build NSString for text");
        return -1;
    }
    sel_set = sel_registerName("setString:");
    ((void (*)(void *, SEL, void *))objc_msgSend)(pb, sel_set, ns);
    return 0;
}

static int sb_do_clip_get(char *out, size_t outsz, char *err, size_t errsz)
{
    void *pb_cls, *pb, *ns;
    SEL sel_general, sel_string;
    const char *utf8;

    dlopen("/System/Library/Frameworks/UIKit.framework/UIKit", RTLD_LAZY);
    pb_cls = (void *)objc_getClass("UIPasteboard");
    if (pb_cls == NULL) {
        snprintf(err, errsz, "UIPasteboard unavailable (no class)");
        return -1;
    }
    sel_general = sel_registerName("generalPasteboard");
    pb = ((void *(*)(void *, SEL))objc_msgSend)(pb_cls, sel_general);
    if (pb == NULL) {
        snprintf(err, errsz, "generalPasteboard returned nil");
        return -1;
    }
    sel_string = sel_registerName("string");
    ns = ((void *(*)(void *, SEL))objc_msgSend)(pb, sel_string);
    if (ns == NULL) {
        out[0] = '\0';
        return 0;
    }
    {
        SEL sel_utf8 = sel_registerName("UTF8String");
        utf8 = ((const char *(*)(void *, SEL))objc_msgSend)(ns, sel_utf8);
    }
    if (utf8 == NULL) {
        out[0] = '\0';
        return 0;
    }
    snprintf(out, outsz, "%s", utf8);
    return 0;
}
#else /* not __APPLE__ and not a test build: never shipped this way */
static int sb_do_launch(const char *bundle_id, char *err, size_t errsz)
{
    (void)bundle_id;
    snprintf(err, errsz, "launch not built for this platform");
    return -1;
}
static int sb_do_clip_set(const char *text, char *err, size_t errsz)
{
    (void)text;
    snprintf(err, errsz, "clipboard not built for this platform");
    return -1;
}
static int sb_do_clip_get(char *out, size_t outsz, char *err, size_t errsz)
{
    (void)out; (void)outsz;
    snprintf(err, errsz, "clipboard not built for this platform");
    return -1;
}
#endif /* __APPLE__ */
#endif /* SB_TEST */

/* ------------------------------------------------------------------ */
/* Minimal ZIP reader: stored + deflated entries, no encryption, no    */
/* zip64, no data descriptors. The host zips with Python `zipfile`,   */
/* which writes sizes in the local headers, so sequential local-header */
/* parsing is enough — no central directory walk.                      */
/* ------------------------------------------------------------------ */

static uint16_t sb_rd16(const unsigned char *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static uint32_t sb_rd32(const unsigned char *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* Copy exactly n bytes from f to out, or -1. */
static int sb_copy_n(FILE *f, FILE *out, uint32_t n)
{
    unsigned char buf[8192];
    uint32_t left = n;

    while (left > 0) {
        size_t want = left < sizeof(buf) ? left : sizeof(buf);
        size_t r = fread(buf, 1, want, f);
        if (r == 0)
            return -1;
        if (fwrite(buf, 1, r, out) != r)
            return -1;
        left -= (uint32_t)r;
    }
    return 0;
}

/* Inflate exactly csize compressed bytes from f into out (usize bytes
 * expected). Returns 0 on success. */
static int sb_inflate_n(FILE *f, FILE *out, uint32_t csize, uint32_t usize)
{
    z_stream zs;
    unsigned char in[8192];
    unsigned char obuf[8192];
    uint32_t left = csize;
    uint32_t produced = 0;
    int ret;

    memset(&zs, 0, sizeof(zs));
    if (inflateInit2(&zs, -15) != Z_OK)     /* raw deflate */
        return -1;
    ret = Z_OK;
    while (left > 0 || ret != Z_STREAM_END) {
        if (zs.avail_in == 0 && left > 0) {
            size_t want = left < sizeof(in) ? left : sizeof(in);
            size_t r = fread(in, 1, want, f);
            if (r == 0) {
                ret = Z_DATA_ERROR;
                break;
            }
            zs.next_in = in;
            zs.avail_in = (uInt)r;
            left -= (uint32_t)r;
        }
        zs.next_out = obuf;
        zs.avail_out = sizeof(obuf);
        ret = inflate(&zs, Z_NO_FLUSH);
        {
            size_t have = sizeof(obuf) - zs.avail_out;
            if (have > 0) {
                if (fwrite(obuf, 1, have, out) != have) {
                    ret = Z_ERRNO;
                    break;
                }
                produced += (uint32_t)have;
            }
        }
        if (ret == Z_STREAM_END)
            break;
        if (ret != Z_OK)
            break;
        if (zs.avail_in == 0 && left == 0 && ret != Z_STREAM_END) {
            ret = Z_DATA_ERROR;
            break;
        }
    }
    inflateEnd(&zs);
    if (ret != Z_STREAM_END || produced != usize)
        return -1;
    return 0;
}

/* Remove a directory tree (used to roll back a half-installed app). */
static int sb_rmtree(const char *path)
{
    DIR *d = opendir(path);
    struct dirent *e;
    char child[PATH_MAX];

    if (d == NULL) {
        /* Not a directory: try unlinking a file. */
        return unlink(path);
    }
    while ((e = readdir(d)) != NULL) {
        struct stat st;
        if (strcmp(e->d_name, ".") == 0 || strcmp(e->d_name, "..") == 0)
            continue;
        snprintf(child, sizeof(child), "%s/%s", path, e->d_name);
        if (lstat(child, &st) == 0 && S_ISDIR(st.st_mode))
            sb_rmtree(child);
        else
            unlink(child);
    }
    closedir(d);
    return rmdir(path);
}

/* Unzip `zip_path` into `dest_dir` (created if missing). Returns 0 on
 * success, -1 with `err` set on failure; dest_dir is left untouched
 * on the first error only if the caller removes it — see sb_install. */
static int sb_unzip(const char *zip_path, const char *dest_dir,
                    char *err, size_t errsz)
{
    FILE *f = fopen(zip_path, "rb");
    unsigned char hdr[30];
    int entries = 0;

    if (f == NULL) {
        snprintf(err, errsz, "cannot open staged zip: %s", strerror(errno));
        return -1;
    }
    if (sb_mkdir_p(dest_dir) != 0) {
        snprintf(err, errsz, "cannot create %s: %s", dest_dir,
                 strerror(errno));
        fclose(f);
        return -1;
    }
    for (;;) {
        size_t r = fread(hdr, 1, sizeof(hdr), f);
        uint16_t flags, method, nlen, elen;
        uint32_t csize, usize;
        char *name;
        char outpath[PATH_MAX];

        if (r == 0 && feof(f))
            break;                      /* clean end of entries */
        if (r < sizeof(hdr)) {
            snprintf(err, errsz, "truncated zip local header");
            fclose(f);
            return -1;
        }
        if (sb_rd32(hdr) != 0x04034b50u) {
            /* Central directory or trailing junk: stop, entries so
             * far are the archive. Anything else is corruption the
             * sequential walk cannot place — the caller checks that
             * at least one entry landed. */
            break;
        }
        flags = sb_rd16(hdr + 6);
        method = sb_rd16(hdr + 8);
        csize = sb_rd32(hdr + 18);
        usize = sb_rd32(hdr + 22);
        nlen = sb_rd16(hdr + 26);
        elen = sb_rd16(hdr + 28);
        if (flags & 0x08) {
            snprintf(err, errsz,
                     "zip entry uses data descriptors (unsupported)");
            fclose(f);
            return -1;
        }
        if (flags & 0x01) {
            snprintf(err, errsz, "encrypted zip entry (unsupported)");
            fclose(f);
            return -1;
        }
        if (nlen == 0 || nlen >= PATH_MAX) {
            snprintf(err, errsz, "bad zip entry name length");
            fclose(f);
            return -1;
        }
        name = (char *)malloc(nlen + 1);
        if (name == NULL) {
            snprintf(err, errsz, "out of memory");
            fclose(f);
            return -1;
        }
        if (fread(name, 1, nlen, f) != nlen) {
            snprintf(err, errsz, "truncated zip entry name");
            free(name);
            fclose(f);
            return -1;
        }
        name[nlen] = '\0';
        if (elen > 0 && fseek(f, elen, SEEK_CUR) != 0) {
            snprintf(err, errsz, "truncated zip extra field");
            free(name);
            fclose(f);
            return -1;
        }
        if (sb_name_safe(name) != 0) {
            snprintf(err, errsz, "zip entry escapes its directory: %s",
                     name);
            free(name);
            fclose(f);
            return -1;
        }
        snprintf(outpath, sizeof(outpath), "%s/%s", dest_dir, name);
        if (name[nlen - 1] == '/') {
            if (sb_mkdir_p(outpath) != 0) {
                snprintf(err, errsz, "cannot create dir %s: %s", name,
                         strerror(errno));
                free(name);
                fclose(f);
                return -1;
            }
        } else {
            char *slash = strrchr(outpath, '/');
            FILE *out;
            int rc = 0;

            if (slash != NULL) {
                *slash = '\0';
                if (sb_mkdir_p(outpath) != 0) {
                    snprintf(err, errsz, "cannot create dir for %s: %s",
                             name, strerror(errno));
                    free(name);
                    fclose(f);
                    return -1;
                }
                *slash = '/';
            }
            out = fopen(outpath, "wb");
            if (out == NULL) {
                snprintf(err, errsz, "cannot write %s: %s", name,
                         strerror(errno));
                free(name);
                fclose(f);
                return -1;
            }
            if (method == 0)
                rc = sb_copy_n(f, out, csize);
            else if (method == 8)
                rc = sb_inflate_n(f, out, csize, usize);
            else
                rc = -1;
            if (fclose(out) != 0)
                rc = -1;
            if (rc != 0) {
                snprintf(err, errsz,
                         "cannot extract %s (method %u)", name, method);
                free(name);
                fclose(f);
                return -1;
            }
            chmod(outpath, 0644);
            entries++;
        }
        free(name);
    }
    fclose(f);
    if (entries == 0) {
        snprintf(err, errsz, "zip contained no files");
        return -1;
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* Chunked transfers (install / file-put). One active transfer at a    */
/* time — the host sends one command per connection, so this is       */
/* enough, and it keeps the helper stateless between commands.         */
/* ------------------------------------------------------------------ */

typedef enum { XFER_NONE, XFER_INSTALL, XFER_FILE } xfer_kind;

typedef struct {
    xfer_kind kind;
    char name[512];             /* install: Foo.app.zip / file-put: name */
    uint64_t size;              /* total payload bytes */
    uint64_t chunks;
    uint64_t next_seq;
    uint64_t received;
    char stage[PATH_MAX];       /* staged file under SB_STAGE_DIR */
    FILE *f;
    sb_sha256 sha;              /* whole-file sha256 */
} xfer_state;

static xfer_state g_xfer;

/* Start a transfer: stage file under SB_STAGE_DIR/<name>.part */
static int sb_xfer_begin(xfer_kind kind, const char *name, uint64_t size,
                         uint64_t chunks, char *err, size_t errsz)
{
    char stage_dir[PATH_MAX];
    const char *base;

    if (sb_name_safe(name) != 0) {
        snprintf(err, errsz, "unsafe transfer name: %s", name);
        return -1;
    }
    base = sb_basename(name);
    if (*base == '\0') {
        snprintf(err, errsz, "empty transfer name");
        return -1;
    }
    sb_path(stage_dir, sizeof(stage_dir), SB_STAGE_DIR);
    if (sb_mkdir_p(stage_dir) != 0) {
        snprintf(err, errsz, "cannot create staging dir: %s",
                 strerror(errno));
        return -1;
    }
    memset(&g_xfer, 0, sizeof(g_xfer));
    g_xfer.kind = kind;
    snprintf(g_xfer.name, sizeof(g_xfer.name), "%s", base);
    g_xfer.size = size;
    g_xfer.chunks = chunks;
    g_xfer.next_seq = 0;
    g_xfer.received = 0;
    snprintf(g_xfer.stage, sizeof(g_xfer.stage), "%s/%s.part",
             stage_dir, base);
    g_xfer.f = fopen(g_xfer.stage, "wb");
    if (g_xfer.f == NULL) {
        snprintf(err, errsz, "cannot stage upload: %s", strerror(errno));
        return -1;
    }
    sb_sha256_init(&g_xfer.sha);
    return 0;
}

static void sb_xfer_abort(void)
{
    if (g_xfer.f != NULL) {
        fclose(g_xfer.f);
        g_xfer.f = NULL;
    }
    if (g_xfer.stage[0] != '\0')
        unlink(g_xfer.stage);
    memset(&g_xfer, 0, sizeof(g_xfer));
}

/* Finalize a file-put: move the staged file into Media (photos) or
 * Media/Downloads (everything else) and report its whole-file sha256. */
static int sb_file_put_finish(char *ack_extra, size_t acksz,
                              char *err, size_t errsz)
{
    char dest_dir[PATH_MAX], dest[PATH_MAX];
    const char *ext = strrchr(g_xfer.name, '.');
    int is_photo = 0;
    unsigned char digest[32];
    char hex[65];

    if (ext != NULL) {
        is_photo = strcasecmp(ext, ".jpg") == 0 ||
                   strcasecmp(ext, ".jpeg") == 0 ||
                   strcasecmp(ext, ".png") == 0 ||
                   strcasecmp(ext, ".heic") == 0 ||
                   strcasecmp(ext, ".heics") == 0 ||
                   strcasecmp(ext, ".mp4") == 0 ||
                   strcasecmp(ext, ".mov") == 0;
    }
    sb_path(dest_dir, sizeof(dest_dir),
            is_photo ? SB_MEDIA_DIR : SB_DOWNLOADS_DIR);
    if (sb_mkdir_p(dest_dir) != 0) {
        snprintf(err, errsz, "cannot create %s: %s", dest_dir,
                 strerror(errno));
        return -1;
    }
    snprintf(dest, sizeof(dest), "%s/%s", dest_dir, g_xfer.name);
    if (rename(g_xfer.stage, dest) != 0) {
        snprintf(err, errsz, "cannot place %s: %s", g_xfer.name,
                 strerror(errno));
        return -1;
    }
    chmod(dest, 0644);
    sb_sha256_final(&g_xfer.sha, digest);
    sb_sha256_hex(digest, hex);
    snprintf(ack_extra, acksz, ", \"sha256\": \"%s\"", hex);
    sb_log("file-put %s -> %s (%llu bytes, sha256 %s)",
           g_xfer.name, dest, (unsigned long long)g_xfer.received, hex);
    return 0;
}

/* Finalize an install: the staged file must be <Name>.app.zip; unzip
 * into /Applications/<Name>.app, fix the executable bit on the bundle
 * executable, remove the staging file. */
static int sb_install_finish(char *ack_extra, size_t acksz,
                             char *err, size_t errsz)
{
    size_t nlen = strlen(g_xfer.name);
    char appname[512];
    char dest[PATH_MAX];
    char exe[PATH_MAX];
    struct stat st;

    if (nlen < 8 || strcmp(g_xfer.name + nlen - 4, ".zip") != 0) {
        snprintf(err, errsz,
                 "install expects a .zip bundle (got %s)", g_xfer.name);
        return -1;
    }
    snprintf(appname, sizeof(appname), "%.*s",
             (int)(nlen - 4), g_xfer.name);
    if (strlen(appname) < 5 ||
        strcmp(appname + strlen(appname) - 4, ".app") != 0) {
        snprintf(err, errsz,
                 "install expects <Name>.app.zip (got %s)", g_xfer.name);
        return -1;
    }
    {
        char apps_dir[PATH_MAX];
        sb_path(apps_dir, sizeof(apps_dir), SB_APPS_DIR);
        snprintf(dest, sizeof(dest), "%s/%s", apps_dir, appname);
    }
    /* A half-installed bundle must never be left behind: remove any
     * previous copy first, and roll back on any unzip failure. */
    sb_rmtree(dest);
    if (sb_unzip(g_xfer.stage, dest, err, errsz) != 0) {
        sb_rmtree(dest);
        return -1;
    }
    unlink(g_xfer.stage);
    /* The bundle executable (same name as the app) gets +x; everything
     * else stays 0644 from the extractor. */
    snprintf(exe, sizeof(exe), "%s/%.*s", dest,
             (int)(strlen(appname) - 4), appname);
    if (stat(exe, &st) == 0 && S_ISREG(st.st_mode))
        chmod(exe, 0755);
    snprintf(ack_extra, acksz,
             ", \"note\": \"installed; SpringBoard rescan trigger unknown"
             " — respring may be needed before the app appears\"");
    sb_log("install %s -> %s", g_xfer.name, dest);
    return 0;
}

/* Handle one chunk frame of an install / file-put. Sends the progress
 * ack for non-final chunks and the command answer for the last one.
 * Returns 0 when the frame was answered, -1 on transport failure. */
static int sb_handle_chunk(int fd, const char *header,
                           const unsigned char *payload, size_t payload_len)
{
    char name[512];
    char want_hex[65], got_hex[65];
    char err[1024];
    uint64_t seq, chunks, size, total;
    char ack_extra[512];

    if (sb_json_get_u64(header, "seq", &seq) != 0 ||
        sb_json_get_u64(header, "chunks", &chunks) != 0 ||
        sb_json_get_u64(header, "size", &size) != 0) {
        return sb_send_ack(fd, 0, "chunk frame missing seq/chunks/size",
                           NULL);
    }
    if (sb_json_get_string(header, "sha256", want_hex,
                           sizeof(want_hex)) != 0) {
        return sb_send_ack(fd, 0, "chunk frame missing sha256", NULL);
    }
    /* The filename key differs per command: install uses `name`,
     * file-put uses `path` (docs/GUEST-BRIDGE.md). Accept either. */
    if (sb_json_get_string(header, "name", name, sizeof(name)) != 0 &&
        sb_json_get_string(header, "path", name, sizeof(name)) != 0) {
        return sb_send_ack(fd, 0, "chunk frame missing name/path", NULL);
    }
    if (g_xfer.kind == XFER_NONE) {
        xfer_kind kind;
        char cmd[32];

        if (sb_json_get_string(header, "cmd", cmd, sizeof(cmd)) != 0)
            return sb_send_ack(fd, 0, "chunk frame missing cmd", NULL);
        if (strcmp(cmd, "install") == 0)
            kind = XFER_INSTALL;
        else if (strcmp(cmd, "file-put") == 0)
            kind = XFER_FILE;
        else
            return sb_send_ack(fd, 0, "not a transfer command", NULL);
        if (seq != 0 || chunks == 0) {
            return sb_send_ack(fd, 0,
                               "transfer must start at seq 0", NULL);
        }
        if (sb_xfer_begin(kind, name, size, chunks, err, sizeof(err)) != 0) {
            return sb_send_ack(fd, 0, err, NULL);
        }
        sb_log("%s %s: %llu bytes in %llu chunks", cmd, g_xfer.name,
               (unsigned long long)size, (unsigned long long)chunks);
    } else {
        if (seq != g_xfer.next_seq) {
            sb_xfer_abort();
            return sb_send_ack(fd, 0, "chunk out of order", NULL);
        }
        if (strcmp(name, g_xfer.name) != 0) {
            sb_xfer_abort();
            return sb_send_ack(fd, 0, "chunk name changed mid-transfer",
                               NULL);
        }
        if (size != g_xfer.size || chunks != g_xfer.chunks) {
            sb_xfer_abort();
            return sb_send_ack(fd, 0,
                               "chunk size/chunks changed mid-transfer",
                               NULL);
        }
    }
    sb_sha256_buf(payload, payload_len, got_hex);
    if (strcmp(want_hex, got_hex) != 0) {
        sb_log("chunk %llu sha256 mismatch (want %s, got %s)",
               (unsigned long long)seq, want_hex, got_hex);
        sb_xfer_abort();
        return sb_send_ack(fd, 0, "chunk sha256 mismatch", NULL);
    }
    total = g_xfer.received + payload_len;
    if (total > g_xfer.size) {
        sb_xfer_abort();
        return sb_send_ack(fd, 0, "transfer larger than declared size",
                           NULL);
    }
    if (payload_len > 0 &&
        fwrite(payload, 1, payload_len, g_xfer.f) != payload_len) {
        sb_xfer_abort();
        return sb_send_ack(fd, 0, "cannot write staged file", NULL);
    }
    sb_sha256_update(&g_xfer.sha, payload, payload_len);
    g_xfer.received = total;
    g_xfer.next_seq++;
    if (seq + 1 < chunks) {
        char extra[64];
        snprintf(extra, sizeof(extra), ", \"seq\": %llu",
                 (unsigned long long)seq);
        return sb_send_ack(fd, 1, NULL, extra);
    }
    /* Final chunk: the transfer must be exactly complete. */
    if (g_xfer.received != g_xfer.size) {
        sb_xfer_abort();
        return sb_send_ack(fd, 0, "transfer short of declared size", NULL);
    }
    if (fclose(g_xfer.f) != 0) {
        g_xfer.f = NULL;
        sb_xfer_abort();
        return sb_send_ack(fd, 0, "cannot close staged file", NULL);
    }
    g_xfer.f = NULL;
    ack_extra[0] = '\0';
    if (g_xfer.kind == XFER_INSTALL) {
        if (sb_install_finish(ack_extra, sizeof(ack_extra),
                              err, sizeof(err)) != 0) {
            sb_xfer_abort();
            return sb_send_ack(fd, 0, err, NULL);
        }
    } else {
        if (sb_file_put_finish(ack_extra, sizeof(ack_extra),
                               err, sizeof(err)) != 0) {
            sb_xfer_abort();
            return sb_send_ack(fd, 0, err, NULL);
        }
    }
    {
        xfer_kind done = g_xfer.kind;
        memset(&g_xfer, 0, sizeof(g_xfer));
        (void)done;
    }
    return sb_send_ack(fd, 1, NULL, ack_extra);
}

/* ------------------------------------------------------------------ */
/* Dispatch: one frame -> one ack. Returns 0 when the frame was       */
/* answered, -1 on transport failure (caller drops the connection).    */
/* ------------------------------------------------------------------ */

static int sb_dispatch_inner(int fd, char *header,
                             const unsigned char *payload, size_t payload_len)
{
    char cmd[32];
    char err[1024];

    if (sb_json_get_string(header, "cmd", cmd, sizeof(cmd)) != 0) {
        return sb_send_ack(fd, 0, "frame missing cmd", NULL);
    }
    if (strcmp(cmd, "ping") == 0) {
        char extra[64];
        snprintf(extra, sizeof(extra), ", \"version\": \"%s\"", SB_VERSION);
        return sb_send_ack(fd, 1, NULL, extra);
    }
    if (strcmp(cmd, "launch") == 0) {
        char bundle_id[512];
        if (sb_json_get_string(header, "bundle_id", bundle_id,
                               sizeof(bundle_id)) != 0)
            return sb_send_ack(fd, 0, "launch missing bundle_id", NULL);
        if (sb_do_launch(bundle_id, err, sizeof(err)) != 0)
            return sb_send_ack(fd, 0, err, NULL);
        sb_log("launch %s ok", bundle_id);
        return sb_send_ack(fd, 1, NULL, NULL);
    }
    if (strcmp(cmd, "clip-set") == 0) {
        char text[65536];
        if (sb_json_get_string(header, "text", text, sizeof(text)) != 0)
            return sb_send_ack(fd, 0, "clip-set missing text", NULL);
        if (sb_do_clip_set(text, err, sizeof(err)) != 0)
            return sb_send_ack(fd, 0, err, NULL);
        sb_log("clip-set %zu bytes", strlen(text));
        return sb_send_ack(fd, 1, NULL, NULL);
    }
    if (strcmp(cmd, "clip-get") == 0) {
        char text[65536];
        char esc[70000];
        char extra[71000];
        if (sb_do_clip_get(text, sizeof(text), err, sizeof(err)) != 0)
            return sb_send_ack(fd, 0, err, NULL);
        sb_json_escape(text, esc, sizeof(esc));
        snprintf(extra, sizeof(extra), ", \"text\": \"%s\"", esc);
        return sb_send_ack(fd, 1, NULL, extra);
    }
    if (strcmp(cmd, "install") == 0 || strcmp(cmd, "file-put") == 0)
        return sb_handle_chunk(fd, header, payload, payload_len);
    sb_log("unknown cmd: %s", cmd);
    return sb_send_ack(fd, 0, "unknown cmd", NULL);
}

/* Split the frame, dispatch, free the header copy. */
static int sb_dispatch(int fd, unsigned char *body, size_t len)
{
    char *header;
    unsigned char *payload;
    size_t payload_len;
    int rc;

    if (sb_split_frame(body, len, &header, &payload, &payload_len) != 0) {
        sb_log("bad frame: header is not a JSON object");
        return sb_send_ack(fd, 0, "bad frame: header is not JSON", NULL);
    }
    rc = sb_dispatch_inner(fd, header, payload, payload_len);
    free(header);
    return rc;
}

/* Serve frames on one connected fd until EOF or a transport error. */
static void sb_serve(int fd)
{
    for (;;) {
        unsigned char *body = NULL;
        size_t len = 0;

        if (sb_read_frame(fd, &body, &len) != 0) {
            free(body);
            return;
        }
        if (sb_dispatch(fd, body, len) != 0) {
            free(body);
            return;
        }
        free(body);
    }
}

/* ------------------------------------------------------------------ */
/* Channel: the virtio-console port on the device, a TCP loopback      */
/* endpoint in the host test build.                                    */
/* ------------------------------------------------------------------ */

/* Device build only: the host test build uses a TCP endpoint instead. */
#ifndef SB_TEST
static const char *sb_dev_candidates[] = {
    "/dev/org.sweet.bridge",
    "/dev/vtcon0",
    NULL
};

static int sb_open_device(const char *arg)
{
    const char *env = getenv("SWEET_BRIDGE_DEV");
    int fd;

    if (arg != NULL) {
        fd = open(arg, O_RDWR);
        if (fd < 0)
            sb_log("cannot open bridge device %s: %s", arg,
                   strerror(errno));
        return fd;
    }
    if (env != NULL && *env != '\0') {
        fd = open(env, O_RDWR);
        if (fd < 0)
            sb_log("cannot open bridge device %s: %s", env,
                   strerror(errno));
        return fd;
    }
    {
        int i;
        for (i = 0; sb_dev_candidates[i] != NULL; i++) {
            fd = open(sb_dev_candidates[i], O_RDWR);
            if (fd >= 0) {
                sb_log("bridge device: %s", sb_dev_candidates[i]);
                return fd;
            }
        }
    }
    sb_log("no bridge device found (tried org.sweet.bridge, vtcon0;"
           " set SWEET_BRIDGE_DEV to override)");
    return -1;
}
#endif /* !SB_TEST */

#ifdef SB_TEST
/* Host-test listener: TCP loopback only (issue #6). Takes a
 * 'tcp:host:port' endpoint; port 0 lets the OS pick, and the bound
 * port is logged so the caller can find it. */
static int sb_test_listen(const char *endpoint)
{
    int s;
    struct sockaddr_in addr;
    char host[64];
    const char *colon;
    long port;

    if (strncmp(endpoint, "tcp:", 4) != 0) {
        sb_log("bridge endpoint must be tcp:host:port, got %s", endpoint);
        return -1;
    }
    colon = strrchr(endpoint + 4, ':');
    if (colon == NULL || (size_t)(colon - (endpoint + 4)) >= sizeof(host)) {
        sb_log("bridge endpoint must be tcp:host:port, got %s", endpoint);
        return -1;
    }
    memcpy(host, endpoint + 4, (size_t)(colon - (endpoint + 4)));
    host[colon - (endpoint + 4)] = '\0';
    port = strtol(colon + 1, NULL, 10);
    if (port < 0 || port > 65535) {
        sb_log("bridge endpoint must be tcp:host:port, got %s", endpoint);
        return -1;
    }
    s = socket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) {
        sb_log("socket: %s", strerror(errno));
        return -1;
    }
    {
        int one = 1;
        setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    }
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, host, &addr.sin_addr) != 1) {
        sb_log("bad bridge host %s", host);
        close(s);
        return -1;
    }
    if (bind(s, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        sb_log("bind %s: %s", endpoint, strerror(errno));
        close(s);
        return -1;
    }
    if (listen(s, 4) != 0) {
        sb_log("listen: %s", strerror(errno));
        close(s);
        return -1;
    }
    {
        struct sockaddr_in bound;
        socklen_t len = sizeof(bound);
        if (getsockname(s, (struct sockaddr *)&bound, &len) == 0)
            sb_log("listening on tcp:%s:%d", host,
                   ntohs(bound.sin_port));
    }
    return s;
}
#endif

int main(int argc, char **argv)
{
#ifdef SB_TEST
    const char *root = getenv("SWEETBRIDGE_TEST_ROOT");
    const char *endpoint = argc > 1 ? argv[1] : "tcp:127.0.0.1:0";
    int listener;

    if (root != NULL && *root != '\0')
        snprintf(g_root, sizeof(g_root), "%s", root);
    sb_log("host test build: bridge endpoint %s, root %s",
           endpoint, g_root[0] != '\0' ? g_root : "(device paths)");
    listener = sb_test_listen(endpoint);
    if (listener < 0)
        return 1;
    for (;;) {
        int conn = accept(listener, NULL, NULL);
        if (conn < 0) {
            if (errno == EINTR)
                continue;
            sb_log("accept: %s", strerror(errno));
            return 1;
        }
        sb_log("host connected");
        sb_serve(conn);
        close(conn);
        sb_log("host disconnected");
        /* A dropped connection loses at most one command: any partial
         * transfer is rolled back so the next connection starts clean. */
        if (g_xfer.kind != XFER_NONE)
            sb_xfer_abort();
    }
#else
    const char *arg = argc > 1 ? argv[1] : NULL;

    sb_log("sweetbridge version %s starting", SB_VERSION);
    for (;;) {
        int fd = sb_open_device(arg);
        if (fd < 0) {
            sleep(5);
            continue;
        }
        sb_serve(fd);
        close(fd);
        sb_log("channel closed, reopening");
        if (g_xfer.kind != XFER_NONE)
            sb_xfer_abort();
        sleep(1);
    }
#endif
    return 0;
}
