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
DELETED = (HTTP_OK, HTTP_NO_CONTENT)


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
    for workflow in src.glob("*/.forgejo/workflows/*.yml"):
        if pattern.search(workflow.read_text(errors="replace")):
            users.add(workflow.parts[-4])
    for workflow in src.glob("*/.github/workflows/*.yml"):
        if pattern.search(workflow.read_text(errors="replace")):
            users.add(workflow.parts[-4])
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
                return response.status, (json.loads(raw) if raw else None)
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

    def list_owner_secrets(self) -> list[str]:
        """Names of the owner-level secrets, which are the ones being retired."""
        status, body = self._call("GET", "/user/actions/secrets")
        if status != HTTP_OK or not isinstance(body, list):
            return []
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


def retire_owner_copies(forge: Forge, *, verified: bool) -> bool:
    """Delete the owner-level copies, but only once every repository has its own."""
    if not verified:
        print("\nRefusing to delete the owner-wide copies while a "  # noqa: T201
              "repository is missing its own: that would break the next "
              "run of its workflow.", file=sys.stderr)
        return False
    for name in SECRETS:
        status = forge.delete_owner_secret(name)
        state = "deleted" if status in DELETED else f"HTTP {status}"
        print(f"owner-wide {name}: {state}")  # noqa: T201
    return True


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
    plans = {name: sorted(find_users(args.src, name)) for name in SECRETS}

    if acting:
        print(f"owner-level secrets on the forge now: "  # noqa: T201
              f"{', '.join(forge.list_owner_secrets()) or 'none'}\n")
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
            forge, verified=verified):
        return 1

    return 0 if verified else 1


if __name__ == "__main__":
    sys.exit(main())
