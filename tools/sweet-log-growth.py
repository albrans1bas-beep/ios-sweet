#!/usr/bin/env python3
"""sweet-log-growth.py - measure whether qemu.log growth is bounded (issue #7).

The crash half of #7 is verified: sweet-boot-report.py streams a 14.68 GB /
448,207,331-line log in bounded memory instead of dying with MemoryError. The
other half is a number nobody has taken: how fast the -d log grows during a real
guest, and whether anything bounds it.

The launcher grew --max-log (the cap) after this issue was filed, but a cap that
is never measured is the same failure mode as a metric gate that passes on
"unknown": a log that grows without bound looks exactly like one that rotates
every 15 minutes until someone prints the figure. This tool prints it.

Sampling is by file size, not by reading: stat() on a 25 GB file costs nothing,
so the sampler can sit beside a guest for an hour without touching the disk the
guest is reading from. A size that goes down means the file was rotated or
truncated by someone else, and it is counted and reported as such rather than
turning into a negative rate: a reset interval's growth is unknown, not
negative -- the bytes written before the reset are gone from the measurement,
so end-minus-start across a reset undercounts output (issue #54: the filed
repro printed -299.8 MB/min). Only clean intervals feed the mean and peak; a
run whose every interval reset reports both as unknown.

Usage:
    python tools/sweet-log-growth.py --log D:/ios/run/live8/qemu.log --once
    python tools/sweet-log-growth.py --log qemu-out/qemu.log --interval 60 --samples 60
    python tools/sweet-log-growth.py --log qemu-out/qemu.log --interval 60 --max-mb 64

Exit codes, so a job can tell the outcomes apart:
    0  measured: within_cap / rotating / plateau / growing (see LOG_GROWTH)
    2  fewer than two samples: growth is unmeasured, not fine; or the
       interval is not a usable sampling interval (issue #71)
    3  measured, final size above --max-mb
    4  the log does not exist

SIGTERM or SIGINT stops the loop early and the summary is still printed
from the readings already taken (issue #53): the workflow kills the
sampler when the smoke step ends, and a short run must still report its
verdict instead of leaving an empty file behind. The handler only flips
a plain flag and the loop polls it in short sleeps (issue #70): calling
Event.set() from the handler deadlocked when the signal landed while the
main thread held the event's condition lock inside Event.wait().

Run: python tools/sweet-log-growth.py --log <path> [--interval S] [--samples N]
"""
import argparse
import json
import math
import os
import signal
import sys
import time

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

MB = 1024 * 1024


def size_of(path):
    """Size in bytes, or None when the file is absent."""
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def rate_mb_per_min(start_bytes, end_bytes, seconds):
    if seconds <= 0:
        return 0.0
    return round((end_bytes - start_bytes) / MB / (seconds / 60.0), 3)


class StopFlag:
    """A stop flag a signal handler may set without touching any lock.

    The old code trapped SIGTERM/SIGINT with a handler that called
    threading.Event.set(), and the sample loop waited on that same event.
    When the signal landed while the main thread held the event's
    condition lock inside Event.wait(), the handler ran on that same
    thread and deadlocked reacquiring the non-reentrant lock (issue #70):
    the sampler hung with its rows flushed and no verdict. This flag is
    a plain attribute -- the handler flips it, the loop polls it -- so
    no lock is ever held across the signal boundary.
    """

    def __init__(self):
        self.requested = False

    def request(self):
        self.requested = True

    def is_set(self):
        return self.requested


def _sleep_interval(seconds, stop):
    """Sleep up to `seconds`, waking early when `stop` is requested.

    Short bounded sleeps against a monotonic deadline (issue #70): the
    old code waited on a threading.Event, and a SIGTERM landing while
    the main thread held the event's condition lock inside Event.wait()
    ran the handler on that same thread, which deadlocked calling
    Event.set(). This wait holds no lock the handler could want, so a
    stop is answered within one 50 ms slice. Returns True when the stop
    was requested, False when the full interval elapsed.
    """
    deadline = time.monotonic() + seconds
    while True:
        if stop is not None and stop.is_set():
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(remaining, 0.05))


