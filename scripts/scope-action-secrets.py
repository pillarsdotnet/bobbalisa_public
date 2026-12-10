#!/usr/bin/env python3
# Copyright (c) 2026 Robert August Vincent II <pillarsdotnet@gmail.com>
"""Move an owner-wide Actions secret down to only the repositories that use it.

WHY. A secret stored at the owner level is readable by a workflow in EVERY
repository that owner has. On this forge that was 52 repositories for a token
with `write:package` on the Debian registry the whole fleet installs from, and
for a token that can push to the GitHub mirrors. The HashiCorp CI compromise
of 5 December 2026 turned on exactly this: a credential readable from a
workflow that the attacker got to run, on a branch nobody protected, because
the secret's scope was wider than its use.

Forgejo 17 has no deployment environments, so the finest granularity available
is per repository. That is the whole of what this does: write the same value
into each repository that actually references the name, prove every one of
them has it, and only then delete the owner-wide copy.

THE VALUE NEVER REACHES THE COMMAND LINE. It is read from the environment and
handed to curl-equivalent code through a request body, so it does not appear
in `ps`, in a shell history, or in this script's own output. Nothing here
prints a secret, and `--plan`, the default, writes nothing at all.

Usage:

    export FORGEJO_API_TOKEN=...        # needs write:repository, and
                                        # write:user for --delete-owner-wide
    export REGISTRY_TOKEN_VALUE=...     # the values themselves, e.g. from
    export MIRROR_TOKEN_VALUE=...       #   $(op read op://...)

    scripts/scope-action-secrets.py                      # plan only
    scripts/scope-action-secrets.py --apply
    scripts/scope-action-secrets.py --verify
    scripts/scope-action-secrets.py --delete-owner-wide

Rotating these tokens is a separate and better step: this copies the value you
already have, so a token that was readable from 52 repositories has been
readable from 52 repositories. Scope first so the blast radius stops growing,
then rotate.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.request

# The secrets to scope, and the environment variable each value comes from.
SECRETS = {
    "REGISTRY_TOKEN": "REGISTRY_TOKEN_VALUE",
    "MIRROR_TOKEN": "MIRROR_TOKEN_VALUE",
}

HTTP_OK = 200
HTTP_CREATED = 201
HTTP_NO_CONTENT = 204
WROTE = (HTTP_CREATED, HTTP_NO_CONTENT)
GIT = "/usr/bin/git"
WATCHED_PREFIXES = (".forgejo/workflows/", ".forgejo/actions/",
                    ".github/workflows/", ".github/actions/")
DELETED = (HTTP_OK, HTTP_NO_CONTENT)


def remote_name(checkout: pathlib.Path) -> str:
    """Return the repository's name on the forge, not the directory's.

    Measured the hard way on 2026-12-10: the checkout called
    "oauth2-proxy-debian" is "pillarsdotnet/oauth2-proxy" on the forge, so a
    run that took the directory name got one HTTP 404 among 38 writes and
    would have left that repository without its own copy of the secret. A
    local directory is named by whoever cloned it; only the remote knows what
    the forge calls it.
    """
    try:
        # S603/S607: a fixed absolute path and a fixed argument list. The only
        # value from outside is a directory this script globbed itself, passed
        # as an argument to -C rather than interpolated into a shell command.
        url = subprocess.run(  # noqa: S603
            [GIT, "-C", str(checkout), "remote", "get-url", "origin"],
            capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return checkout.name
    return url.rstrip("/").removesuffix(".git").rpartition("/")[2] or checkout.name


def find_users_on_forge(forge: Forge, names: list[str], workers: int) -> dict[str, set[str]]:
    """Which repositories reference each secret, ACCORDING TO THE FORGE.

    This replaced a scan of the local checkouts on 2026-12-10, after that scan
    was measured wrong in three separate ways against the same estate:

      * a checkout's directory name is not the repository's name - the
        directory "oauth2-proxy-debian" is "oauth2-proxy" on the forge, which
        cost one HTTP 404 in 38 writes;
      * one checkout's origin named a repository that no longer exists, so the
        list carried an entry for nothing;
      * two repositories that use these secrets are not checked out here at
        all, and a list that omits them would have had the owner-wide copy
        deleted out from under their workflows.

    The local checkouts remain useful as a cross-check, which is what
    find_users is for now, but the forge is what actually runs the workflows
    and so it is what decides.
    """
    repos = forge.list_repos()
    patterns = {n: re.compile(r"secrets\." + re.escape(n) + r"\b") for n in names}
    found: dict[str, set[str]] = {n: set() for n in names}

    def scan(repo: str) -> tuple[str, set[str]]:
        hits = set()
        for path in forge.workflow_files(repo):
            body = forge.raw(repo, path)
            hits |= {n for n, pat in patterns.items() if pat.search(body)}
        return repo, hits

    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        for repo, hits in pool.map(scan, repos):
            for n in hits:
                found[n].add(repo)
    return found


def find_users(src: pathlib.Path, name: str) -> set[str]:
    """Repositories whose workflows reference `secrets.<name>`.

    Read from the local checkouts rather than from the forge, so that the list
    is auditable against the files under review and needs no API call to
    produce. A repository that is not checked out here is reported rather than
    silently left out: leaving one out would mean a workflow that stops being
    able to publish the moment the owner-wide copy is deleted.
    """
    pattern = re.compile(r"secrets\." + re.escape(name) + r"\b")
    users = set()
    for pattern_glob in ("*/.forgejo/workflows/*.yml", "*/.github/workflows/*.yml"):
        for workflow in src.glob(pattern_glob):
            if pattern.search(workflow.read_text(errors="replace")):
                users.add(remote_name(src / workflow.parts[-4]))
    return users


class Forge:
    """The subset of Forgejo's Actions-secrets API this needs."""

    def __init__(self, base: str, owner: str, token: str) -> None:
        """Hold the API root, the owner whose repositories to write, and a token."""
        self.base = base.rstrip("/") + "/api/v1"
        self.owner = owner
        self.token = token

    def _call(
        self, method: str, path: str, body: dict | None = None,
    ) -> tuple[int, object]:
        data = json.dumps(body).encode() if body is not None else None
        # S310: the URL is self.base plus a fixed path, built here rather
        # than taken from anything a remote returned.
        request = urllib.request.Request(  # noqa: S310
            self.base + path, data=data, method=method,
            headers={
                "Authorization": f"token {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            # S310: the URL is built from --forge plus a fixed path, not from
            # anything a remote returned, and this tool exists to talk to that
            # one host.
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                raw = response.read()
                if not raw:
                    return response.status, None
                # NOT EVERY ENDPOINT RETURNS JSON. /raw/<path> serves the
                # file's own bytes, which for a workflow is YAML, and
                # json.loads on it raised before this was handled. Decode what
                # parses and hand back text for what does not, rather than
                # deciding by endpoint and getting it wrong on the next one.
                try:
                    return response.status, json.loads(raw)
                except json.JSONDecodeError:
                    return response.status, raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            # Deliberately NOT returning the body: a 4xx from a secrets
            # endpoint has been known to echo the request, and this script
            # must not be the thing that puts a token in a terminal.
            return error.code, None

    def put_repo_secret(self, repo: str, name: str, value: str) -> int:
        """Create or replace one repository's copy of a secret."""
        status, _ = self._call(
            "PUT", f"/repos/{self.owner}/{repo}/actions/secrets/{name}",
            {"data": value})
        return status

    def list_repo_secrets(self, repo: str) -> list[str]:
        """Names, never values, of the secrets a repository holds."""
        status, body = self._call(
            "GET", f"/repos/{self.owner}/{repo}/actions/secrets")
        if status != HTTP_OK or not isinstance(body, list):
            return []
        return [entry.get("name", "") for entry in body]

    def list_repos(self) -> list[str]:
        """Every repository the owner has on the forge, paged."""
        repos: list[str] = []
        page = 1
        while True:
            status, body = self._call(
                "GET", f"/user/repos?limit=50&page={page}")
            if status != HTTP_OK or not isinstance(body, list) or not body:
                return repos
            repos += [r["name"] for r in body if isinstance(r, dict) and "name" in r]
            page += 1

    def workflow_files(self, repo: str) -> list[str]:
        """Workflow and composite-action paths on the repository's default branch.

        One tree call per repository rather than a directory listing per
        candidate path: a repository may have any of four directories, and
        most have one.
        """
        status, body = self._call(
            "GET", f"/repos/{self.owner}/{repo}/git/trees/HEAD?recursive=true")
        if status != HTTP_OK or not isinstance(body, dict):
            return []
        return [e["path"] for e in body.get("tree", [])
                if isinstance(e, dict) and e.get("type") == "blob"
                and e.get("path", "").startswith(WATCHED_PREFIXES)
                and e.get("path", "").endswith((".yml", ".yaml"))]

    def raw(self, repo: str, path: str) -> str:
        """One file's contents from the default branch."""
        status, body = self._call("GET", f"/repos/{self.owner}/{repo}/raw/{path}")
        return body if status == HTTP_OK and isinstance(body, str) else ""

    def list_owner_secrets(self) -> list[str] | None:
        """Names of the owner-level secrets, or None if they could not be read.

        None and "none" are different answers and were being conflated: a
        token scoped to write:repository gets 403 here, which this reported as
        an empty list, which printed as "none" - exactly the reassuring
        sentence somebody would read as "already retired" while both were
        still in the database.
        """
        status, body = self._call("GET", "/user/actions/secrets")
        if status != HTTP_OK or not isinstance(body, list):
            return None
        return [entry.get("name", "") for entry in body]

    def delete_owner_secret(self, name: str) -> int:
        """Remove one owner-level secret, once every repository has its own."""
        status, _ = self._call("DELETE", f"/user/actions/secrets/{name}")
        return status


def parse_args() -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--forge", default="https://forgejo.bobbalisa.org")
    parser.add_argument("--owner", default="pillarsdotnet")
    parser.add_argument(
        "--src", type=pathlib.Path,
        default=pathlib.Path.home() / "src" / "forgejo",
        help="directory of repository checkouts to read the workflows from")
    parser.add_argument("--apply", action="store_true",
                        help="write the per-repository secrets")
    parser.add_argument("--verify", action="store_true",
                        help="check every user repository holds its secrets")
    parser.add_argument(
        "--delete-owner-wide", action="store_true",
        help="delete the owner-level copies; refuses unless verify passes")
    # 12 workers: these are network round trips to one host, and the rule in
    # this estate is that network fan-out over a list is a thread pool rather
    # than a for loop. 52 repositories at ~0.4 s each is 20 s serial.
    parser.add_argument("--workers", type=int, default=12)
    # ONE SECRET AT A TIME, because the two have different custodians. The
    # Forgejo token can be minted on the forge itself with no password and no
    # browser; the GitHub mirror token is a PAT that only github.com can
    # issue. Without this flag a run that has one value and not the other
    # fails before it writes anything, which made the half that was possible
    # wait on the half that was not.
    parser.add_argument(
        "--secret", action="append", choices=sorted(SECRETS), metavar="NAME",
        help="limit the run to this secret; repeatable, default all")
    return parser.parse_args()


def write_secrets(
    forge: Forge, plans: dict[str, list[str]], workers: int,
) -> list[str]:
    """Write each secret into every repository that references it."""
    failures = []
    for name, repos in plans.items():
        value = os.environ.get(SECRETS[name], "")
        if not value:
            print(f"{SECRETS[name]} is not set, so {name} was skipped.",  # noqa: T201
                  file=sys.stderr)
            failures.append(name)
            continue
        print(f"writing {name} to {len(repos)} repositories")  # noqa: T201

        # The bound defaults are not decoration: without them the closure
        # would read `name` and `value` from the enclosing loop, and a future
        # edit that stopped consuming the iterator inside this iteration would
        # silently write the wrong secret everywhere.
        def put(repo: str, name: str = name, value: str = value) -> tuple[str, int]:
            return repo, forge.put_repo_secret(repo, name, value)

        with concurrent.futures.ThreadPoolExecutor(workers) as pool:
            results = list(pool.map(put, repos))
        for repo, status in results:
            if status not in WROTE:
                print(f"  FAILED {repo}: HTTP {status}", file=sys.stderr)  # noqa: T201
                failures.append(f"{name}@{repo}")
        print(f"  {sum(1 for _, s in results if s in WROTE)} ok")  # noqa: T201
    return failures


def verify_secrets(
    forge: Forge, plans: dict[str, list[str]], workers: int,
) -> bool:
    """Report any repository that references a secret but does not hold it."""
    wanted = sorted({repo for repos in plans.values() for repo in repos})
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        have = dict(pool.map(
            lambda repo: (repo, set(forge.list_repo_secrets(repo))), wanted))
    verified = True
    for name, repos in plans.items():
        missing = [repo for repo in repos if name not in have.get(repo, ())]
        if missing:
            verified = False
            print(f"{name} is MISSING from: {' '.join(missing)}",  # noqa: T201
                  file=sys.stderr)
        else:
            print(f"{name}: present in all {len(repos)} repositories")  # noqa: T201
    return verified


def retire_owner_copies(
    forge: Forge, names: list[str], *, verified: bool,
) -> bool:
    """Delete the owner-level copies, but only once every repository has its own."""
    if not verified:
        print("\nRefusing to delete the owner-wide copies while a "  # noqa: T201
              "repository is missing its own: that would break the next "
              "run of its workflow.", file=sys.stderr)
        return False
    for name in names:
        status = forge.delete_owner_secret(name)
        state = "deleted" if status in DELETED else f"HTTP {status}"
        print(f"owner-wide {name}: {state}")  # noqa: T201
    return True


def build_plans(
    forge: Forge, args: argparse.Namespace, wanted: list[str], *, acting: bool,
) -> dict[str, list[str]]:
    """Decide which repositories get which secret, and say where that came from."""
    if not acting:
        # Plan mode takes no credential, so it can only read what is on disk.
        # Saying so matters: the two lists were measured to differ.
        print("Plan read from the LOCAL CHECKOUTS, which is not what the "  # noqa: T201
              "forge runs. An --apply run reads the forge instead.\n")
        return {name: sorted(find_users(args.src, name)) for name in wanted}

    found = find_users_on_forge(forge, wanted, args.workers)
    for name in wanted:
        only_local = sorted(find_users(args.src, name) - found[name])
        if only_local:
            print(f"{name}: the local checkouts also name "  # noqa: T201
                  f"{' '.join(only_local)}, which the forge does not - a "
                  f"renamed or deleted repository. Not written.",
                  file=sys.stderr)
    return {name: sorted(found[name]) for name in wanted}


def report_owner_secrets(forge: Forge) -> None:
    """Say what is still stored at the owner level, or that it cannot be read."""
    owner_secrets = forge.list_owner_secrets()
    if owner_secrets is None:
        state = "NOT READABLE with this token, which needs read:user"
    else:
        state = ", ".join(owner_secrets) or "none"
    print(f"owner-level secrets on the forge: {state}\n")  # noqa: T201


def main() -> int:
    """Plan, write, verify, and finally retire the owner-wide copies."""
    args = parse_args()
    acting = args.apply or args.verify or args.delete_owner_wide
    token = os.environ.get("FORGEJO_API_TOKEN", "")
    # Plan mode deliberately needs no credential: the lists come from the
    # workflow files, so they can be reviewed before anything is handed a
    # token.
    if acting and not token:
        print("FORGEJO_API_TOKEN is not set.", file=sys.stderr)  # noqa: T201
        return 2
    if not args.src.is_dir():
        print(f"{args.src} is not a directory.", file=sys.stderr)  # noqa: T201
        return 2

    forge = Forge(args.forge, args.owner, token)
    wanted = args.secret or sorted(SECRETS)

    plans = build_plans(forge, args, wanted, acting=acting)

    if acting:
        report_owner_secrets(forge)
    for name, repos in plans.items():
        print(f"{name}: referenced by {len(repos)} repositories")  # noqa: T201
        print("   " + " ".join(repos) + "\n")  # noqa: T201

    if not acting:
        print("Plan only; nothing was written. Re-run with --apply.")  # noqa: T201
        return 0

    if args.apply:
        failures = write_secrets(forge, plans, args.workers)
        if failures:
            print(f"\n{len(failures)} write(s) failed; nothing else will run.",  # noqa: T201
                  file=sys.stderr)
            return 1

    verified = True
    if args.verify or args.delete_owner_wide:
        verified = verify_secrets(forge, plans, args.workers)

    if args.delete_owner_wide and not retire_owner_copies(
            forge, list(plans), verified=verified):
        return 1

    return 0 if verified else 1


if __name__ == "__main__":
    sys.exit(main())
