"""Parse every docstring in the gqlalchemy package as Google style and fail on warnings.

The docs build renders the API reference from these docstrings with mkdocstrings and griffe,
but Zensical doesn't report griffe's parsing warnings (for example an `Args:` entry for a
parameter that isn't in the signature, or a section griffe can't read). This script reports
them and exits with 1 if there are any. Missing docstrings are checked by ruff (the D1 rules).

Usage: uv run --group docs python scripts/check_docstrings.py
"""

import logging
import sys
from pathlib import Path

import griffe

ROOT = Path(__file__).resolve().parent.parent
# The same modules the API reference leaves out (see zensical.toml).
EXCLUDED = ("gqlalchemy.query_modules",)


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _parse_docstrings(obj: griffe.Object) -> None:
    if obj.path.startswith(EXCLUDED):
        return
    if obj.docstring:
        _ = obj.docstring.parsed
    for member in obj.members.values():
        if not member.is_alias:
            _parse_docstrings(member)


def main() -> int:
    collector = _Collector()
    logging.getLogger("griffe").addHandler(collector)
    logging.getLogger("griffe").propagate = False
    package = griffe.load("gqlalchemy", search_paths=[str(ROOT)], docstring_parser="google")
    _parse_docstrings(package)
    for message in sorted(set(collector.messages)):
        print(message)
    if collector.messages:
        print(f"{len(set(collector.messages))} docstring warning(s)", file=sys.stderr)
        return 1
    print("No docstring warnings.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