def install_stop_handlers(stop):
    """Trap SIGTERM/SIGINT so the sampler stops gracefully (issue #53).

    The workflow kills the sampler mid-run when the smoke step ends; without
    this the process dies in its sleep with its stdout and jsonl buffers
    unflushed and no verdict at all. The handler only flips a plain flag
    (issue #70) -- it must never call Event.set() or any other locking
    primitive, because the signal runs on the main thread, which may
    already hold that lock inside the wait; reacquiring it deadlocks the
    process. The sample loop polls the flag during short bounded sleeps,
    breaks out, and the normal summary runs on the readings already taken.
    A platform without the signal (or a non-main thread) keeps the old
    behaviour: the loop runs to completion.
    """
    def _request_stop(signum, frame):
        stop.request()

    for name in ('SIGTERM', 'SIGINT'):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _request_stop)
        except (ValueError, OSError, AttributeError):
            pass


def sample_loop(path, interval, samples, jsonl=None, stop=None):
    """Take up to `samples` readings `interval` seconds apart.

    Returns (readings, rotations). Each reading is (t, size) with t in seconds
    from the first sample; a rotation is recorded when the size drops.
    Stops early when `stop` is set (SIGTERM/SIGINT, issue #53) and returns
    the readings taken so far -- the caller still prints the summary, so a
    short run reports a verdict instead of silence.
    """
    stop = stop or StopFlag()
    readings, rotations = [], 0
    start_bytes = size_of(path)
    if start_bytes is None:
        raise SystemExit(f'sweet-log-growth: no log at {path}')
    t0 = time.time()
    readings.append((0.0, start_bytes))
    log = open(jsonl, 'a', encoding='utf-8') if jsonl else None
    try:
        if log:
            # Flush every row as it is written: on a hard kill the rows
            # already taken must survive in the file, not sit in a buffer
            # that dies with the process (issue #53).
            log.write(json.dumps({'t': 0.0, 'size': start_bytes, 'event': 'start'}) + '\n')
            log.flush()
        last = start_bytes
        for i in range(1, samples):
            if _sleep_interval(interval, stop):
                break
            cur = size_of(path)
            if cur is None:
                print(f'log-growth: the log disappeared at sample {i}', file=sys.stderr)
                break
            dt = time.time() - t0
            if cur < last:
                rotations += 1
                print(f'log-growth: t={dt:.0f}s size={cur / MB:.1f} MB -- size went down '
                      f'({last / MB:.1f} MB before), counted as a rotation')
            readings.append((dt, cur))
            if log:
                log.write(json.dumps({'t': round(dt, 3), 'size': cur,
                                      'rotation': cur < last}) + '\n')
                log.flush()
            last = cur
    finally:
        if log:
            log.close()
    return readings, rotations


