#!/usr/bin/env python3
"""Tests for tools/sweet-artifact-prune.py. Runs the tool in-process
with a fake GitHub API (prune.request monkeypatched) so no network or
real token is needed — the only subprocess check is --help.
Run: python3 test_sweet_artifact_prune.py
"""
import contextlib
import datetime
import importlib.util
import io
import os
import subprocess
import sys
import urllib.parse

if hasattr(sys.stdout, 'reconfigure'):   # cp1252 console: a replacement char must not crash the run
    sys.stdout.reconfigure(errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "sweet-artifact-prune.py")

CHECKS = 0


def check(name, cond, extra=""):
    global CHECKS
    CHECKS += 1
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, extra))
    print("ok - %s" % name)


def load_tool():
    spec = importlib.util.spec_from_file_location(
        "sweet_artifact_prune", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def iso_days_ago(days):
    dt = (datetime.datetime.now(datetime.timezone.utc)
          - datetime.timedelta(days=days))
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def art(id, name, days_ago, size=100 * 1024 * 1024, run=1):
    return {"id": id, "name": name, "created_at": iso_days_ago(days_ago),
            "size_in_bytes": size, "workflow_run": {"id": run}}


class FakeAPI:
    """Canned GitHub Actions artifacts API. pages: one artifact list
    per GET page; delete_status: HTTP status for DELETE calls."""

    def __init__(self, pages, delete_status=204, get_status=200):
        self.pages = pages
        self.delete_status = delete_status
        self.get_status = get_status
        self.gets = []
        self.deletes = []

    def request(self, method, url, headers, body=None):
        if method == "GET":
            self.gets.append(url)
            page = 1
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            if "page" in qs:
                page = int(qs["page"][0])
            if self.get_status != 200:
                return self.get_status, None
            items = (self.pages[page - 1]
                     if page <= len(self.pages) else [])
            return 200, {"artifacts": items}
        if method == "DELETE":
            self.deletes.append(url)
            return self.delete_status, None
        raise AssertionError("unexpected method %s" % method)


def run_tool(prune, api, argv):
    """Run prune.main() with argv and the fake API; return (rc, out, err)."""
    os.environ["GH_TOKEN"] = "test-token"
    prune.request = api.request
    old_argv = sys.argv
    sys.argv = ["sweet-artifact-prune.py"] + argv
    out, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = prune.main()
            except SystemExit as e:
                rc = e.code
    finally:
        sys.argv = old_argv
    return rc, out.getvalue(), err.getvalue()


def fixture():
    """The Dec 2 quota story in miniature: three rootfs images (only
    the newest is current), one stale logs bundle, one fresh logs
    bundle, and two kernel artifacts that must never be pruned."""
    return [
        art(11, "ios-rootfs", 10),
        art(12, "ios-rootfs", 20),
        art(13, "ios-rootfs", 30),
        art(21, "rootfs-logs", 2),
        art(22, "rootfs-logs", 8),
        art(31, "xnu-kernel", 30),
        art(32, "xnu-buildtree", 40),
    ]


def test_dry_run_policy(prune):
    api = FakeAPI([fixture()])
    rc, out, err = run_tool(prune, api, [])
    check("dry-run exit 0", rc == 0, err)
    check("dry-run deletes nothing", api.deletes == [])
    check("dry-run counts 7 artifacts", "7 artifacts" in out, out)
    for stale in (12, 13, 22):
        check("dry-run marks %d PRUNE" % stale,
              ("PRUNE %12d" % stale) in out, out)
    for kept in (11, 21, 31, 32):
        check("dry-run keeps %d" % kept,
              ("keep  %12d" % kept) in out, out)
    check("dry-run would delete 3", "would delete 3 artifacts" in out, out)
    check("dry-run says pass --delete",
          "dry run: pass --delete to delete them" in out, out)


def test_delete(prune):
    api = FakeAPI([fixture()])
    rc, out, err = run_tool(prune, api, ["--delete"])
    check("delete exit 0", rc == 0, err)
    deleted = sorted(int(u.rsplit("/", 1)[1]) for u in api.deletes)
    check("delete calls exactly the stale ids", deleted == [12, 13, 22],
          str(api.deletes))
    check("delete reports 3 deleted", "deleted 3 artifacts" in out, out)
    check("delete prints each id",
          all("deleted %d " % i in out for i in (12, 13, 22)), out)


def test_delete_failure(prune):
    api = FakeAPI([fixture()], delete_status=404)
    rc, out, err = run_tool(prune, api, ["--delete"])
    check("failed delete exits 1", rc == 1, err)
    check("failed delete still tries all three", len(api.deletes) == 3)
    check("failed delete names the failures",
          err.count("FAILED to delete") == 3, err)


def test_list_error(prune):
    api = FakeAPI([fixture()], get_status=401)
    rc, out, err = run_tool(prune, api, [])
    check("API error exits 1", rc == 1, err)
    check("API error deletes nothing", api.deletes == [])


def test_pagination(prune):
    # 100 ios-rootfs images on page 1, 2 fresh logs on page 2: the
    # tool must follow the second page and keep only the newest image.
    page1 = [art(1000 + i, "ios-rootfs", i + 1) for i in range(100)]
    page2 = [art(2001, "rootfs-logs", 1), art(2002, "rootfs-logs", 2)]
    api = FakeAPI([page1, page2])
    rc, out, err = run_tool(prune, api, [])
    check("pagination exit 0", rc == 0, err)
    check("pagination lists 102 artifacts", "102 artifacts" in out, out)
    check("pagination fetches both pages", len(api.gets) == 2, str(api.gets))
    check("pagination prunes 99 superseded images",
          "would delete 99 artifacts" in out, out)


def test_age_boundary(prune):
    arts = [art(41, "rootfs-logs", 6.9), art(42, "rootfs-logs", 7.1)]
    api = FakeAPI([arts])
    rc, out, err = run_tool(prune, api, ["--delete"])
    check("boundary exit 0", rc == 0, err)
    deleted = [int(u.rsplit("/", 1)[1]) for u in api.deletes]
    check("boundary keeps 6.9d logs", 41 not in deleted, str(deleted))
    check("boundary prunes 7.1d logs", deleted == [42], str(deleted))


def test_age_days(prune):
    check("age_days 30d ago is ~30", 29 < prune.age_days(iso_days_ago(30)) < 31)
    check("age_days 1d ago is ~1", 0 < prune.age_days(iso_days_ago(1)) < 2)


def test_empty(prune):
    api = FakeAPI([[]])
    rc, out, err = run_tool(prune, api, ["--delete"])
    check("empty exit 0", rc == 0, err)
    check("empty reports 0 artifacts", "0 artifacts" in out, out)
    check("empty deletes nothing", api.deletes == [])
    check("empty would delete 0", "would delete 0 artifacts" in out, out)


def test_repo_flag(prune):
    api = FakeAPI([fixture()])
    rc, out, err = run_tool(prune, api, ["--repo", "other/name"])
    check("repo flag exit 0", rc == 0, err)
    check("repo flag hits that repo",
          api.gets and "/repos/other/name/actions/artifacts" in api.gets[0],
          str(api.gets))


def test_help_subprocess():
    r = subprocess.run([sys.executable, TOOL, "--help"],
                       capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
    check("help exit 0", r.returncode == 0, r.stderr)
    check("help names --delete", "--delete" in r.stdout, r.stdout)


def main():
    prune = load_tool()
    for t in (test_dry_run_policy, test_delete, test_delete_failure,
              test_list_error, test_pagination, test_age_boundary,
              test_age_days, test_empty, test_repo_flag):
        t(prune)
    test_help_subprocess()
    print("%d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
