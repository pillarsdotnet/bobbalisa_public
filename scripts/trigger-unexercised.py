#!/usr/bin/env python3
# Copyright (c) 2026 Robert August Vincent II <pillarsdotnet@gmail.com>
"""Build every package repository whose publishing credential is still unproven.

WHY. Package publishing no longer uses a stored secret. A job that sets
`enable-openid-connect: true` is handed a short-lived id token, and an
authorized integration on the forge trades that token for `write:package`.
Before `REGISTRY_TOKEN` can be deleted, every repository needs one run that
actually went down the new path.

A GREEN RUN DOES NOT SHOW THAT. Several of the publishing scripts check the
registry before building and exit 0 when the version is already there, so a
re-run of an unchanged commit succeeds without ever asking for a credential.
Two mirrors proved exactly that on 18 December 2026: both jobs succeeded, and
neither had anything to upload. The only reliable evidence is in the log -- a
line from the upload loop, which is reachable only through `registry_token`.

So this reads logs, decides which repositories are still unproven, and asks the
forge to build those. With `--watch` it waits and reads the logs again, because
a dispatch that goes green having skipped the upload has proved nothing and
must be reported as such rather than counted.

Evidence older than the conversion proves nothing either: a run from before it
used the stored secret, and its upload lines look identical. Each repository's
conversion commit is found in the local checkout, and a run counts only if that
commit is in its history.

THE TOKEN NEVER REACHES THE COMMAND LINE. It is read from the environment or
prompted for, travels in a request header, and nothing is written until
`GET /user` names the expected owner.

Usage:

    export FORGE_TOKEN=...              # needs write:repository

    tools/trigger-unexercised.py --dry-run        # report, change nothing
    tools/trigger-unexercised.py                  # report, then dispatch
    tools/trigger-unexercised.py --watch 90       # and wait for the verdict
"""

from __future__ import annotations

import argparse
import concurrent.futures
import getpass
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path

import yaml

FORGE = os.environ.get("FORGE_URL", "https://forgejo.bobbalisa.org")
OWNER = os.environ.get("FORGE_OWNER", "pillarsdotnet")
ROOT = Path(os.environ.get("FORGE_SRC", Path.home() / "src" / "forgejo"))

GIT = "/usr/bin/git"
HTTP_OK = 200
HTTP_MULTIPLE_CHOICES = 300

# The scripts that actually hold a credential. A workflow publishes if one of
# its steps runs one of these. Keying on the consumer rather than on a filename
# pattern matters: an earlier sweep keyed on `.forgejo/build-check` and missed
# the three repositories that publish from `mirror.py`, `mirror-shellcheck` and
# `mirror-trivy`, leaving those three with no credential at all.
UPLOADERS = (
    "build-check",
    "registry-upload",
    "mirror-shellcheck",
    "mirror-trivy",
    "mirror.py",
)

# Proof that the upload loop ran, which is the only thing that proves the write.
# Both wordings are in the estate: "  uploaded foo.deb" with "  already present:
# foo.deb", and "uploaded foo.deb to stonking" with "foo.deb is already in
# stonking; leaving it". Log lines carry a timestamp, so nothing here may be
# anchored to the start of a line.
EVIDENCE = re.compile(
    r"already present:"
    r"|; leaving it"
    r"|upload HTTP [0-9]"
    r"|uploaded \S+\.(deb|ddeb|tgz|zst|txt|gz|asc)",
)

# WEAKER, AND REPORTED AS SUCH. Seven repositories exit before the upload when
# the version is already published, so they mint a credential and spend it on a
# package-scope read instead. That proves the forge minted the token, the
# integration matched the job's claims, and the rights came back - everything
# except the write. `mirror.py` only says it minted, which is weaker again, and
# lands in the same bucket rather than in EVIDENCE.
PROBED = re.compile(r"credential: accepted|credential: minted")

# Lines that hold the word "uploaded" and prove nothing: a summary that can read
# "0 deb(s) uploaded", and a checksum complaint.
NOT_EVIDENCE = re.compile(r"deb\(s\) uploaded|round-trip mismatch")

