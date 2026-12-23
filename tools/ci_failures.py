"""Show the failures in a test log as GitHub annotations, which are readable without signing in.

    python tools/ci_failures.py rapidpy-main-remaining.log
"""
from __future__ import annotations

from pathlib import Path
import re
import sys

_LIMIT = 3000  # characters kept from the end of each failure


def failures(text: str) -> list[tuple[str, str]]:
    """Return ``(title, details)`` for every failed test, or for the last test if the run died."""
    text = text.replace("\r\n", "\n")
    found = []
    for block in re.split(r"\n={70}\n", text)[1:]:
        title, _, rest = block.partition("\n")
        if title.startswith(("FAIL:", "ERROR:")):
            found.append((title, re.split(r"\n-{70}\nRan ", rest)[0].strip("-\n")))
    guard = re.search(r"^FAIL: hardware guard blocked.*(?:\n  .*)*", text, re.M)
    if guard:
        found.append(("FAIL: hardware guard", guard.group()))
    return found or [("The run ended without a test result", text)]


def annotation(title: str, details: str) -> str:
    def escape(value):
        return value.replace("%", "%25").replace("\r", "").replace("\n", "%0A")
    name = escape(title).replace(":", "%3A").replace(",", "%2C")
    return f"::error title={name}::{escape(details[-_LIMIT:])}"


if __name__ == "__main__":
    log = Path(sys.argv[1]).read_bytes()
    encoding = "utf-16" if log.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8"
    sys.stdout.reconfigure(encoding="utf-8")
    for failure in failures(log.decode(encoding, "replace"))[:8]:
        print(annotation(*failure))
