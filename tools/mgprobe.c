/*
 * SWEET guest-side MobileGestalt probe.
 *
 * The iOS root image has no /bin/sh, no launchctl and no plutil, so this is a
 * tiny standalone Mach-O built with the iphoneos SDK and launched directly by
 * a repurposed launchd boot job. It records the gestalt SystemGroup container,
 * the on-disk cache plist, and the processes that are alive while SpringBoard
 * sits in its ~19 minute libMobileGestalt init block. The job is in the
 * user/501 domain, so output goes to mobile's Caches; CI copies it out of the
 * image after the smoke run (`--- mgprobe ---`).
 */
#include <sys/types.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <signal.h>
#include <sys/wait.h>
#include <mach/mach.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <xpc/xpc.h>
#include <dispatch/dispatch.h>
#include <CoreFoundation/CoreFoundation.h>

/* The hijacked job runs in the user/501 domain as mobile, not root: /private/var/log is root-owned. */
#define OUT "/private/var/mobile/Library/Caches/mgprobe.txt"
#define GESTDIR "/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache"
#define GESTPLIST GESTDIR "/Library/Caches/com.apple.MobileGestalt.plist"

static FILE *out;

static void line(const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	vfprintf(out, fmt, ap);
	va_end(ap);
	fputc('\n', out);
	fflush(out);
	/* QEMU is SIGKILLed at the end of the smoke: without fsync the lines are
	 * still dirty in the page cache and the image only shows the first one. */
	fsync(fileno(out));
}

static void dump_tree(const char *path, int depth)
{
	struct stat st;
	char child[PATH_MAX];
	DIR *d;
	struct dirent *e;

	if (depth < 0)
		return;
	if (lstat(path, &st) == -1) {
		line("  ! lstat %s: %s", path, strerror(errno));
		return;
	}
	line("  %c %04o %u %llu %s",
	    S_ISDIR(st.st_mode) ? 'd' : S_ISLNK(st.st_mode) ? 'l' : '-',
	    st.st_mode & 07777, st.st_uid,
	    (unsigned long long)st.st_size, path);
	if (!S_ISDIR(st.st_mode))
		return;
	d = opendir(path);
	if (d == NULL) {
		line("  ! opendir %s: %s", path, strerror(errno));
		return;
	}
	while ((e = readdir(d)) != NULL) {
		if (strcmp(e->d_name, ".") == 0 || strcmp(e->d_name, "..") == 0)
			continue;
		snprintf(child, sizeof(child), "%s/%s", path, e->d_name);
		dump_tree(child, depth - 1);
	}
	closedir(d);
}

static void dump_file(const char *path)
{
	unsigned char buf[4096];
	size_t n, total = 0;
	FILE *f = fopen(path, "rb");

	if (f == NULL) {
		line("  MISSING %s (%s)", path, strerror(errno));
		return;
	}
	line("  FILE %s", path);
	while (total < 65536 && (n = fread(buf, 1, sizeof(buf), f)) > 0) {
		fwrite(buf, 1, n, out);
		total += n;
	}
	fputc('\n', out);
	fclose(f);
}

static int want_proc(const char *name)
{
	return strcasestr(name, "gestalt") != NULL ||
	       strcasestr(name, "containermanagerd") != NULL ||
	       strcasestr(name, "SpringBoard") != NULL;
}

/* A hung key ends the iteration loop (the fsynced lines show where).
 * Neither fork nor posix_spawn can be used to isolate a call: fork
 * children hang before their first line (run 46021587214) because the
 * child inherits broken Mach port state, and posix_spawn children from a
 * non-launchd process never reach main() at all (run 46100392739) - our
 * port's third-party posix_spawn path does not work yet. */
static const char *mg_keys[];
#define N_MG_KEYS 12
static void try_mg(int i);

