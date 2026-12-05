/* Host-side KPI fixture for the diagnostic extracted from patch 0098. */
#include <assert.h>
#include <errno.h>
#include <stdio.h>

#define AF_INET 2
#define ntohl(x) (x) /* Fixture addresses are already in host order. */
typedef unsigned int ifnet_t;
struct sockaddr_in { struct { unsigned int s_addr; } sin_addr; };
typedef struct test_ifaddr {
	struct sockaddr_in *ifa_addr;
	struct sockaddr_in *ifa_netmask;
} *ifaddr_t;

static struct sockaddr_in first = {{0x0a00020f}}, second = {{0x0a000210}};
static struct sockaddr_in mask = {{0xffffff00}};
static ifaddr_t list[3];
static unsigned int frees;

static unsigned int
ifnet_index(ifnet_t ifp)
{
	return ifp;
}

static int
ifnet_get_address_list_family(ifnet_t ifp, ifaddr_t **out, int family)
{
	assert(family == AF_INET);
	if (ifp == 3) {
		*out = NULL;
		return ENXIO;
	}
	*out = list;
	return 0;
}

static void
ifnet_free_address_list(ifaddr_t *out)
{
	assert(out == list);
	frees++;
}

#include "vnet_diagnostic.inc"

int
main(void)
{
	struct test_ifaddr a = {&first, &mask}, b = {&second, NULL};
	list[0] = &a;
	list[1] = &b;
	vnet_log_inet_addresses(1);
	assert(frees == 1);
	list[0] = NULL;
	vnet_log_inet_addresses(2);
	assert(frees == 2);
	vnet_log_inet_addresses(3);
	assert(frees == 2);
	return 0;
}
