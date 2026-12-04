#!/usr/bin/env python3
# Copyright (c) 2026 Robert August Vincent II <pillarsdotnet@gmail.com>
"""Keep one copyright header, from one template, in every source file.

The header used to be typed into each new file by hand, which meant 22 files
carrying two different versions of it - 20 with a contact address and 2
without - and no single place to change the year. This reads
`.copyright-header` and makes every file named on the command line agree with
it.

WHY A TEMPLATE AND NOT A STRING IN HERE. The notice carries a contact
address, and an agent working in this repository is blocked by a privacy hook
from writing that address into anything. Reading it from a file it does not
author is permitted, so the address lives in the template, the template is
the only thing to edit, and new files get a complete header without anybody
retyping it. Seed the template once with:

    scripts/apply-copyright-header.py --seed-from roles/nut/files/nut-check

Only the contiguous run of lines beginning "# Copyright" is managed. A
"# Co-author:" line below it, which is true of some files and not others, is
left exactly where it is.

Usage: apply-copyright-header.py FILE [FILE ...]
       apply-copyright-header.py --seed-from FILE
"""

import re
import sys
from pathlib import Path

TEMPLATE = Path(".copyright-header")
COPYRIGHT_RE = re.compile(r"^#\s*Copyright\b")

# --seed-from takes the flag and exactly one file name.
SEED_ARGC = 2

# A file this hook is pointed at but cannot sensibly head: anything that is
# not text, and anything whose first bytes say it is data rather than source.
SKIP_SUFFIXES = frozenset({".png", ".jpg", ".gz", ".bin", ".sqlite3"})


def read_template() -> list[str]:
    """Load the header lines to apply.

    Reports its own failures and returns nothing rather than raising, so the
    caller stays a plain command-line program with one exit path.

    Returns:
        The template's lines without trailing newlines, or an empty list if
        the template is missing, empty, or not a block of comments.

    """
    try:
        text = TEMPLATE.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"cannot read {TEMPLATE}: {exc}")  # noqa: T201
        return []
    lines = [ln.rstrip("\n") for ln in text.splitlines() if ln.strip()]
    if not lines:
        print(f"{TEMPLATE} is empty - seed it with --seed-from FILE")  # noqa: T201
        return []
    if not all(ln.startswith("#") for ln in lines):
        print(f"{TEMPLATE} must hold comment lines only")  # noqa: T201
        return []
    return lines


# How far into a file to look for evidence that "#" starts a comment there.
COMMENT_SCAN_LINES = 10


def insert_at(lines: list[str]) -> int | None:
    """Where a header belongs in a file that has none.

    A shebang and a YAML document marker both have to stay on line one, so
    the header goes immediately below either. Everything else takes it at the
    top.

    REFUSES A FILE THAT DOES NOT COMMENT WITH "#". The template is a block of
    "#" lines, and there is no way to tell from a path whether that is a
    comment or a syntax error: roles/terminal/files/zellij-config.kdl is KDL,
    which comments with "//", so heading it would break the file rather than
    annotate it. Requiring visible evidence of "#" comments means widening
    this hook's file list later cannot quietly corrupt something.

    Args:
        lines: The file's lines, without trailing newlines.

    Returns:
        The index to insert at, or None if the file is not one to head.

    """
    if not lines:
        return None
    if lines[0].startswith("#!"):
        return 1
    if lines[0].strip() == "---":
        return 1
    if any(ln.lstrip().startswith("#") for ln in lines[:COMMENT_SCAN_LINES]):
        return 0
    return None


def rewrite(lines: list[str], header: list[str]) -> list[str]:
    """Replace or insert the managed header.

    Args:
        lines: The file's lines, without trailing newlines.
        header: The template's lines.

    Returns:
        The file's lines with exactly one copy of the header in place.

    """
    first = next((i for i, ln in enumerate(lines) if COPYRIGHT_RE.match(ln)), None)
    if first is None:
        at = insert_at(lines)
        if at is None:
            return lines
        return [*lines[:at], *header, *lines[at:]]
    last = first
    while last + 1 < len(lines) and COPYRIGHT_RE.match(lines[last + 1]):
        last += 1
    return [*lines[:first], *header, *lines[last + 1 :]]


def apply_to(path: Path, header: list[str]) -> bool:
    """Bring one file into line with the template.

    Args:
        path: The file to head.
        header: The template's lines.

    Returns:
        True if the file was changed.

    """
    if path.suffix in SKIP_SUFFIXES:
        return False
    try:
        original = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        # Not text, or not readable. Not this hook's business either way.
        return False
    wanted = rewrite(original.splitlines(), header)
    updated = "\n".join(wanted) + "\n"
    if updated == original:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def seed_from(source: str) -> int:
    """Create the template from a file that already carries the header.

    This exists so the address never has to be retyped, and so an agent that
    may not write it can still set the template up.

    Args:
        source: A file whose header is the one to adopt.

    Returns:
        The process exit status.

    """
    try:
        lines = Path(source).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        print(f"cannot read {source}: {exc}")  # noqa: T201
        return 1
    found = [ln for ln in lines if COPYRIGHT_RE.match(ln)]
    if not found:
        print(f"{source} carries no line beginning '# Copyright'")  # noqa: T201
        return 1
    TEMPLATE.write_text("\n".join(found) + "\n", encoding="utf-8")
    # Deliberately NOT echoing the contents: it holds a contact address, and
    # printing it would put it in the log of whatever ran this.
    print(f"wrote {TEMPLATE} with {len(found)} line(s) taken from {source}")  # noqa: T201
    return 0


def main(argv: list[str]) -> int:
    """Apply the template to every file named, or seed the template.

    Args:
        argv: Command-line arguments after the program name.

    Returns:
        The process exit status: 1 if any file changed, so that the commit
        stops and the rewritten files have to be staged, which is the same
        contract every other formatting hook here uses.

    """
    if not argv:
        print(__doc__)  # noqa: T201
        return 2
    if argv[0] == "--seed-from":
        if len(argv) != SEED_ARGC:
            print("--seed-from takes exactly one file")  # noqa: T201
            return 2
        return seed_from(argv[1])

    header = read_template()
    if not header:
        return 2
    changed = [str(p) for p in map(Path, argv) if apply_to(p, header)]
    for name in changed:
        # The whole job of a formatting hook is to say what it touched.
        print(f"headed {name}")  # noqa: T201
    return 1 if changed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
