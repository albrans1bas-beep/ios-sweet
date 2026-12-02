#!/usr/bin/env python3
"""Recompute the progress tree in docs/PROGRESS.md from its checkboxes.

Usage:
    python tools/progress.py --update   # rewrite the file in place
    python tools/progress.py --check    # exit 1 when the file is stale (CI)
    python tools/progress.py            # print the summary only

A task line is a markdown list item whose first token after "- " is one of
[x], [~], [ ], [!].  Done counts are [x] only; "[~]" counts as started and is
reported separately so a long task cannot look finished.

Proven is a second, independent fact about the same item: the guest (or a
green CI run) actually shows it.  Mark an item with "**proven:** <evidence>"
at the end of its line, where the evidence is a guest log line, a CI run id,
a commit, or a measured number.  --check fails an item marked proven whose
evidence names none of those, the same mechanical pattern as the
patch-marker guard: a claim without evidence is an error, not a shrug.
"""
import re
import sys

PATH = 'docs/PROGRESS.md'
ITEM = re.compile(r'^(\s*)- \[( |x|~|!)\] ')
SECTION = re.compile(r'^#{2,3} (.+?)\s*$')
PROVEN = re.compile(r'\*\*proven:\*\*\s*(.*?)\s*$')
# Evidence is one of: a CI run id (7+ digits), a commit hash (7-40 hex
# chars, with at least one a-f letter so a bare date cannot pass), or a
# measurement (a number with a unit, a WxH dimension, or a counted thing).
RUN_ID = re.compile(r'\b\d{7,}\b')
COMMIT = re.compile(r'\b(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b')
# No trailing \b on the unit branch: a "%" followed by ")" has no word
# boundary after it, and "28.8%)" is still a measurement.
MEASURE = re.compile(
    r'\b\d+(?:\.\d+)?\s*(?:s|ms|min|%|fps|GiB|MB|GB|KB|touches|lines)'
    r'|\b\d+x\d+\b')
BEGIN, END = '<!-- progress:summary -->', '<!-- progress:end -->'


def evidence_ok(evidence):
    """True when the evidence names a run id, a commit, or a measurement."""
    return bool(RUN_ID.search(evidence)
                or COMMIT.search(evidence)
                or MEASURE.search(evidence))


def iter_items(lines):
    """Yield (section name, line) for every checklist item in the tree.

    Headings that are not sections ("Recent ...", "Summary", "How ...")
    end the previous section, so changelog rows under them are not tasks.
    Items before any section heading are ignored.
    """
    cur = None
    for line in lines:
        m = SECTION.match(line)
        if m:
            if m.group(1).lower().startswith(('recent', 'summary', 'how')):
                cur = None
            else:
                cur = m.group(1)
            continue
        if cur is None:
            continue
        if ITEM.match(line):
            yield cur, line


def parse(lines):
    secs, by_name = [], {}
    for name, line in iter_items(lines):
        cur = by_name.get(name)
        if cur is None:
            cur = {'name': name, 'done': 0, 'started': 0, 'proven': 0,
                   'total': 0}
            by_name[name] = cur
            secs.append(cur)
        cur['total'] += 1
        state = ITEM.match(line).group(2)
        if state == 'x':
            cur['done'] += 1
        elif state == '~':
            cur['started'] += 1
        if PROVEN.search(line):
            cur['proven'] += 1
    return [s for s in secs if s['total']]


def check_proven(lines):
    """Error strings for proven items whose evidence proves nothing.

    A marker with no evidence after it, or evidence that names no run id,
    no commit and no measurement, is an error.  Items with no marker are
    never checked: unproven is a legitimate state.
    """
    errors = []
    for name, line in iter_items(lines):
        m = PROVEN.search(line)
        if not m:
            continue
        evidence = m.group(1).strip()
        if not evidence:
            errors.append('%s: proven item with no evidence: %s'
                          % (name, line.strip()))
        elif not evidence_ok(evidence):
            errors.append('%s: proven evidence names no run id, commit or '
                          'measurement: %s' % (name, line.strip()))
    return errors


def pct(done, total):
    return 0 if not total else round(100.0 * done / total)


def table(secs):
    out = ['| Section | Done | Started | Proven | Total | % |',
           '| --- | --- | --- | --- | --- | --- |']
    td = ts = tp = tt = 0
    for s in secs:
        out.append('| %s | %d | %d | %d | %d | %d%% |'
                   % (s['name'], s['done'], s['started'], s['proven'],
                      s['total'], pct(s['done'], s['total'])))
        td += s['done']
        ts += s['started']
        tp += s['proven']
        tt += s['total']
    out.append('| **TOTAL** | %d | %d | %d | %d | **%d%%** |'
               % (td, ts, tp, tt, pct(td, tt)))
    return out, td, ts, tp, tt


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
    rows, td, ts, tp, tt = table(secs)
    total_line = '| **TOTAL** | %d | %d | %d | %d | **%d%%** |' \
        % (td, ts, tp, tt, pct(td, tt))

    if mode == '--print':
        for r in rows:
            print(r)
        return

    if BEGIN not in lines or END not in lines:
        sys.exit('progress markers missing from ' + PATH)
    i, j = lines.index(BEGIN), lines.index(END)
    new = lines[:i + 1] + rows + lines[j:]

    if mode == '--check':
        errors = check_proven(lines)
        if errors:
            print('progress: proven evidence is missing or unusable:')
            for e in errors:
                print('  ' + e)
            sys.exit(1)
        stale = new != lines
        print('progress: %d/%d done, %d started, %d proven (%d%%). %s'
              % (td, tt, ts, tp, pct(td, tt),
                 'STALE — run: python tools/progress.py --update'
                 if stale else 'consistent'))
        sys.exit(1 if stale else 0)

    if mode == '--update':
        txt = '\n'.join(new)
        # keep the headline number in the blurb in sync
        txt = re.sub(r'\*\*Overall:\*\* [^\n]*',
                     '**Overall:** %d%% (%d of %d tasks done, %d in progress, '
                     '%d proven)' % (pct(td, tt), td, tt, ts, tp),
                     txt, count=1)
        with open(PATH, 'w', encoding='utf-8', newline='\n') as f:
            f.write(txt)
        print('updated ' + PATH + ': ' + total_line)
        return

    sys.exit('unknown mode ' + mode)


if __name__ == '__main__':
    main()