static void dump_images(void)
{
	uint32_t n = _dyld_image_count();
	uint32_t i;

	for (i = 0; i < n; i++) {
		const char *name = _dyld_get_image_name(i);
		if (name != NULL && (strstr(name, "MobileGestalt") != NULL ||
		    strstr(name, "libsystem_kernel") != NULL ||
		    strstr(name, "libxpc") != NULL))
			line("  img %u %s hdr %p slide 0x%llx", i, name,
			     _dyld_get_image_header(i),
			     (unsigned long long)_dyld_get_image_vmaddr_slide(i));
	}
	line("  images total %u", n);
}
static const char *mg_keys[] = {
	/* Most informative first: the IconServices/-[ISDefaults init] keys,
	 * then the basics, then the helper-backed ones.  The parent calls keys
	 * sequentially and the fsynced log shows exactly where it stops
	 * (fork AND posix_spawn children both hang before their first line,
	 * so in-parent calls are the only working probe). */
	"ArtworkDevice1ProductDescription",
	"ArtworkDevice2ProductDescription",
	"DeviceColor",
	"UserAssignedDeviceName",
	"ModelNumber",
	"ProductType",
	"HardwareModel",
	"MainScreenScale",
	"MainScreenWidth",
	"MainScreenHeight",
	"SerialNumber",
	"UniqueDeviceID",
};

static void try_mg(int i)
{
	static CFStringRef (*mg)(CFStringRef, Boolean *);
	static int tried;
	const char *key = mg_keys[i % (sizeof(mg_keys) / sizeof(mg_keys[0]))];
	CFStringRef val;
	char buf[256];

	if (!tried) {
		void *h = dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_NOW);
		tried = 1;
		if (h == NULL) {
			line("  dlopen libMobileGestalt: %s", dlerror());
			return;
		}
		*(void **)&mg = dlsym(h, "MGCopyAnswer");
		line("  dlopen ok, MGCopyAnswer=%p", (void *)mg);
		if (mg == NULL)
			return;
	}
	if (mg == NULL)
		return;
	line("  MGCopyAnswer(%s) calling...", key);
	CFStringRef k = CFStringCreateWithCString(NULL, key, kCFStringEncodingUTF8);
	val = mg(k, NULL);
	if (val == NULL) {
		line("  MGCopyAnswer(%s) -> NULL", key);
	} else if (CFStringGetCString(val, buf, sizeof(buf), kCFStringEncodingUTF8)) {
		line("  MGCopyAnswer(%s) -> %s", key, buf);
	} else {
		line("  MGCopyAnswer(%s) -> <non-string %p>", key, (void *)val);
	}
	CFRelease(k);
}

static void list_procs(void)
{
	int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
	struct kinfo_proc *p;
	size_t size = 0;
	size_t i, count;

	if (sysctl(mib, 4, NULL, &size, NULL, 0) != 0 || size == 0) {
		line("  ! sysctl KERN_PROC_ALL: %s", strerror(errno));
		return;
	}
	p = malloc(size);
	if (p == NULL)
		return;
	if (sysctl(mib, 4, p, &size, NULL, 0) != 0) {
		line("  ! sysctl KERN_PROC_ALL read: %s", strerror(errno));
		free(p);
		return;
	}
	count = size / sizeof(*p);
	for (i = 0; i < count; i++) {
		const char *name = p[i].kp_proc.p_comm;
		if (want_proc(name))
			line("  pid %d %s state %d", (int)p[i].kp_proc.p_pid,
			     name, (int)p[i].kp_proc.p_stat);
	}
	free(p);
}

/* Talk to the helper directly, bypassing libMobileGestalt: connect to its
 * advertised Mach service, send a dictionary and wait 15 s for ANY event.  A
 * reply, an XPC error or an invalidation all prove delivery; silence while the
 * helper idles in its run loop means the port/check-in path is broken. */
extern kern_return_t bootstrap_look_up(mach_port_t, const char *, mach_port_t *);

