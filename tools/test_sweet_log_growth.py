#!/usr/bin/env python3
"""Tests for tools/sweet-log-growth.py (issue #7, the growth half).

The crash half of #7 was verified on a 14.68 GB log; the growth half had no
number behind it. These checks pin the sampler so the figure means something:

  1-2  a growing file reports a positive rate, and the final size is the last
       reading, not the first;
  3    a size that goes down is counted as a rotation, and the reset
       interval's growth reads unknown, not a negative rate (issue #54);
  4    a file that stops growing reports plateau, not "growing" and not "ok";
  5    a missing log is exit 4, and an explicit message;
  6    one sample is exit 2 - unmeasured must never read as fine;
  7    --max-mb over the cap is exit 3; under it is within_cap and exit 0;
  8    --once prints a size and exits 0;
  9    --jsonl appends one JSON object per reading, with the rotation flagged;
 10    the summary line is ASCII (the product OS is a cp1252 console).
 11    SIGTERM mid-run stops the sampler gracefully (issue #53): the summary
       is still printed from the readings already taken, and the jsonl rows
       are flushed, not lost with the process;
 12    SIGTERM before the second sample is exit 2 (unmeasured), but the one
       reading taken is still flushed to the jsonl file.
       Both signal checks wait for the rows they need to be flushed before
       signalling (issue #62): a fixed sleep after spawn assumes the child
       is already running, and a slow launch fails the suite before the
       handler is even installed.
 13    growth after a reset is measured from the reset, not from the start
       (issue #54): a 2 MiB log truncated to 1024 bytes and then grown by
       1 MiB reports a positive mean of about the post-reset growth, never
       a negative end-minus-start figure. The mutator waits for the
       sampler's flushed rows before truncating and before appending
       (issue #64), so a slow child launch cannot hide the reset.
 14    SIGTERM delivered while the sampler is setting up its wait still
       exits promptly (issue #70): the old code waited on a
       threading.Event and its handler called Event.set(), so a signal
       landing while the main thread held the event's condition lock
       inside Event.wait() deadlocked the process, which then needed
       SIGKILL and left one row with no verdict. The hook delivers
       SIGTERM at exactly that point -- inside Event.wait on the old
       code, inside the bounded sleep on the new code -- and the run
       must exit promptly with the flushed row and LOG_GROWTH=unknown.
 15    a negative or non-finite --interval is refused before any sample
       is taken (issue #71): the old code slept through it -- Event.wait
       returns at once for a negative or NaN delay -- and then reported
       a successful cap measurement over samples taken 0 s apart, while
       inf hung the sampler forever. All three are now exit 2 with a
       clear argument error and no LOG_GROWTH line at all. Zero is
       still a usable interval: a back-to-back pair measures and
       exits 0.

Run: python tools/test_sweet_log_growth.py
Exit status is 0 when every check passes.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

import pathlib

HERE = pathlib.Path(__file__).resolve().parent
TOOL = os.path.join(HERE, 'sweet-log-growth.py')

results = []


def check(name, ok, detail=''):
    results.append((name, ok))
    print(f'{"PASS" if ok else "FAIL"} - {name}' + (f'  [{detail}]' if detail else ''))


class Grower(threading.Thread):
    """Appends `chunk` bytes every `interval` seconds until stopped, or shrinks."""

    def __init__(self, path, chunk=1024, interval=0.05, total=6):
        super().__init__(daemon=True)
        self.path, self.chunk, self.interval, self.total = path, chunk, interval, total
        self.stop = threading.Event()

    def run(self):
        for _ in range(self.total):
            if self.stop.is_set():
                return
            with open(self.path, 'ab') as f:
                f.write(b'x' * self.chunk)
            time.sleep(self.interval)


def run_tool(*args, timeout=120):
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    r = subprocess.run([sys.executable, TOOL] + list(args), capture_output=True,
                       text=True, encoding='utf-8', errors='replace', env=env,
                       timeout=timeout)
    return r


def summary(out):
    lines = [l for l in out.splitlines() if l.startswith('LOG_GROWTH=')]
    return lines[-1] if lines else ''


def read_rows(path):
    rows = []
    try:
        with open(path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass  # a row caught mid-flush; the next poll sees it whole
    except OSError:
        pass
    return rows


def wait_for_rows(jsonl, count, proc, timeout=15):
    """Poll `jsonl` until it holds `count` complete rows.

    Returns (rows, status) with status 'ready' when the rows are
    there, 'exited' when the child died first, or 'timeout' when the
    bound ran out. Never signals a child that is not ready yet.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = read_rows(jsonl)
        if len(rows) >= count:
            return rows, 'ready'
        if proc.poll() is not None:
            return rows, 'exited'
        time.sleep(0.05)
    return read_rows(jsonl), 'timeout'