def main(argv=None):
    ap = argparse.ArgumentParser(description='Measure qemu.log growth (issue #7)')
    ap.add_argument('--log', required=True, help='path to qemu.log')
    ap.add_argument('--interval', type=float, default=60.0, help='seconds between samples')
    ap.add_argument('--samples', type=int, default=2, help='how many readings to take')
    ap.add_argument('--max-mb', type=float, default=None,
                    help='fail with exit 3 when the final size is above this')
    ap.add_argument('--jsonl', help='append every reading here as one JSON object per line')
    ap.add_argument('--once', action='store_true', help='print the current size and stop')
    args = ap.parse_args(argv)

    cur = size_of(args.log)
    if cur is None:
        print(f'sweet-log-growth: no log at {args.log}', file=sys.stderr)
        return 4
    if args.once:
        print(f'log-growth: {args.log} {cur / MB:.1f} MB ({cur} bytes)')
        print(f'LOG_GROWTH=size size_mb={cur / MB:.1f}')
        return 0

    if args.interval < 0 or not math.isfinite(args.interval):
        # Issue #71: a negative or non-finite interval is not a sampling
        # interval at all. The old code slept through it -- Event.wait
        # returns at once for a negative or NaN delay -- and then
        # reported a successful cap measurement over samples taken 0 s
        # apart; inf hung the sampler forever in its bounded sleeps.
        # Refuse before taking any sample, with a clear argument error
        # and no LOG_GROWTH line: there is no measurement here. Zero is
        # still allowed -- callers use it for a back-to-back pair.
        ap.error(f'--interval {args.interval} is not a usable sampling '
                 f'interval; give a finite number of seconds, 0 or more')

    if args.samples < 2:
        # One reading cannot say whether a log is growing. Refuse rather than
        # clamping to two: a caller asking for one sample wants a size, and
        # --once is the flag that says so.
        print(f'log-growth: --samples {args.samples} cannot measure growth; '
              f'use --once for a size, or --samples 2 or more', file=sys.stderr)
        print('LOG_GROWTH=unknown')
        return 2

    # Line-buffer stdout so a sampler killed mid-run still leaves its
    # per-sample lines in the file (issue #53: a block-buffered redirect
    # lost every line when the workflow sent SIGTERM).
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass
    stop = StopFlag()
    install_stop_handlers(stop)
    readings, rotations = sample_loop(args.log, args.interval, args.samples,
                                      args.jsonl, stop)
    if len(readings) < 2:
        print('log-growth: fewer than two readings -- growth is unmeasured, not fine',
              file=sys.stderr)
        print('LOG_GROWTH=unknown')
        return 2

    (t_first, first), (t_last, last) = readings[0], readings[-1]
    # Issue #54: a reset interval's growth is unknown, not negative. The
    # file was truncated mid-interval, so the bytes written before the reset
    # are gone from the measurement -- end-minus-start across a reset
    # undercounts output and prints a nonsense negative rate (-299.8 MB/min
    # on the filed repro). Only clean intervals feed the mean and peak;
    # reset intervals are reported as unknown.
    clean_bytes, clean_seconds, peak = 0, 0.0, None
    for (t_a, a), (t_b, b) in zip(readings, readings[1:]):
        if b < a:
            print(f'log-growth: t={t_b:.0f}s size={b / MB:.1f} MB '
                  f'reset -- growth unknown for this interval')
            continue
        r = rate_mb_per_min(a, b, t_b - t_a)
        peak = r if peak is None else max(peak, r)
        clean_bytes += b - a
        clean_seconds += t_b - t_a
        print(f'log-growth: t={t_b:.0f}s size={b / MB:.1f} MB '
              f'rate={r:.1f} MB/min')
    if clean_seconds > 0:
        rate = round(clean_bytes / MB / (clean_seconds / 60.0), 3)
    else:
        rate = None
    mean_s = f'{rate:.1f}' if rate is not None else 'unknown'
    peak_s = f'{peak:.1f}' if peak is not None else 'unknown'
    print(f'log-growth: {len(readings)} readings over {t_last:.0f}s, '
          f'{rotations} rotation(s)')
    print(f'log-growth: final {last / MB:.1f} MB, mean {mean_s} MB/min, '
          f'peak {peak_s} MB/min')

    verdict, rc = 'growing', 0
    if args.max_mb is not None and last / MB > args.max_mb:
        verdict, rc = 'over_cap', 3
    elif args.max_mb is not None:
        verdict = 'within_cap'
    elif rotations > 0:
        verdict = 'rotating'
    elif rate is not None and rate <= 0.5 and peak <= 0.5:
        # A log that stopped growing is the answer this issue asks for, and it
        # must read differently from one that is still climbing - "idle" and
        # "bounded" are not the same claim.
        verdict = 'plateau'
    print(f'LOG_GROWTH={verdict} final_mb={last / MB:.1f} mean_mb_per_min={mean_s} '
          f'peak_mb_per_min={peak_s} rotations={rotations} samples={len(readings)}')
    return rc


if __name__ == '__main__':
    sys.exit(main())
