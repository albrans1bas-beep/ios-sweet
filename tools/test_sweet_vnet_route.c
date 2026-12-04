/* Run on a Darwin host with the XNU net/route.h include path. */
#include <arpa/inet.h>
#include <errno.h>
#include <net/if.h>
#include <net/route.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

#define if_nametoindex(name) 7
#define setsockopt(fd, level, key, val, len) ((void)(val), 0)
static int scenario;
static ssize_t stub_write(int fd, const void *p, size_t n) {
  const struct rt_msghdr *h = p;
  if (h->rtm_type == RTM_ADD) {
    errno = EEXIST;
    return -1;
  }
  return scenario == 3 ? -1 : (ssize_t)n;
}
static ssize_t stub_read(int fd, void *p, size_t n) {
  struct rt_msghdr *h = p;
  struct sockaddr_in *a = (void *)(h + 1);
  memset(p, 0, n);
  h->rtm_version = RTM_VERSION;
  h->rtm_type = h->rtm_seq = RTM_GET;
  h->rtm_pid = getpid();
  h->rtm_index = scenario == 2 ? 8 : 7;
  h->rtm_flags = RTF_GATEWAY;
  h->rtm_addrs = RTA_DST | RTA_GATEWAY;
  h->rtm_errno = scenario == 4 ? 3 : 0;
  a[0].sin_len = a[1].sin_len = sizeof(*a);
  a[0].sin_family = a[1].sin_family = AF_INET;
  a[1].sin_addr.s_addr = inet_addr(scenario == 1 ? "10.0.2.20" : "10.0.2.2");
  return h->rtm_msglen = sizeof(*h) + 2 * sizeof(*a);
}
#define read stub_read
#define write stub_write
#define main guest_main
#include "sweet-vnet-up.c"
#undef main

int main(void) {
  for (scenario = 0; scenario < 5; ++scenario) {
    if (existing_route_matches(-1) != (scenario == 0))
      return 1;
  }
  return 0;
}
