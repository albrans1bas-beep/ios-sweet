/* SWEET virtio-net bring-up helper (W2, issue #5).
 *
 * The staged iOS image ships no ifconfig/route, and configd does not
 * configure a raw KPI ifnet on its own. This small root daemon sets the
 * interface the kernel driver (bsd/dev/sweet_vnet.c, boot arg
 * sweetnet=1) attaches:
 *
 *      vnet0 inet 10.0.2.15 netmask 255.255.255.0 up
 *      default route via 10.0.2.2
 *
 * It talks to the kernel directly with SIOCAIFADDR / SIOCSIFFLAGS /
 * a PF_ROUTE socket, so it needs no userland tools. QEMU's user-mode NAT is
 * static (10.0.2.15/24, gateway 10.0.2.2, DNS 10.0.2.3), which is why
 * a fixed address is correct here; there is no DHCP client in the image.
 *
 * Success is reported only when the address is verifiably set and the
 * route was added (or was verified after EEXIST). Any other failure prints
 * a diagnostic and exits 1, so a guest that cannot configure its link
 * never reports a working gateway (issue #98's rule).
 *
 * Output goes to /dev/console when available, so the ring dump carries
 * "SWEET VNET:" lines the acceptance test can read. Built by xnu.yml
 * with the iOS SDK and installed by sweet-root-tweaks.py.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <net/if.h>
#include <net/route.h>
#include <netinet/in.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/time.h>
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

/* Both requests describe the IPv4 default prefix. Darwin routing sockets
 * report ADD errors synchronously from write(). GET returns the route's
 * interface index in the header, followed by the requested sockaddrs. */
static int
default_route(int fd, int type)
{
	struct {
		struct rt_msghdr hdr;
		struct sockaddr_in dst, gateway, mask;
	} msg = {0};
	msg.hdr.rtm_version = RTM_VERSION;
	msg.hdr.rtm_type = type;
	msg.hdr.rtm_seq = type;
	msg.hdr.rtm_flags = RTF_UP | RTF_GATEWAY;
	msg.hdr.rtm_addrs = RTA_DST | RTA_GATEWAY | RTA_NETMASK;
	msg.dst.sin_len = sizeof(msg.dst);
	msg.dst.sin_family = AF_INET;
	msg.mask = msg.gateway = msg.dst;
	msg.gateway.sin_addr.s_addr = inet_addr("10.0.2.2");
	if (type == RTM_GET) {
		msg.hdr.rtm_addrs = RTA_DST | RTA_NETMASK;
		msg.gateway = msg.mask;
	}
	msg.hdr.rtm_msglen = sizeof(msg.hdr) +
	    (type == RTM_GET ? 2 : 3) * sizeof(msg.dst);
	return write(fd, &msg, msg.hdr.rtm_msglen) == msg.hdr.rtm_msglen ? 0 : -1;
}

static int
existing_route_matches(int fd)
{
	struct timeval timeout = { 2, 0 };
	unsigned int index = if_nametoindex("vnet0");
	if (!index || setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) ||
	    default_route(fd, RTM_GET))
		return 0;

	for (;;) {
		struct {
			struct rt_msghdr hdr;
			unsigned char addresses[2048];
		} reply;
		ssize_t size = read(fd, &reply, sizeof(reply));
		if (size < (ssize_t)sizeof(reply.hdr))
			return 0;
		if (reply.hdr.rtm_pid != getpid() || reply.hdr.rtm_seq != RTM_GET ||
		    reply.hdr.rtm_type != RTM_GET)
			continue;
		/* DST and GATEWAY are the first two entries in RTAX order. */
		struct sockaddr_in dst, gateway;
		if (reply.hdr.rtm_version != RTM_VERSION || reply.hdr.rtm_errno ||
		    reply.hdr.rtm_msglen != size || reply.hdr.rtm_index != index ||
		    (reply.hdr.rtm_flags & (RTF_GATEWAY | RTF_HOST)) != RTF_GATEWAY ||
		    (reply.hdr.rtm_addrs & (RTA_DST | RTA_GATEWAY)) != (RTA_DST | RTA_GATEWAY) ||
		    size < (ssize_t)(sizeof(reply.hdr) + sizeof(dst) + sizeof(gateway)))
			return 0;
		memcpy(&dst, reply.addresses, sizeof(dst));
		memcpy(&gateway, reply.addresses + sizeof(dst), sizeof(gateway));
		return dst.sin_len == sizeof(dst) && dst.sin_family == AF_INET &&
		    dst.sin_addr.s_addr == INADDR_ANY && gateway.sin_len == sizeof(gateway) &&
		    gateway.sin_family == AF_INET && gateway.sin_addr.s_addr == inet_addr("10.0.2.2");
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

	/* Default route via the slirp gateway. */
	close(s);
	s = socket(PF_ROUTE, SOCK_RAW, AF_INET);
	if (s < 0) {
		perror("SWEET VNET: route socket");
		return 1;
	}
	if (default_route(s, RTM_ADD) && (errno != EEXIST || !existing_route_matches(s))) {
		fprintf(stderr, "SWEET VNET: cannot confirm default via 10.0.2.2 on vnet0\n");
		close(s);
		return 1;
	}

	printf("SWEET VNET: configured vnet0 10.0.2.15/24 gw 10.0.2.2\n");
	close(s);
	return 0;
}
