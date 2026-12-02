#!/usr/bin/env python3
"""Prune stale GitHub Actions artifacts from albrans1bas-beep/ios-sweet.

  python3 tools/sweet-artifact-prune.py [--delete] [--repo owner/name]

Why this exists: on 2026-12-02 the repo hit GitHub's artifact storage
quota ("Artifact storage quota has been hit" on the qemu-build run
46772303082) and the rootfs runs 46771187791 / 46771389383 then
"succeeded" with zero artifacts — no rootfs-logs, so no screenshots
and no metrics for the watch job. The rootfs-logs upload step has
`continue-on-error: true`, so the quota failure was swallowed and the
step still showed green. The storage was 42.56 GiB, of which ~41 GiB
was seven ~5.9 GiB `ios-rootfs` images from 2026-11-29 — each one a
full rebuild of the previous, all but the newest superseded.

Policy (mirrors the retentions in .github/workflows/rootfs.yml):
  ios-rootfs   keep only the newest one; older images are superseded
               (each rootfs run rebuilds the image from the IPSW, so a
               pruned image is regenerable) and each is ~5.9 GiB
  rootfs-logs  older than 7 days  -> delete
  anything else (xnu-kernel, xnu-buildtree, resolved, ...) is listed
  but never deleted: their retention is not declared anywhere, and
  the kernel artifacts are the only copy of some CI-built kernels.

Dry run by default: lists every artifact, its age and size, and what
would be deleted. Pass --delete to actually delete. Nothing is
deleted that the workflow would not have expired anyway, and the
image is rebuilt from the IPSW on every rootfs run, so a pruned
ios-rootfs is regenerable.

Auth: GH_TOKEN env var if set, else the stored custom.github-pat
surrogate (the same flow as tools in
~/workspace/custom-connectors/custom.github-pat/bin/). The token is
never printed.

Exit codes: 0 ok; 1 API/auth error.
"""
import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

OWNER, REPO = "albrans1bas-beep", "ios-sweet"
API = "https://api.github.com"

# name -> retention days, from .github/workflows/rootfs.yml.
# ios-rootfs has no age rule: only the newest image is kept (see POLICY
# below); the rest are superseded rebuilds.
POLICY = {
    "rootfs-logs": 7,
}
KEEP_NEWEST = {
    "ios-rootfs": 1,
}


def auth_headers():
    """Return auth headers: GH_TOKEN, else the stored PAT surrogate."""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token:
        return {"Authorization": "Bearer " + token}
    sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
    try:
        from dynamic_credentials import add_surrogate_to_request
    except ImportError:
        sys.exit("no GH_TOKEN and the custom.github-pat surrogate is not "
                 "available on this machine")
    return {"_surrogate": add_surrogate_to_request}


def request(method, url, headers, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Accept", "application/vnd.github+json")
    surrogate = headers.pop("_surrogate", None)
    for k, v in headers.items():
        req.add_header(k, v)
    if surrogate is not None:
        surrogate(req, "custom.github-pat", allowed_hosts=["api.github.com"])
    try:
        with urllib.request.build_opener().open(req, timeout=60) as r:
            body = r.read().decode()
            return r.status, json.loads(body) if body.strip() else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:300]
        print(f"API {method} {url} -> {e.code}: {detail}", file=sys.stderr)
        return e.code, None


def list_artifacts(owner, repo, headers):
    """All artifacts, following pagination. Returns a list of dicts."""
    out, page = [], 1
    while True:
        url = (f"{API}/repos/{owner}/{repo}/actions/artifacts"
               f"?per_page=100&page={page}")
        status, data = request("GET", url, dict(headers))
        if status != 200 or data is None:
            sys.exit(1)
        out.extend(data["artifacts"])
        if len(data["artifacts"]) < 100:
            return out
        page += 1


def age_days(created_at):
    dt = datetime.datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    now = datetime.datetime.now(datetime.timezone.utc)
    return (now - dt).total_seconds() / 86400.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=f"{OWNER}/{REPO}")
    ap.add_argument("--delete", action="store_true",
                    help="actually delete (default is a dry run)")
    a = ap.parse_args()
    owner, repo = a.repo.split("/", 1)
    headers = auth_headers()

    arts = list_artifacts(owner, repo, headers)
    total = sum(x["size_in_bytes"] for x in arts)
    print(f"{len(arts)} artifacts, {total / 2**30:.2f} GiB total")
    # Newest-first per name, so the keep-newest rule can find the latest.
    arts.sort(key=lambda x: x["created_at"], reverse=True)
    seen_newest = {}
    to_delete, freed = [], 0
    for x in arts:
        days = age_days(x["created_at"])
        limit = POLICY.get(x["name"])
        keep_n = KEEP_NEWEST.get(x["name"], 0)
        n = seen_newest.get(x["name"], 0)
        seen_newest[x["name"]] = n + 1
        stale = (n >= keep_n and keep_n > 0) or \
            (limit is not None and days > limit)
        mark = "PRUNE" if stale else "keep "
        print(f"{mark} {x['id']:>12} {x['name']:<15} "
              f"{x['size_in_bytes'] / 2**20:8.1f} MiB  {days:5.1f}d  "
              f"run={x['workflow_run']['id']} created={x['created_at'][:10]}")
        if stale:
            to_delete.append(x)
            freed += x["size_in_bytes"]
    print(f"would delete {len(to_delete)} artifacts, "
          f"freeing {freed / 2**30:.2f} GiB")
    if not a.delete:
        print("dry run: pass --delete to delete them")
        return 0
    if not to_delete:
        return 0
    failed = 0
    for x in to_delete:
        url = f"{API}/repos/{owner}/{repo}/actions/artifacts/{x['id']}"
        status, _ = request("DELETE", url, dict(headers))
        if status == 204:
            print(f"deleted {x['id']} {x['name']}")
        else:
            print(f"FAILED to delete {x['id']} {x['name']} (HTTP {status})",
                  file=sys.stderr)
            failed += 1
    if failed:
        print(f"{failed} deletions failed", file=sys.stderr)
        return 1
    print(f"deleted {len(to_delete)} artifacts, freed {freed / 2**30:.2f} GiB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