# The script exited before reaching the upload. Worth reporting apart from a
# silent failure: the repository is reachable and the workflow is right, there
# is simply nothing to publish, so the credential stays unproven until upstream
# moves or the script learns to probe it the way `mirror.py` does.
SKIPPED = re.compile(r"nothing to do|already published for|already mirrored")

# What to search a job's log for, in the order most likely to settle it. Each
# term is one request; the search stops at the first that finds evidence, so a
# repository that published costs one call and only a doubtful one costs five.
SEARCH_TERMS = ("uploaded", "already", "credential", "upload HTTP", "nothing to do")


def say(message: str) -> None:
    """Write one line of progress to standard output."""
    print(message)  # noqa: T201


@dataclass(frozen=True)
class Target:
    """A repository that publishes a package, and how it does it."""

    path: Path
    repo: str
    workflow: str
    uploader: str
    oidc: bool
    publishes: bool
    dispatchable: bool
    branch: str
    since: str
    state: str = "unknown"
    note: str = ""


def git(path: Path, *args: str) -> str:
    """Run git in a checkout and return its output, or "" if it failed."""
    done = subprocess.run(  # noqa: S603
        [GIT, "-C", str(path), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.stdout.strip() if done.returncode == 0 else ""


def contains(path: Path, ancestor: str, descendant: str) -> bool:
    """Report whether a commit has another in its history, both being local."""
    if not ancestor or not descendant:
        return False
    done = subprocess.run(  # noqa: S603
        [GIT, "-C", str(path), "merge-base", "--is-ancestor", ancestor, descendant],
        capture_output=True,
        check=False,
    )
    return done.returncode == 0


def conversion_commit(path: Path, uploader: str) -> str:
    """Find the first commit that taught a repository to mint a credential."""
    inside = "mirror.py" if uploader == "mirror.py" else f".forgejo/{uploader}"
    needle = "mint_publishing_token" if uploader == "mirror.py" else "registry_token()"
    log = git(path, "log", "--reverse", "--format=%H", "-S", needle, "--", inside)
    return log.splitlines()[0] if log else ""


def read_workflow(path: Path) -> tuple[str, dict] | None:
    """Return a workflow's text and parsed form, or None if it will not parse."""
    text = path.read_text(encoding="utf-8")
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        say(f"  {path}: will not parse ({exc})")
        return None
    return (text, doc) if isinstance(doc, dict) else None


def publishing_job(doc: dict) -> tuple[str | None, bool]:
    """Name the uploader a workflow runs, and whether its job asks for a token."""
    uploader: str | None = None
    oidc = False
    for job in (doc.get("jobs") or {}).values():
        if not isinstance(job, dict):
            continue
        body = "\n".join(
            str(step.get("run", "")) for step in job.get("steps") or [] if isinstance(step, dict)
        )
        hit = next((name for name in UPLOADERS if name in body), None)
        if hit:
            uploader, oidc = hit, bool(job.get("enable-openid-connect"))
    return uploader, oidc


def triggers_of(doc: dict) -> dict:
    """Return a workflow's triggers, keyed by name."""
    # YAML 1.1 parses an unquoted "on" as the boolean True.
    raw = doc.get("on", doc.get(True)) or {}
    if isinstance(raw, list):
        return {key: {} for key in raw}
    return raw if isinstance(raw, dict) else {}


def target_from(path: Path, workflow: Path) -> Target | None:
    """Build the record for one workflow, or None if it publishes nothing."""
    parsed = read_workflow(workflow)
    if parsed is None:
        return None
    text, doc = parsed
    uploader, oidc = publishing_job(doc)
    if not uploader:
        return None
    triggers = triggers_of(doc)
    push = triggers.get("push") or {}
    branches = push.get("branches") if isinstance(push, dict) else None
    origin = git(path, "remote", "get-url", "origin")
    return Target(
        path=path,
        repo=re.sub(r"^.*/|\.git$", "", origin) or path.name,
        workflow=workflow.name,
        uploader=uploader,
        oidc=oidc,
        # `build-check` publishes only when the workflow sets REGISTRY_SERIES.
        # Four repositories run it purely to prove the package builds and need
        # no credential at all; counting those as unconverted would send
        # somebody looking for a fault that is not there.
        publishes=uploader != "build-check" or "REGISTRY_SERIES" in text,
        dispatchable="workflow_dispatch" in triggers,
        branch=(branches or ["main"])[0],
        since=conversion_commit(path, uploader),
    )


def discover(root: Path) -> tuple[list[Target], list[str]]:
    """Find every local checkout that publishes a package, and how.

    Also returns the repositories holding an upload script that no workflow
    runs. They are harmless, but must not be counted as converted publishers.
    """
    found: list[Target] = []
    orphans: list[str] = []
    for path in sorted(p for p in root.iterdir() if (p / ".git").exists()):
        here = [
            target
            for workflow in sorted((path / ".forgejo" / "workflows").glob("*.y*ml"))
            if (target := target_from(path, workflow)) is not None
        ]
        found += here
        if not here and any(
            (path / name if name == "mirror.py" else path / ".forgejo" / name).exists()
            for name in UPLOADERS
        ):
            orphans.append(path.name)
    return found, orphans


class Forge:
    """The forge's API, with the token confined to one request header."""

    def __init__(self, base: str, token: str) -> None:
        """Hold the base URL and the token to authenticate with."""
        self.base = base.rstrip("/")
        self._token = token

    def _open(self, path: str, method: str, payload: dict | None) -> tuple[int, bytes]:
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Authorization": f"token {self._token}", "Accept": "application/json"}
        if data:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(  # noqa: S310
            f"{self.base}/api/v1{path}",
            data=data,
            headers=headers,
            method=method,
        )
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            return response.status, response.read()

    def get_text(self, path: str) -> tuple[int, str]:
        """GET a path and return its status and body as text."""
        try:
            status, body = self._open(path, "GET", None)
        except urllib.error.HTTPError as exc:
            return exc.code, ""
        except urllib.error.URLError as exc:
            return 0, str(exc)
        return status, body.decode("utf-8", "replace")

    def get_json(self, path: str) -> tuple[int, object]:
        """GET a path and return its status and decoded body."""
        status, text = self.get_text(path)
        if status != HTTP_OK or not text:
            return status, None
        try:
            return status, json.loads(text)
        except ValueError:
            return status, None

    def post(self, path: str, payload: dict) -> tuple[int, str]:
        """POST a path and return its status and whatever the forge said."""
        try:
            status, body = self._open(path, "POST", payload)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")[:120]
        except urllib.error.URLError as exc:
            return 0, str(exc)
        try:
            decoded = json.loads(body) if body else {}
        except ValueError:
            return status, ""
        run = decoded.get("run") if isinstance(decoded, dict) else None
        return status, str(run.get("html_url", "")) if isinstance(run, dict) else ""

    def whoami(self) -> str:
        """Return the login this token belongs to, or "" if it has none."""
        status, body = self.get_json("/user")
        if status == HTTP_OK and isinstance(body, dict):
            return str(body.get("login", ""))
        return ""


def as_list(body: object, key: str) -> list[dict]:
    """Unwrap a forge list, which is sometimes bare and sometimes wrapped."""
    if isinstance(body, list):
        return [item for item in body if isinstance(item, dict)]
    if isinstance(body, dict):
        inner = body.get(key)
        if isinstance(inner, list):
            return [item for item in inner if isinstance(item, dict)]
    return []


def job_verdict(forge: Forge, repo: str, job_id: int) -> str:
    """Say what a job's log shows: the credential used, the upload skipped, or neither.

    The log is asked for filtered, because a nodejs build log is tens of
    megabytes and the interesting part is four lines. A forge without the
    filter answers with an error, and then the whole log is read instead.
    """
    base = f"/repos/{OWNER}/{repo}/actions/jobs/{job_id}/logs"
    skipped = False
    best = ""
    for term in SEARCH_TERMS:
        status, body = forge.get_text(f"{base}?q={urllib.parse.quote(term)}&qi=true")
        if status != HTTP_OK:
            whole, text = forge.get_text(base)
            return verdict_of(text.splitlines()) if whole == HTTP_OK else ""
        found = verdict_of(body.splitlines())
        if found == "proved":
            return found
        # A probe beats a bare skip but loses to an upload, so the remaining
        # terms are still searched rather than returning here.
        best = found if found == "probed" else best
        skipped = skipped or found == "skipped"
    return best or ("skipped" if skipped else "")


def verdict_of(lines: list[str]) -> str:
    """Say what some log lines show about the credential, strongest first."""
    for line in lines:
        if EVIDENCE.search(line) and not NOT_EVIDENCE.search(line):
            return "proved"
    if any(PROBED.search(line) for line in lines):
        return "probed"
    return "skipped" if any(SKIPPED.search(line) for line in lines) else ""


def scan_run(forge: Forge, repo: str, run_id: object) -> str:
    """Read every job of one run and return the strongest verdict in it.

    Every job is read, not only the one whose name looks like a publisher:
    guessing which job uploads is how an earlier audit came back "39 of 40
    green" while counting lint runs.
    """
    _, jobs = forge.get_json(f"/repos/{OWNER}/{repo}/actions/runs/{run_id}/jobs")
    best = ""
    for job in as_list(jobs, "jobs"):
        if job.get("id") is None:
            continue
        seen = job_verdict(forge, repo, int(job["id"]))
        if seen == "proved":
            return seen
        if seen == "probed" or (seen == "skipped" and not best):
            best = seen
    return best


def probe(forge: Forge, target: Target, depth: int) -> Target:
    """Decide whether a repository's publishing credential has been exercised."""
    status, body = forge.get_json(
        f"/repos/{OWNER}/{target.repo}/actions/runs"
        f"?workflow_id={urllib.parse.quote(target.workflow)}&status=success&limit={depth}",
    )
    if status != HTTP_OK:
        return replace(target, state="unreachable", note=f"runs query returned {status}")

    considered = 0
    skipped = False
    probed = ""
    for run in as_list(body, "workflow_runs"):
        # The status filter is the forge's to apply. A failed run is read too
        # if one comes back: a build that uploaded one package and then fell
        # over on another still proves the credential was accepted.
        run_id = run.get("id")
        if run_id is None:
            continue
        if not contains(target.path, target.since, str(run.get("commit_sha", ""))):
            continue
        considered += 1
        seen = scan_run(forge, target.repo, run_id)
        sha = str(run.get("commit_sha", ""))[:8]
        where = f"run #{run.get('index_in_repo')} {sha}"
        if seen == "proved":
            return replace(target, state="exercised", note=where)
        if seen == "probed" and not probed:
            probed = where
        skipped = skipped or seen == "skipped"

    if probed:
        # Accepted as proof for the seven that exit before the upload, and
        # reported apart from a real one so the difference stays visible.
        return replace(target, state="probed", note=f"{probed}, credential read only")
    if considered == 0:
        return replace(target, state="never-ran", note="no successful post-conversion run")
    return replace(
        target,
        state="unproven",
        note="ran, but the upload was skipped" if skipped else "ran, no upload lines",
    )


def authenticate() -> Forge:
    """Build an authenticated client, or exit saying why it could not."""
    token = os.environ.get("FORGE_TOKEN", "")
    if not token and sys.stdin.isatty():
        token = getpass.getpass("Forgejo token (write:repository): ")
    if not token:
        sys.exit("set FORGE_TOKEN, or run this attached to a terminal")
    forge = Forge(FORGE, token)
    del token
    who = forge.whoami()
    if who != OWNER:
        sys.exit(f"the token belongs to {who or 'nobody'!r}, not {OWNER} - refusing to go on")
    say(f"authenticated as {who}")
    return forge


def report(targets: list[Target]) -> list[Target]:
    """Print the state of every repository, worst first, and return the work."""
    order = {"never-ran": 0, "unproven": 1, "unreachable": 2, "probed": 3, "exercised": 4}
    say("")
    for target in sorted(targets, key=lambda t: (order.get(t.state, 9), t.repo)):
        say(f"  {target.state:<12} {target.repo:<24} {target.note}")
    todo = [t for t in targets if t.state in {"never-ran", "unproven"}]
    done = sum(1 for t in targets if t.state == "exercised")
    weak = sum(1 for t in targets if t.state == "probed")
    say(f"\n{done} exercised, {weak} probed, {len(todo)} to build")
    return todo


def dispatch(forge: Forge, todo: list[Target]) -> list[Target]:
    """Ask the forge to run each unproven repository's publishing workflow."""
    sent = []
    for target in todo:
        if not target.dispatchable:
            say(f"  {target.repo}: no workflow_dispatch trigger - push a change instead")
            continue
        code, detail = forge.post(
            f"/repos/{OWNER}/{target.repo}/actions/workflows/{target.workflow}/dispatches",
            {"ref": target.branch, "return_run_info": True},
        )
        say(
            f"  dispatch {target.repo:<24} {target.workflow:<18}"
            f" {target.branch:<14} HTTP {code} {detail}",
        )
        if HTTP_OK <= code < HTTP_MULTIPLE_CHOICES:
            sent.append(target)
    return sent


def watch(forge: Forge, sent: list[Target], minutes: int, depth: int) -> None:
    """Wait for the dispatched runs and read their logs, not their colours."""
    deadline = time.time() + minutes * 60
    pending = {t.repo: t for t in sent}
    say(f"\nwaiting up to {minutes}m for {len(pending)} runs")
    while pending and time.time() < deadline:
        time.sleep(60)
        for repo in list(pending):
            outcome = probe(forge, pending[repo], depth)
            if outcome.state == "exercised":
                say(f"  PROVED   {repo:<24} {outcome.note}")
                del pending[repo]
    for repo in pending:
        say(f"  UNPROVEN {repo:<24} no upload line in a successful run")
    say(f"\n{len(sent) - len(pending)} of {len(sent)} proved")


def parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description="Build what has not published yet.")
    parser.add_argument("--dry-run", action="store_true", help="report only, dispatch nothing")
    parser.add_argument("--depth", type=int, default=5, help="successful runs to read per repo")
    parser.add_argument(
        "--watch",
        type=int,
        metavar="MINUTES",
        default=0,
        help="after dispatching, wait this long and read the logs again",
    )
    parser.add_argument("--only", action="append", default=[], help="limit to these repositories")
    return parser.parse_args()


def main() -> int:
    """Report which credentials are unproven, then build those repositories."""
    args = parse_args()
    targets, orphans = discover(ROOT)
    if args.only:
        wanted = set(args.only)
        targets = [t for t in targets if t.repo in wanted or t.path.name in wanted]

    build_only = [t for t in targets if not t.publishes]
    targets = [t for t in targets if t.publishes]
    say(f"{len(targets)} publishing repositories found under {ROOT}")
    for name in orphans:
        say(f"  {name}: holds an upload script that no workflow runs")
    for target in build_only:
        say(f"  {target.repo}: builds only, no REGISTRY_SERIES - needs no credential")
    for target in [t for t in targets if not t.oidc]:
        say(f"  {target.repo}: PUBLISHES BUT ASKS FOR NO ID TOKEN ({target.workflow})")

    forge = authenticate()
    # Roughly six calls a repository, at about 50 ms each on the LAN: a few
    # hundred round trips, so they go through a pool rather than a loop.
    say(f"reading logs: about {len(targets) * 6} calls, 8 at a time")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        probed = list(pool.map(lambda t: probe(forge, t, args.depth), targets))

    todo = report(probed)
    if not todo or args.dry_run:
        return 0
    sent = dispatch(forge, todo)
    if args.watch and sent:
        watch(forge, sent, args.watch, args.depth)
    return 0


if __name__ == "__main__":
    sys.exit(main())