static void probe_helper_xpc(void)
{
	__block int done = 0;
	__block const char *what = "none";
	/* xpc_connection_create_mach_service is marked unavailable on iOS;
	 * xpc_connection_create resolves the same bootstrap name and is. */
	xpc_connection_t c = xpc_connection_create(
	    "com.apple.mobilegestalt.xpc", NULL);
	xpc_object_t msg;
	int i;

	if (c == NULL) {
		line("  ! xpc_connection_create_mach_service -> NULL");
		return;
	}
	xpc_connection_set_event_handler(c, ^(xpc_object_t event) {
		if (event != NULL && xpc_get_type(event) == XPC_TYPE_ERROR) {
			const char *d = xpc_dictionary_get_string(event,
			    XPC_ERROR_KEY_DESCRIPTION);
			what = d != NULL ? d : "XPC_TYPE_ERROR";
		} else if (event != NULL && xpc_get_type(event) == XPC_TYPE_DICTIONARY) {
			what = "dictionary reply";
		} else {
			what = "other event";
		}
		done = 1;
	});
	xpc_connection_resume(c);
	line("  xpc connection to com.apple.mobilegestalt.xpc created, sending...");
	msg = xpc_dictionary_create(NULL, NULL, 0);
	xpc_dictionary_set_int64(msg, "SWEETProbe", 1);
	xpc_connection_send_message(c, msg);
	xpc_release(msg);
	for (i = 0; i < 15 && !done; i++)
		sleep(1);
	if (done)
		line("  xpc: got event (%s)", what);
	else
		line("  xpc: NO EVENT after 15 s - the helper never saw the message");
	xpc_connection_cancel(c);

	/* Control: is the probe method itself sound?  cfprefsd is a demand-
	 * started LaunchDaemon XPC service that SpringBoard talks to all the
	 * time, so a live reply here proves the test works and isolates what
	 * is special about the gestalt service. */
	{
		mach_port_t bp2 = 0, p2 = MACH_PORT_NULL;
		kern_return_t kr2;
		task_get_bootstrap_port(mach_task_self(), &bp2);
		kr2 = bootstrap_look_up(bp2, "com.apple.cfprefsd.xpc.daemon", &p2);
		line("  control look_up(cfprefsd.xpc.daemon) -> 0x%x port=0x%x",
		    kr2, p2);
	}
	done = 0;
	what = "none";
	{
		xpc_connection_t c2 = xpc_connection_create(
		    "com.apple.cfprefsd.xpc.daemon", NULL);
		xpc_connection_set_event_handler(c2, ^(xpc_object_t event) {
			if (event != NULL && xpc_get_type(event) == XPC_TYPE_ERROR) {
				const char *d = xpc_dictionary_get_string(event,
				    XPC_ERROR_KEY_DESCRIPTION);
				what = d != NULL ? d : "XPC_TYPE_ERROR";
			} else {
				what = "live reply/event";
			}
			done = 1;
		});
		xpc_connection_resume(c2);
		{
			xpc_object_t m2 = xpc_dictionary_create(NULL, NULL, 0);
			xpc_dictionary_set_int64(m2, "SWEETProbe", 1);
			xpc_connection_send_message(c2, m2);
			xpc_release(m2);
		}
		for (i = 0; i < 15 && !done; i++)
			sleep(1);
		line("  control xpc(cfprefsd.xpc.daemon): %s",
		    done ? what : "NO EVENT after 15 s");
		xpc_connection_cancel(c2);
	}
}

/* Is the service port claimed?  bootstrap_check_in succeeds only if launchd
 * still holds an unclaimed receive right for the name (i.e. the helper never
 * took it).  BOOTSTRAP_SERVICE_ACTIVE means someone (launchd or the helper)
 * already holds it.  Together with the xpc 'Connection invalid' result this
 * tells us whether the check-in ever happened. */
extern kern_return_t bootstrap_check_in(mach_port_t, const char *,
    mach_port_t *);
extern kern_return_t bootstrap_look_up(mach_port_t, const char *,
    mach_port_t *);
#define BOOTSTRAP_SERVICE_ACTIVE 1103
#define BOOTSTRAP_SUCCESS 0

