/* SWEET virtio-net bring-up helper (W2, issue #5).
 *
 * The staged iOS image ships no ifconfig/route, and configd does not
 * configure a raw KPI ifnet on its own. This small root daemon sets the
 * address of the interface the kernel driver (bsd/dev/sweet_vnet.c,
 * boot arg sweetnet=1) attaches:
 *
 *      vnet0 inet 10.0.2.15 netmask 255.255.255.0 up
 *
 * It talks to the kernel with SIOCAIFADDR / SIOCSIFFLAGS / SIOCGIFADDR,
 * so it needs no userland tools. QEMU's user-mode NAT is static
 * (10.0.2.15/24, gateway 10.0.2.2, DNS 10.0.2.3), which is why a fixed
 * address is correct here; there is no DHCP client in the image.
 *
 * The default route is NOT installed here: the iOS SDK ships no
 * <net/route.h>, so SIOCADDRT cannot be declared against it. 10.0.2.2
 * and 10.0.2.3 are on-link in 10.0.2.0/24, so DNS and the gateway work
 * with only this address; a public-IP fetch needs the route, which is
 * the next step (kernel-side or a vendored rtentry ABI).
 *
 * Success is reported only when the address is verifiably set; any
 * other failure prints a diagnostic and exits 1, so a guest that cannot
 * configure its link never reports a working address (issue #98's rule).
 *
 * Output goes to /dev/console when available, so the ring dump carries
 * "SWEET VNET:" lines the acceptance test can read. Built by xnu.yml
 * with the iOS SDK and installed by sweet-root-tweaks.py.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <net/if.h>
#include <netinet/in.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

static void
console_output(void)
{
	if (freopen("/dev/console", "w", stdout) == NULL) {
		freopen("/dev/null", "w", stdout);
	}
	if (freopen("/dev/console", "w", stderr) == NULL) {
		freopen("/dev/null", "w", stderr);
	}
}

int
main(void)
{
	int s;
	struct ifaliasreq ifra;
	struct ifreq ifr;
	struct sockaddr_in *sin;
	char current[INET_ADDRSTRLEN] = "";

	console_output();

	s = socket(AF_INET, SOCK_DGRAM, 0);
	if (s < 0) {
		printf("SWEET VNET: socket failed: %s\n", strerror(errno));
		return 1;
	}

	/* Address: SIOCAIFADDR wants the address, mask and broadcast. */
	memset(&ifra, 0, sizeof(ifra));
	strncpy(ifra.ifra_name, "vnet0", IFNAMSIZ - 1);
	sin = (struct sockaddr_in *)&ifra.ifra_addr;
	sin->sin_len = sizeof(*sin);
	sin->sin_family = AF_INET;
	inet_pton(AF_INET, "10.0.2.15", &sin->sin_addr);
	sin = (struct sockaddr_in *)&ifra.ifra_mask;
	sin->sin_len = sizeof(*sin);
	sin->sin_family = AF_INET;
	inet_pton(AF_INET, "255.255.255.0", &sin->sin_addr);
	sin = (struct sockaddr_in *)&ifra.ifra_broadaddr;
	sin->sin_len = sizeof(*sin);
	sin->sin_family = AF_INET;
	inet_pton(AF_INET, "10.0.2.255", &sin->sin_addr);

	if (ioctl(s, SIOCAIFADDR, &ifra) != 0 && errno != EEXIST) {
		printf("SWEET VNET: SIOCAIFADDR vnet0 10.0.2.15 failed: %s\n",
		    strerror(errno));
		close(s);
		return 1;
	}

	/* Interface up. */
	memset(&ifr, 0, sizeof(ifr));
	strncpy(ifr.ifr_name, "vnet0", IFNAMSIZ - 1);
	if (ioctl(s, SIOCGIFFLAGS, &ifr) != 0) {
		printf("SWEET VNET: SIOCGIFFLAGS vnet0 failed: %s\n",
		    strerror(errno));
		close(s);
		return 1;
	}
	ifr.ifr_flags |= IFF_UP;
	if (ioctl(s, SIOCSIFFLAGS, &ifr) != 0) {
		printf("SWEET VNET: SIOCSIFFLAGS vnet0 up failed: %s\n",
		    strerror(errno));
		close(s);
		return 1;
	}

	/* Verify the address really is there before claiming success. */
	memset(&ifr, 0, sizeof(ifr));
	strncpy(ifr.ifr_name, "vnet0", IFNAMSIZ - 1);
	if (ioctl(s, SIOCGIFADDR, &ifr) != 0) {
		printf("SWEET VNET: SIOCGIFADDR vnet0 failed: %s\n",
		    strerror(errno));
		close(s);
		return 1;
	}
	sin = (struct sockaddr_in *)&ifr.ifr_addr;
	inet_ntop(AF_INET, &sin->sin_addr, current, sizeof(current));
	if (strcmp(current, "10.0.2.15") != 0) {
		printf("SWEET VNET: vnet0 address is %s, expected 10.0.2.15\n",
		    current);
		close(s);
		return 1;
	}

	printf("SWEET VNET: configured vnet0 10.0.2.15/24 (default route pending)\n");
	close(s);
	return 0;
}
