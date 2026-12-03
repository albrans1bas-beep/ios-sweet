#!/usr/bin/env python3
"""Tests for tools/sweet-usbnet.sh (W2, PLAN-V2 section 6).

sweet-usbnet.sh is the host side of the phone's USB Ethernet
(kernel sweetusb=2, patches 0075-0077): it waits for the phone's
CDC-ECM interface (host MAC 02:00:5e:77:ee:01), gives it
192.168.7.1/24 (the phone is 192.168.7.2), then prints the live
kernel console the phone streams to UDP port 5140, appending it
to LOGFILE when one is given. Until now it had no committed suite
at all: it only ever ran on the author's Linux host against a real
phone. These checks pin the rules that matter:

  * the wait: `ip -o link` is polled until the phone MAC appears
    (a late interface costs one `sleep 1` per poll), and an
    interface that is already there costs no sleep at all. The
    sleep is observed through a `sleep` shell function the test
    launcher installs before sourcing the tool: a function wins
    over PATH lookup, so the shim is seen even on Windows, where
    Git's real sleep.exe beats a fake `sleep` binary (MSYS2
    prepends /usr/bin to PATH). The wait is proven by that log
    alone - exactly two `sleep 1` calls - never by wall time:
    slow polling can take over a second with no retry sleep at
    all, and wall time would let a removed sleep pass (#13);
  * the ifname: taken from the matching `ip -o link` line, with a
    trailing `@if2` suffix cut off, and other interfaces in the
    output (or an uppercase MAC) do not confuse it;
  * the bring-up: `nmcli dev set <ifname> managed no` first (a
    failing nmcli is tolerated), then `sudo ip addr replace
    192.168.7.1/24 dev <ifname>` and `sudo ip link set <ifname>
    up`, in that order;
  * the report: stderr names the phone MAC while waiting and the
    ifname, both addresses and udp/5140 once the link is up;
  * the log stream: `nc -ukl 5140` feeds stdout, and with a
    LOGFILE its lines are appended (old content kept) while still
    reaching stdout; a log file that cannot be written fails
    loudly instead of silently dropping the log.

Run: python3 tools/test_sweet_usbnet.py
Exit status is 0 when every check passes. No guest, no phone, no
real network: fake `ip` / `nmcli` / `sudo` / `nc` on PATH, a
`sleep` shell function installed by the test launcher, real
`grep` / `awk` / `cut` / `tee` only. The tool itself is
Linux-only (`ip`, `nmcli`, `sudo`), so this suite runs in
host-tools.yml on ubuntu-latest, not in the Windows workflow.
It also passes under the Windows sweep: the launcher shim is a
shell function, so it wins over /usr/bin/sleep.exe under Git
Bash too (see check 1).
"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
import time

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, 'sweet-usbnet.sh')

MAC = '02:00:5e:77:ee:01'
PHONE_LINE = ('3: enp0s20u1: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 '
              'qdisc fq_codel state UP mode DEFAULT group default qlen 1000'
              '\\    link/ether 02:00:5e:77:ee:01 brd ff:ff:ff:ff:ff:ff')
OTHER_LINE = ('2: wlan0: <BROADCAST,MULTICAST> mtu 1500 qdisc noop '
              'state DOWN mode DEFAULT group default qlen 1000'
              '\\    link/ether aa:bb:cc:dd:ee:ff brd ff:ff:ff:ff:ff:ff')
NC_LINES = ('<6>[    0.000000] SWEET: kernel booted\n'
            '<6>[    0.000001] SWEET: launchd is up\n')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}'
          + (f'  [{detail}]' if detail else ''))


FAKE_IP = '''\
#!/usr/bin/env python3
"""Fake `ip`: answers `ip -o link` with the phone interface only
after FAKE_IP_APPEAR_AFTER calls, and logs every invocation."""
import os
import sys
import time

delay = float(os.environ.get('FAKE_IP_DELAY') or 0)
if delay:
    time.sleep(delay)
log = os.environ.get('FAKE_IP_LOG')
if log:
    with open(log, 'a') as f:
        f.write(repr(sys.argv[1:]) + '\\n')
if sys.argv[1:] == ['-o', 'link']:
    count_path = os.environ.get('FAKE_IP_COUNT')
    n = 0
    if count_path and os.path.exists(count_path):
        n = int(open(count_path).read().strip() or 0)
    n += 1
    if count_path:
        with open(count_path, 'w') as f:
            f.write(str(n))
    other = os.environ.get('FAKE_IP_OTHER', '')
    if other:
        print(other)
    if n > int(os.environ.get('FAKE_IP_APPEAR_AFTER', '0')):
        print(os.environ.get('FAKE_IP_LINE', ''))
sys.exit(0)
'''

FAKE_SLEEP = '''\
#!/usr/bin/env python3
"""Fake `sleep`: logs argv, returns at once."""
import os
import sys

log = os.environ.get('FAKE_SLEEP_LOG')
if log:
    with open(log, 'a') as f:
        f.write(repr(sys.argv[1:]) + '\\n')
sys.exit(0)
'''


def _sh_quote(path):
    """Single-quote a path for a POSIX shell script."""
    return "'" + path.replace("'", "'\\''") + "'"


def _wait_proven(calls):
    """The wait is proven only by the sleep-shim log: exactly two
    `sleep 1` calls between the polls. Wall time is not proof:
    slow subprocess startup or slow `ip` polling can take over a
    second with no retry sleep at all, and would let a removed
    sleep pass (#13)."""
    return calls['sleep'] == [['1'], ['1']]


class FakeNet:
    """A fake host network: bin/ holds ip, nmcli, sudo, nc, sleep."""

    def __init__(self, tmp, appear_after=0, line=PHONE_LINE,
                 other=OTHER_LINE, nmcli_exit=0, nc_lines=NC_LINES,
                 tool=None, ip_delay=0):
        self.tmp = tmp
        self.bindir = os.path.join(tmp, 'bin')
        os.makedirs(self.bindir)
        self.ip_log = os.path.join(tmp, 'ip.log')
        self.ip_count = os.path.join(tmp, 'ip.count')
        self.nmcli_log = os.path.join(tmp, 'nmcli.log')
        self.sudo_log = os.path.join(tmp, 'sudo.log')
        self.nc_log = os.path.join(tmp, 'nc.log')
        self.sleep_log = os.path.join(tmp, 'sleep.log')
        self._write('ip', FAKE_IP)
        self._write('sleep', FAKE_SLEEP)
        # nmcli / sudo / nc get per-run wrappers from run(), which
        # hard-code each command's own log file and stdout.
        self.env = dict(os.environ)
        self.env['PATH'] = (self.bindir + os.pathsep
                            + os.environ.get('PATH', ''))
        self.env['FAKE_IP_LOG'] = self.ip_log
        self.env['FAKE_IP_COUNT'] = self.ip_count
        self.env['FAKE_IP_APPEAR_AFTER'] = str(appear_after)
        self.env['FAKE_IP_LINE'] = line
        self.env['FAKE_IP_OTHER'] = other
        self.env['FAKE_SLEEP_LOG'] = self.sleep_log
        self.env['FAKE_IP_DELAY'] = str(ip_delay)
        self.tool = tool or TOOL
        # Launcher: install a `sleep` shell function that logs its
        # arguments, then source the tool so the function is in
        # scope. A function wins over PATH lookup, so this shim is
        # observed even under Git Bash on Windows, where MSYS2
        # prepends /usr/bin and the real sleep.exe beats a fake
        # `sleep` binary on PATH. The shim logs and returns at
        # once: the wait is proven by the log, not by wall time
        # (#13). The tool is sourced, not executed, so the
        # function stays visible to it.
        self.launcher = os.path.join(tmp, 'launcher.sh')
        with open(self.launcher, 'w') as f:
            f.write('#!/bin/sh\n'
                    'sleep() { printf "[\'%s\']\\n" "$*" >> '
                    + _sh_quote(self.sleep_log) + '; }\n'
                    '. ' + _sh_quote(self.tool) + ' "$@"\n')
        self.nmcli_exit = nmcli_exit
        self.nc_lines = nc_lines

    def _write(self, name, text):
        path = os.path.join(self.bindir, name)
        with open(path, 'w') as f:
            f.write(text)
        os.chmod(path, 0o755)

    def _calls(self, path):
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [ast.literal_eval(line) for line in f if line.strip()]

    def run(self, args):
        """Run the tool; returns (rc, stdout, stderr, calls).

        The three FAKE_LOG_AND_EXIT commands (nmcli, sudo, nc) all
        read FAKE_LOG / FAKE_STDOUT / FAKE_EXIT, so they cannot be
        told apart by env alone. Each gets its own wrapper script
        that hard-codes its log file, its stdout and its exit code.
        """
        self._write('nmcli', _log_and_exit(self.nmcli_log, '',
                                           str(self.nmcli_exit)))
        self._write('sudo', _log_and_exit(self.sudo_log, '', '0'))
        self._write('nc', _log_and_exit(self.nc_log, self.nc_lines, '0'))
        r = subprocess.run(['sh', self.launcher] + args,
                           capture_output=True,
                           text=True, encoding='utf-8', errors='replace', env=self.env, timeout=30)
        return (r.returncode, r.stdout, r.stderr,
                {'ip': self._calls(self.ip_log),
                 'nmcli': self._calls(self.nmcli_log),
                 'sudo': self._calls(self.sudo_log),
                 'nc': self._calls(self.nc_log),
                 'sleep': self._calls(self.sleep_log)})

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


def _log_and_exit(log, stdout, exit_code):
    return ('#!/usr/bin/env python3\n'
            'import sys\n'
            f'with open({log!r}, "a") as f:\n'
            '    f.write(repr(sys.argv[1:]) + "\\n")\n'
            + (f'sys.stdout.write({stdout!r})\n' if stdout else '')
            + f'sys.exit({exit_code})\n')


def main():
    tmp = tempfile.mkdtemp(prefix='usbnet-')
    try:
        # 1. a late interface: two absent polls, then it appears
        fake = FakeNet(os.path.join(tmp, 'late'), appear_after=2)
        rc, out, err, calls = fake.run([])
        # The wait is pinned by the sleep-shim log alone: exactly
        # two `sleep 1` calls between the four `ip` polls. Wall
        # time is not proof - slow polling can take over a second
        # with no retry sleep at all (#13).
        check('waits until the phone interface appears',
              rc == 0 and len(calls['ip']) == 4
              and _wait_proven(calls),
              f"rc={rc} ip_calls={len(calls['ip'])} "
              f"sleep={calls['sleep']}")
        fake.cleanup()

        # 2. an interface that is already there costs no sleep
        fake = FakeNet(os.path.join(tmp, 'now'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('interface already present costs no sleep',
              rc == 0 and len(calls['ip']) == 2 and calls['sleep'] == [],
              f"rc={rc} ip_calls={len(calls['ip'])} "
              f"sleep={calls['sleep']}")
        fake.cleanup()

        # 3-4. ifname extraction, plain and with an @if2 suffix
        fake = FakeNet(os.path.join(tmp, 'plain'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('ifname taken from the matching ip line',
              rc == 0 and ['ip', 'addr', 'replace', '192.168.7.1/24',
                           'dev', 'enp0s20u1'] in calls['sudo'],
              f"rc={rc} sudo={calls['sudo']}")
        fake.cleanup()
        at_line = PHONE_LINE.replace('enp0s20u1:', 'eth0@if2:')
        fake = FakeNet(os.path.join(tmp, 'atif'), appear_after=0,
                       line=at_line)
        rc, out, err, calls = fake.run([])
        check('@if2 suffix is cut off the ifname',
              rc == 0 and ['ip', 'addr', 'replace', '192.168.7.1/24',
                           'dev', 'eth0'] in calls['sudo'],
              f"rc={rc} sudo={calls['sudo']}")
        fake.cleanup()

        # 5. an uppercase MAC in the ip output still matches
        upper = PHONE_LINE.replace(MAC, MAC.upper())
        fake = FakeNet(os.path.join(tmp, 'upper'), appear_after=0,
                       line=upper)
        rc, out, err, calls = fake.run([])
        check('uppercase MAC in ip output still matches',
              rc == 0 and any(c[-1] == 'enp0s20u1' for c in calls['sudo']),
              f"rc={rc} sudo={calls['sudo']}")
        fake.cleanup()

        # 6. other interfaces in the output do not confuse it
        fake = FakeNet(os.path.join(tmp, 'other'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('other interfaces do not confuse the match',
              rc == 0 and len(calls['sudo']) == 2
              and all('wlan0' not in ' '.join(c)
                      for c in calls['sudo']),
              f"rc={rc} sudo={calls['sudo']}")
        fake.cleanup()

        # 7. nmcli is called first and its failure is tolerated
        fake = FakeNet(os.path.join(tmp, 'nmcli'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('nmcli sets the interface unmanaged',
              rc == 0 and calls['nmcli'] == [['dev', 'set', 'enp0s20u1',
                                               'managed', 'no']],
              f"rc={rc} nmcli={calls['nmcli']}")
        fake.cleanup()
        fake = FakeNet(os.path.join(tmp, 'nmcli-fail'), appear_after=0,
                       nmcli_exit=1)
        rc, out, err, calls = fake.run([])
        check('a failing nmcli is tolerated',
              rc == 0 and len(calls['sudo']) == 2,
              f"rc={rc} sudo_calls={len(calls['sudo'])}")
        fake.cleanup()

        # 8. sudo bring-up: addr replace, then link up, in order
        fake = FakeNet(os.path.join(tmp, 'sudo'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('sudo brings the address up, then the link, in order',
              rc == 0 and calls['sudo'] == [
                  ['ip', 'addr', 'replace', '192.168.7.1/24',
                   'dev', 'enp0s20u1'],
                  ['ip', 'link', 'set', 'enp0s20u1', 'up']],
              f"rc={rc} sudo={calls['sudo']}")
        fake.cleanup()

        # 9. ip is always called as `ip -o link`
        fake = FakeNet(os.path.join(tmp, 'ipargs'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('ip is always called as ip -o link',
              all(c == ['-o', 'link'] for c in calls['ip'])
              and len(calls['ip']) == 2,
              f"ip={calls['ip']}")
        fake.cleanup()

        # 10-11. stderr report: waiting line, then the up line
        fake = FakeNet(os.path.join(tmp, 'report'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('waiting line names the phone MAC',
              f"waiting for the phone's USB Ethernet ({MAC})..." in err,
              f"err={err.strip()!r}")
        check('up line names ifname, both addresses and udp/5140',
              'enp0s20u1 up: 192.168.7.1 <-> phone 192.168.7.2; '
              'live log on udp/5140' in err,
              f"err={err.strip()!r}")
        fake.cleanup()

        # 12. nc is called as `nc -ukl 5140`
        fake = FakeNet(os.path.join(tmp, 'nc'), appear_after=0)
        rc, out, err, calls = fake.run([])
        check('nc listens on udp/5140',
              calls['nc'] == [['-ukl', '5140']],
              f"nc={calls['nc']}")
        check('nc lines reach stdout without a log file',
              rc == 0 and out == NC_LINES,
              f"rc={rc} out={out!r}")
        fake.cleanup()

        # 13-14. with a log file: appended, old content kept, stdout kept
        d = os.path.join(tmp, 'logfile')
        os.makedirs(d)
        logfile = os.path.join(d, 'phone.log')
        with open(logfile, 'w') as f:
            f.write('old line\n')
        fake = FakeNet(os.path.join(tmp, 'log'), appear_after=0)
        rc, out, err, calls = fake.run([logfile])
        with open(logfile) as f:
            kept = f.read()
        check('log file keeps old content and appends the stream',
              rc == 0 and kept == 'old line\n' + NC_LINES,
              f"rc={rc} kept={kept!r}")
        check('log lines still reach stdout when logging to a file',
              out == NC_LINES, f"out={out!r}")
        fake.cleanup()

        # 15. a log file path with a space works
        d = os.path.join(tmp, 'dir with space')
        os.makedirs(d)
        logfile = os.path.join(d, 'phone log.txt')
        fake = FakeNet(os.path.join(tmp, 'space'), appear_after=0)
        rc, out, err, calls = fake.run([logfile])
        with open(logfile) as f:
            kept = f.read()
        check('log file path with a space works',
              rc == 0 and kept == NC_LINES, f"rc={rc} kept={kept!r}")
        fake.cleanup()

        # 16. an unwritable log file fails loudly
        fake = FakeNet(os.path.join(tmp, 'badlog'), appear_after=0)
        rc, out, err, calls = fake.run(
            [os.path.join(tmp, 'no-such-dir', 'phone.log')])
        check('unwritable log file fails loudly',
              rc != 0 and 'No such file' in err,
              f"rc={rc} err={err.strip()!r}")
        fake.cleanup()

        # 17. the wait check catches a tool with the retry sleep
        # removed, even when slow polling takes over a second of
        # wall time (the #13 false pass: the old wall-time
        # disjunct let this through)
        mutated = os.path.join(tmp, 'sweet-usbnet-nosleep.sh')
        with open(TOOL) as f:
            src = f.read()
        if 'do sleep 1; done' not in src:
            check('no-sleep tool is caught even when polls are slow',
                  False, 'tool no longer contains "do sleep 1; done"')
        else:
            with open(mutated, 'w') as f:
                f.write(src.replace('do sleep 1; done', 'do :; done'))
            fake = FakeNet(os.path.join(tmp, 'nosleep'),
                           appear_after=2, tool=mutated, ip_delay=0.55)
            started = time.monotonic()
            rc, out, err, calls = fake.run([])
            waited_s = time.monotonic() - started
            check('no-sleep tool is caught even when polls are slow',
                  rc == 0 and len(calls['ip']) == 4
                  and waited_s >= 1.0 and not _wait_proven(calls),
                  f"rc={rc} ip_calls={len(calls['ip'])} "
                  f"sleep={calls['sleep']} waited_s={waited_s:.2f}")
            fake.cleanup()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
