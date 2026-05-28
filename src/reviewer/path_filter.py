"""Path filtering with glob include/exclude rules.

Ported from the reference action's ``PathFilter`` (minimatch-based) with the same
semantics, but implemented with an explicit, tested glob->regex translator so the
``**`` behavior is predictable across platforms.

Rule syntax:
- ``src/**/*.py``  -> inclusion rule (only matching files are reviewed)
- ``!**/*.lock``   -> exclusion rule (matching files are dropped)

A file is reviewed when:
    (no inclusion rules exist OR it matches an inclusion rule) AND it matches no exclusion rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


def _translate(pattern: str) -> re.Pattern[str]:
    """Translate a glob pattern (supporting ``**``) into a compiled regex.

    - ``**`` matches across path separators (any number of segments).
    - ``*``  matches any run of characters except ``/``.
    - ``?``  matches a single character except ``/``.
    Other characters are matched literally.
    """
    i = 0
    n = len(pattern)
    out: list[str] = ["^"]
    while i < n:
        c = pattern[i]
        if c == "*":
            # Look for a second '*'.
            if i + 1 < n and pattern[i + 1] == "*":
                # Consume '**'. If followed by '/', also consume it and allow zero segments.
                i += 2
                if i < n and pattern[i] == "/":
                    i += 1
                    out.append("(?:.*/)?")
                else:
                    out.append(".*")
            else:
                i += 1
                out.append("[^/]*")
        elif c == "?":
            i += 1
            out.append("[^/]")
        else:
            i += 1
            out.append(re.escape(c))
    out.append("$")
    return re.compile("".join(out))


@dataclass(frozen=True)
class _Rule:
    pattern: re.Pattern[str]
    exclude: bool


class PathFilter:
    """Decide whether a given file path should be reviewed."""

    def __init__(self, rules: list[str] | None = None) -> None:
        self._rules: list[_Rule] = []
        for raw in rules or []:
            trimmed = raw.strip()
            if not trimmed:
                continue
            if trimmed.startswith("!"):
                self._rules.append(_Rule(_translate(trimmed[1:].strip()), exclude=True))
            else:
                self._rules.append(_Rule(_translate(trimmed), exclude=False))

    def check(self, path: str) -> bool:
        """Return True if ``path`` passes the filters."""
        if not self._rules:
            return True

        # Normalize Windows separators so rules written with '/' still match.
        norm = path.replace("\\", "/")

        included = False
        excluded = False
        inclusion_rule_exists = False

        for rule in self._rules:
            if not rule.exclude:
                inclusion_rule_exists = True
            if rule.pattern.match(norm):
                if rule.exclude:
                    excluded = True
                else:
                    included = True

        return (not inclusion_rule_exists or included) and not excluded
