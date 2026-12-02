#!/usr/bin/env python3
"""Recompute the progress tree in docs/PROGRESS.md from its checkboxes.

Usage:
    python tools/progress.py --update   # rewrite the file in place
    python tools/progress.py --check    # exit 1 when the file is stale (CI)
    python tools/progress.py            # print the summary only

A task line is a markdown list item whose first token after "- " is one of
[x], [~], [ ], [!].  Done counts are [x] only; "[~]" counts as started and is
reported separately so a long task cannot look finished.
"""
import re
import sys

PATH = 'docs/PROGRESS.md'
ITEM = re.compile(r'^(\s*)- \[( |x|~|!)\] ')
SECTION = re.compile(r'^#{2,3} (.+?)\s*$')
BEGIN, END = '<!-- progress:summary -->', '<!-- progress:end -->'


def parse(lines):
    secs, cur = [], None
    for line in lines:
        m = SECTION.match(line)
        if m:
            if m.group(1).lower().startswith(('recent', 'summary', 'how')):
                # A skipped heading still ends the previous section: list
                # items under "Recent updates" are changelog rows, not
                # tasks, and must not leak into the section above.
                cur = None
                continue
            cur = {'name': m.group(1), 'done': 0, 'started': 0, 'total': 0}
            secs.append(cur)
            continue
        if cur is None:
            continue
        m = ITEM.match(line)
        if not m:
            continue
        cur['total'] += 1
        if m.group(2) == 'x':
            cur['done'] += 1
        elif m.group(2) == '~':
            cur['started'] += 1
    return [s for s in secs if s['total']]


def pct(done, total):
    return 0 if not total else round(100.0 * done / total)


def table(secs):
    out = ['| Section | Done | Started | Total | % |', '| --- | --- | --- | --- | --- |']
    td = ts = tt = 0
    for s in secs:
        out.append('| %s | %d | %d | %d | %d%% |'
                   % (s['name'], s['done'], s['started'], s['total'], pct(s['done'], s['total'])))
        td += s['done']
        ts += s['started']
        tt += s['total']
    out.append('| **TOTAL** | %d | %d | %d | **%d%%** |' % (td, ts, tt, pct(td, tt)))
    return out, td, ts, tt


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else '--print'
    try:
        with open(PATH, encoding='utf-8') as f:
            lines = f.read().split('\n')
    except FileNotFoundError:
        sys.exit(PATH + ' is missing')

    secs = parse(lines)
    if not secs:
        sys.exit('no progress sections found in ' + PATH)
    rows, td, ts, tt = table(secs)
    total_line = '| **TOTAL** | %d | %d | %d | **%d%%** |' % (td, ts, tt, pct(td, tt))

    if mode == '--print':
        for r in rows:
            print(r)
        return

    if BEGIN not in lines or END not in lines:
        sys.exit('progress markers missing from ' + PATH)
    i, j = lines.index(BEGIN), lines.index(END)
    new = lines[:i + 1] + rows + lines[j:]

    if mode == '--check':
        stale = new != lines
        print('progress: %d/%d done, %d started (%d%%). %s'
              % (td, tt, ts, pct(td, tt), 'STALE — run: python tools/progress.py --update'
                 if stale else 'consistent'))
        sys.exit(1 if stale else 0)

    if mode == '--update':
        txt = '\n'.join(new)
        # keep the headline number in the blurb in sync
        txt = re.sub(r'\*\*Overall:\*\* [^\n]*',
                     '**Overall:** %d%% (%d of %d tasks done, %d in progress)'
                     % (pct(td, tt), td, tt, ts), txt, count=1)
        with open(PATH, 'w', encoding='utf-8', newline='\n') as f:
            f.write(txt)
        print('updated ' + PATH + ': ' + total_line)
        return

    sys.exit('unknown mode ' + mode)


if __name__ == '__main__':
    main()