static void probe_checkin(void)
{
	mach_port_t bp = 0, port = MACH_PORT_NULL;
	kern_return_t kr;
	char *argvbuf;
	size_t sz = 4096;

	kr = task_get_bootstrap_port(mach_task_self(), &bp);
	line("  own bootstrap port: kr=0x%x port=0x%x", kr, bp);
	kr = bootstrap_look_up(bp, "com.apple.mobilegestalt.xpc", &port);
	line("  bootstrap_look_up(gestalt) -> 0x%x port=0x%x", kr, port);
	port = MACH_PORT_NULL;
	kr = bootstrap_check_in(bp, "com.apple.mobilegestalt.xpc", &port);
	line("  bootstrap_check_in(gestalt) -> 0x%x%s port=0x%x", kr,
	    kr == BOOTSTRAP_SERVICE_ACTIVE ? " (SERVICE_ACTIVE)" : "", port);

	/* The helper's argv/env, if our credentials allow it. */
	argvbuf = malloc(sz);
	if (argvbuf != NULL) {
		int mib[4] = { CTL_KERN, KERN_PROCARGS2, 96, 0 };
		char *str;
		if (sysctl(mib, 3, argvbuf, &sz, NULL, 0) == 0) {
			line("  procargs(96):");
			str = argvbuf;
			line("    argc=%d", *(int *)str);
			str += sizeof(int);
			while (str < argvbuf + sz && *str) {
				line("    argv: %s", str);
				str += strlen(str) + 1;
			}
			while (str < argvbuf + sz && *str == 0)
				str++;
			while (str < argvbuf + sz) {
				if (*str == 0)
					break;
				line("    env: %s", str);
				str += strlen(str) + 1;
			}
		} else {
			line("  procargs(96): %s", strerror(errno));
		}
		free(argvbuf);
	}
}

int main(int argc, char **argv)
{
	char stamp[64];
	time_t now;
	int i;

	out = fopen(OUT, argc > 1 ? "a" : "w");
	if (out == NULL) {
		fprintf(stderr, "mgprobe: cannot open %s: %s\n", OUT, strerror(errno));
		return 1;
	}
	if (argc > 1 && strcmp(argv[1], "--system") == 0) {
		/* Root/system-domain variant: launched from a hijacked job with
		 * no UserName, so its bootstrap namespace is the system one.
		 * Compare what THIS namespace can see against the mobile-domain
		 * probe (which cannot even see cfprefsd). */
		out = fopen("/private/var/log/mgprobe-root.txt", "w");
		if (out == NULL) {
			fprintf(stderr, "mgprobe: cannot open root log\n");
			return 1;
		}
		line("mgprobe --system start");
		line("$ dyld images:");
		dump_images();
		line("$ direct xpc to MobileGestaltHelper:");
		probe_helper_xpc();
		line("$ bootstrap check-in test:");
		probe_checkin();
		line("mgprobe --system done");
		fclose(out);
		return 0;
	}
	if (argc > 1) {
		/* Spawned child: one MGCopyAnswer call in a pristine process,
		 * exactly like SpringBoard's first contact. */
		try_mg(atoi(argv[1]));
		fclose(out);
		return 0;
	}
	line("mgprobe start (compiled helper)");
	line("$ dyld images:");
	dump_images();
	line("$ direct xpc to MobileGestaltHelper:");
	probe_helper_xpc();
	line("$ bootstrap check-in test:");
	probe_checkin();
	sleep(240);
	for (i = 0; i < 12; i++) {
		now = time(NULL);
		strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", gmtime(&now));
		line("--- iteration %d %s", i, stamp);

		line("$ SystemGroup:");
		dump_tree("/private/var/containers/Shared/SystemGroup", 3);
		line("$ gestalt container:");
		dump_tree(GESTDIR, 4);
		line("$ gestalt cache:");
		dump_file(GESTPLIST);
		line("$ interesting processes:");
		list_procs();
		line("$ MGCopyAnswer test %d:", i);
		try_mg(i);
		line("$ client gestalt plist:");
		dump_file("/private/var/preferences/com.apple.MobileGestalt.plist");
		line("$ Bundle dirs:");
		dump_tree("/private/var/containers/Bundle/Application", 2);
		line("");
		fflush(out);
		sleep(60);
	}
	line("mgprobe done");
	fclose(out);
	return 0;
}