def wait_for_row(jsonl, predicate, timeout=15):
    """Poll `jsonl` until `predicate(rows)` holds for the rows so far.

    Returns (rows, status) with status 'ready' or 'timeout'. Used by
    the reset fixtures (issue #64): the mutator must not change the
    file until the sampler has actually read the state it is about to
    change -- a fixed sleep after spawn assumes the child is already
    running, and a slow launch lets the truncation land before the
    first reading, so the sampler never sees the reset at all.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = read_rows(jsonl)
        if predicate(rows):
            return rows, 'ready'
        time.sleep(0.05)
    return read_rows(jsonl), 'timeout'


def main():
    # 1-2: a growing file -> positive rate, final size is the last reading
    tmp = tempfile.mkdtemp(prefix='growth-')
    log = os.path.join(tmp, 'qemu.log')
    with open(log, 'wb') as f:
        f.write(b'0' * 4096)
    g = Grower(log)
    g.start()
    r = run_tool('--log', log, '--interval', '0.1', '--samples', '4')
    g.stop.set()
    s = summary(r.stdout)
    check('a growing log reports a positive rate',
          'mean_mb_per_min=0.0' not in s and r.returncode == 0, s)
    check('the final size is the last reading, not the first',
          f'final_mb={os.path.getsize(log) / 1048576:.1f}' in s, s)

    # 3: the issue #54 repro, exactly as filed -- a 2 MiB log truncated to
    # 1024 bytes mid-run. The old tool printed mean -299.8 MB/min; a reset
    # interval's growth is unknown, not negative, and with no clean interval
    # both figures read unknown instead of a nonsense number.
    # The truncation waits for the first flushed reading (issue #64): a
    # fixed sleep after spawn assumes the sampler is already running, and
    # a slow launch lets the truncation land before the first reading, so
    # the sampler never sees the reset at all.
    tmp = tempfile.mkdtemp(prefix='growth-rot-')
    log = os.path.join(tmp, 'qemu.log')
    jsonl = os.path.join(tmp, 'growth.jsonl')
    with open(log, 'wb') as f:
        f.write(b'0' * (2 * 1048576))
    sync3 = {'ok': True, 'detail': ''}

    def shrink():
        rows, status = wait_for_row(jsonl, lambda rs: len(rs) >= 1)
        if status != 'ready':
            sync3['ok'] = False
            sync3['detail'] = (f'no first reading before truncation '
                                f'(wait={status}, {len(rows)} rows)')
            return
        with open(log, 'wb') as f:
            f.write(b'0' * 1024)

    threading.Thread(target=shrink, daemon=True).start()
    r = run_tool('--log', log, '--interval', '0.4', '--samples', '2',
                 '--jsonl', jsonl)
    s = summary(r.stdout)
    check('a reset interval reports unknown growth, not a negative rate',
          sync3['ok'] and r.returncode == 0 and 'rotations=1' in s
          and 'mean_mb_per_min=unknown' in s and 'peak_mb_per_min=unknown' in s
          and 'LOG_GROWTH=rotating' in s
          and 'rate=-' not in r.stdout,
          (sync3['detail'] + ' ' if not sync3['ok'] else '') + s)

    # 4: a file that stops growing -> plateau
    tmp = tempfile.mkdtemp(prefix='growth-idle-')
    log = os.path.join(tmp, 'qemu.log')
    with open(log, 'wb') as f:
        f.write(b'0' * 8192)
    r = run_tool('--log', log, '--interval', '0.15', '--samples', '3')
    check('a file that stopped growing reports plateau',
          summary(r.stdout).startswith('LOG_GROWTH=plateau'), summary(r.stdout))

    # 5: missing log
    r = run_tool('--log', os.path.join(tmp, 'absent.log'), '--once')
    check('a missing log is exit 4 with a clear message',
          r.returncode == 4 and 'no log at' in r.stderr, f'rc={r.returncode}')

    # 6: one sample is unmeasured, not fine
    r = run_tool('--log', log, '--samples', '1')
    check('one sample is exit 2 and says unmeasured',
          r.returncode == 2 and summary(r.stdout) == 'LOG_GROWTH=unknown',
          f'rc={r.returncode} {summary(r.stdout)}')

    # 7: cap verdicts
    r = run_tool('--log', log, '--interval', '0.1', '--samples', '2', '--max-mb', '0.001')
    check('above --max-mb is exit 3 and over_cap',
          r.returncode == 3 and summary(r.stdout).startswith('LOG_GROWTH=over_cap'),
          f'rc={r.returncode} {summary(r.stdout)}')
    r = run_tool('--log', log, '--interval', '0.1', '--samples', '2', '--max-mb', '1000')
    check('under --max-mb is exit 0 and within_cap',
          r.returncode == 0 and summary(r.stdout).startswith('LOG_GROWTH=within_cap'),
          f'rc={r.returncode} {summary(r.stdout)}')

    # 8: --once
    r = run_tool('--log', log, '--once')
    check('--once prints a size and exits 0',
          r.returncode == 0 and 'LOG_GROWTH=size' in r.stdout, summary(r.stdout))

    # 9: jsonl
    tmp = tempfile.mkdtemp(prefix='growth-jsonl-')
    log2 = os.path.join(tmp, 'qemu.log')
    jsonl = os.path.join(tmp, 'growth.jsonl')
    with open(log2, 'wb') as f:
        f.write(b'0' * 2048)
    r = run_tool('--log', log2, '--interval', '0.1', '--samples', '3',
                 '--jsonl', jsonl)
    rows = [json.loads(l) for l in open(jsonl, encoding='utf-8') if l.strip()]
    check('--jsonl appends one object per reading',
          len(rows) == 3 and all('t' in r and 'size' in r for r in rows), f'{len(rows)} rows')

    # 10: the summary is ASCII
    check('the summary line is ASCII',
          all(ord(c) < 128 for c in summary(r.stdout)), summary(r.stdout))

    # 11-12: SIGTERM stops the sampler gracefully (issue #53). Stdout goes
    # to a file, the way the workflow redirects it: a block-buffered
    # redirect used to lose every line when the process died in its sleep.
    # On Windows SIGTERM cannot be trapped (TerminateProcess), so there the
    # check only pins the flushed jsonl rows; the graceful summary is a
    # POSIX property and is asserted there.
    #
    # The signal is sent only after the jsonl file holds the rows the
    # check needs (issue #62). A fixed sleep after spawn assumes the child
    # is already running; a slow launch -- 450 ms of startup latency --
    # used to kill it before its first reading and fail both checks with
    # zero rows. The wait is bounded, and a child that dies before it
    # flushes is reported as a premature exit, not silently signalled.
    # read_rows / wait_for_rows live at module level now (issue #64 reuses
    # them for the reset fixtures below).
    def stop_early(interval, samples, rows_before_kill):
        tmp = tempfile.mkdtemp(prefix='growth-stop-')
        log = os.path.join(tmp, 'qemu.log')
        jsonl = os.path.join(tmp, 'growth.jsonl')
        out = os.path.join(tmp, 'sampler.out')
        with open(log, 'wb') as f:
            f.write(b'0' * 2048)
        env = dict(os.environ)
        env['PYTHONIOENCODING'] = 'utf-8'
        with open(out, 'wb') as outf:
            proc = subprocess.Popen(
                [sys.executable, TOOL, '--log', log, '--interval', str(interval),
                 '--samples', str(samples), '--jsonl', jsonl],
                stdout=outf, stderr=subprocess.STDOUT, env=env)
            rows, status = wait_for_rows(jsonl, rows_before_kill, proc)
            if status == 'ready' and proc.poll() is None:
                try:
                    proc.send_signal(signal.SIGTERM)
                except ProcessLookupError:
                    status = 'exited'
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        rows = read_rows(jsonl)
        return (proc.returncode,
                open(out, encoding='utf-8', errors='replace').read(),
                rows, status)

    rc, out, rows, status = stop_early(0.1, 90, 2)
    s = summary(out)
    if sys.platform == 'win32':
        check('SIGTERM mid-run leaves its readings flushed to the jsonl file',
              status == 'ready' and len(rows) >= 2,
              f'{len(rows)} rows, rc={rc}, wait={status}')
    else:
        check('SIGTERM mid-run still prints a verdict from the readings taken',
              status == 'ready' and rc == 0 and s.startswith('LOG_GROWTH=')
              and 'samples=' in s
              and int(s.split('samples=')[1].split()[0]) >= 2
              and len(rows) >= 2,
              f'rc={rc} {s} {len(rows)} rows, wait={status}')

    rc, out, rows, status = stop_early(30, 90, 1)
    s = summary(out)
    if sys.platform == 'win32':
        check('SIGTERM before the second sample still flushes the first reading',
              status == 'ready' and len(rows) == 1,
              f'{len(rows)} rows, rc={rc}, wait={status}')
    else:
        check('SIGTERM before the second sample is exit 2, unmeasured',
              status == 'ready' and rc == 2 and s == 'LOG_GROWTH=unknown'
              and len(rows) == 1,
              f'rc={rc} {s} {len(rows)} rows, wait={status}')

    # 13: a reset followed by growth (issue #54) -- the mean must be the
    # growth after the reset, not end-minus-start across it. 2 MiB,
    # truncate to 1024 bytes, then append 1 MiB: the only clean interval
    # grows 1 MiB in ~0.5 s, so the mean is ~120 MB/min, never negative.
    # The old tool printed about -60 MB/min here.
    # The mutator is synchronized to the sampler's flushed rows (issue
    # #64): it truncates only after a row shows the original 2 MiB log,
    # and appends only after a row shows the truncated size. The old
    # fixed 200 ms sleep let a slow launch take the first reading after
    # the truncation, so the sampler saw no reset at all and the check
    # failed with rotations=0. Each wait is bounded, and a timeout is
    # reported with the captured summary instead of silently passing.
    tmp = tempfile.mkdtemp(prefix='growth-reset-grow-')
    log = os.path.join(tmp, 'qemu.log')
    jsonl = os.path.join(tmp, 'growth.jsonl')
    with open(log, 'wb') as f:
        f.write(b'0' * (2 * 1048576))
    sync13 = {'ok': True, 'detail': ''}

    def reset_then_grow():
        rows, status = wait_for_row(jsonl, lambda rs: len(rs) >= 1)
        if status != 'ready':
            sync13['ok'] = False
            sync13['detail'] = (f'no first reading before truncation '
                                f'(wait={status}, {len(rows)} rows)')
            return
        with open(log, 'wb') as f:
            f.write(b'0' * 1024)
        rows, status = wait_for_row(
            jsonl, lambda rs: any(r.get('size') == 1024 for r in rs))
        if status != 'ready':
            sync13['ok'] = False
            sync13['detail'] = (f'no truncated-size reading before append '
                                f'(wait={status}, {len(rows)} rows)')
            return
        with open(log, 'ab') as f:
            f.write(b'0' * 1048576)

    threading.Thread(target=reset_then_grow, daemon=True).start()
    r = run_tool('--log', log, '--interval', '0.5', '--samples', '3',
                 '--jsonl', jsonl)
    s = summary(r.stdout)
    mean = None
    if 'mean_mb_per_min=unknown' not in s:
        mean = float(s.split('mean_mb_per_min=')[1].split()[0])
    check('growth after a reset is measured from the reset, not the start',
          sync13['ok'] and r.returncode == 0 and 'rotations=1' in s
          and mean is not None and 60.0 <= mean <= 240.0,
          (sync13['detail'] + ' ' if not sync13['ok'] else '')
          + f'mean={mean} [{s}]')

    # 14: SIGTERM during wait setup exits promptly (issue #70). The old
    # code waited on a threading.Event and its handler called Event.set();
    # a signal landing while the main thread held the event's condition
    # lock inside Event.wait() deadlocked the process, which then needed
    # SIGKILL and left one row with no verdict. The hook below delivers
    # SIGTERM at exactly that point -- inside Event.wait on the old code,
    # inside the bounded sleep on the new code -- and the run must exit
    # promptly with the flushed row and LOG_GROWTH=unknown. POSIX-only:
    # on Windows SIGTERM cannot be trapped, so the deadlock cannot occur
    # there and the handler never runs.
    if sys.platform == 'win32':
        check('SIGTERM during wait setup exits promptly (POSIX-only check)',
              True, 'SIGTERM cannot be trapped on Windows; no deadlock possible')
    else:
        tmp = tempfile.mkdtemp(prefix='growth-sigwait-')
        log = os.path.join(tmp, 'qemu.log')
        jsonl = os.path.join(tmp, 'growth.jsonl')
        hookdir = os.path.join(tmp, 'hook')
        os.mkdir(hookdir)
        with open(log, 'wb') as f:
            f.write(b'0' * 2048)
        with open(os.path.join(hookdir, 'sitecustomize.py'), 'w', encoding='utf-8') as f:
            f.write(
                'import os\n'
                'import signal\n'
                'import sys\n'
                'import threading\n'
                '\n'
                '\n'
                'def trace(frame, event, arg):\n'
                '    if event == "line" and (\n'
                '            (frame.f_code is threading.Event.wait.__code__\n'
                '             and frame.f_locals["self"]._cond._is_owned())\n'
                '            or frame.f_code.co_name == "_sleep_interval"):\n'
                '        sys.settrace(None)\n'
                '        print("SIGTERM during wait setup", file=sys.stderr, flush=True)\n'
                '        os.kill(os.getpid(), signal.SIGTERM)\n'
                '    return trace\n'
                '\n'
                '\n'
                'sys.settrace(trace)\n')
        env = dict(os.environ)
        env['PYTHONIOENCODING'] = 'utf-8'
        env['PYTHONPATH'] = hookdir + os.pathsep + env.get('PYTHONPATH', '')
        proc = subprocess.Popen(
            [sys.executable, TOOL, '--log', log, '--interval', '0.1',
             '--samples', '2', '--jsonl', jsonl],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='replace', env=env)
        try:
            out, err = proc.communicate(timeout=10)
            timed_out = False
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
            timed_out = True
        rows = read_rows(jsonl)
        check('SIGTERM during wait setup exits promptly with a verdict',
              not timed_out and proc.returncode == 2
              and 'LOG_GROWTH=unknown' in out and len(rows) == 1,
              f'rc={proc.returncode} timeout={timed_out} rows={len(rows)} '
              f'out={out.strip()!r} err={err.strip()!r}')

    # 15: a negative or non-finite --interval is refused before any
    # sample is taken (issue #71). The filed repro, exactly as filed:
    # --interval -60 exits 0 with LOG_GROWTH=within_cap on the old
    # code, because Event.wait returns at once for a negative delay
    # and the sampler then "measures" over samples taken 0 s apart.
    # NaN died with a bare ValueError traceback, and inf hung the
    # sampler forever in its bounded sleeps. All three must now be
    # exit 2 with a clear argument error and no LOG_GROWTH line.
    # Zero stays usable: a back-to-back pair still measures.
    tmp = tempfile.mkdtemp(prefix='growth-bad-interval-')
    log = os.path.join(tmp, 'qemu.log')
    with open(log, 'wb') as f:
        f.write(b'0' * 2048)
    bad = []
    for iv in ('-60', 'nan', 'inf'):
        r = run_tool('--log', log, '--interval', iv, '--samples', '2',
                     '--max-mb', '64', timeout=15)
        bad.append((iv, r.returncode,
                    r.returncode == 2 and 'LOG_GROWTH=' not in r.stdout
                    and 'interval' in r.stderr.lower()))
    check('a negative or non-finite --interval is refused with no measurement',
          all(ok for _, _, ok in bad),
          '; '.join(f'{iv}: rc={rc}' for iv, rc, _ in bad))
    r = run_tool('--log', log, '--interval', '0', '--samples', '2',
                 '--max-mb', '64')
    check('a zero --interval still measures and exits 0',
          r.returncode == 0 and 'LOG_GROWTH=' in r.stdout,
          f'rc={r.returncode} {summary(r.stdout)}')

    ok = sum(1 for _, p in results if p)
    print(f'\n{ok}/{len(results)} checks passed')
    return 0 if ok == len(results) else 1


if __name__ == '__main__':
    sys.exit(main())
