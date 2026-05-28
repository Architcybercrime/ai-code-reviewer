"""Parse unified diffs into structured, position-aware models.

GitHub's compare/PR-files API returns a per-file ``patch`` containing only the
``@@`` hunks (no ``--- a/ +++ b/`` headers). We wrap each patch into a minimal
unified diff and parse it with :mod:`unidiff`, then record which NEW-file line
numbers are valid targets for inline review comments.

This replaces the reference action's ``patch_comment_line`` heuristic
(``begin + diff - 1``, which targets the last line of a hunk) with an exact
line->position map, so comments land on the line the model actually flagged.
"""

from __future__ import annotations

from unidiff import PatchSet
from unidiff.errors import UnidiffParseError

from .logging_config import get_logger
from .schemas import DiffHunk, DiffLine, ParsedFile

log = get_logger(__name__)


def parse_file_patch(
    filename: str,
    patch: str | None,
    *,
    status: str = "modified",
    previous_filename: str | None = None,
) -> ParsedFile | None:
    """Parse a single file's GitHub patch into a :class:`ParsedFile`.

    Returns ``None`` when there is nothing reviewable (binary file, or empty patch
    that yields no hunks).
    """
    is_added = status == "added"
    is_removed = status in ("removed", "deleted")
    is_renamed = status == "renamed"

    if patch is None:
        # GitHub omits ``patch`` for binary files (and very large diffs).
        return ParsedFile(
            filename=filename,
            previous_filename=previous_filename,
            is_added=is_added,
            is_removed=is_removed,
            is_renamed=is_renamed,
            is_binary=True,
        )

    old_path = previous_filename or filename
    wrapped = f"--- a/{old_path}\n+++ b/{filename}\n{patch}\n"

    try:
        patch_set = PatchSet(wrapped)
    except UnidiffParseError as exc:
        log.warning("diff_parse_failed", filename=filename, error=str(exc))
        return None

    if not patch_set:
        return None

    patched = patch_set[0]
    hunks: list[DiffHunk] = []
    commentable: set[int] = set()

    for hunk in patched:
        lines: list[DiffLine] = []
        for line in hunk:
            value = line.value.rstrip("\n")
            dl = DiffLine(
                content=value,
                new_lineno=line.target_line_no,
                old_lineno=line.source_line_no,
                is_added=line.is_added,
                is_removed=line.is_removed,
                is_context=line.is_context,
            )
            lines.append(dl)
            # Added and context lines exist on the RIGHT side and are valid
            # targets for inline comments. Removed lines are not.
            if (line.is_added or line.is_context) and line.target_line_no is not None:
                commentable.add(line.target_line_no)

        header = (
            f"@@ -{hunk.source_start},{hunk.source_length} "
            f"+{hunk.target_start},{hunk.target_length} @@"
        )
        hunks.append(
            DiffHunk(
                header=header,
                old_start=hunk.source_start,
                old_count=hunk.source_length,
                new_start=hunk.target_start,
                new_count=hunk.target_length,
                lines=lines,
            )
        )

    if not hunks:
        return None

    return ParsedFile(
        filename=filename,
        previous_filename=previous_filename,
        is_added=is_added,
        is_removed=is_removed,
        is_renamed=is_renamed,
        is_binary=False,
        hunks=hunks,
        commentable_lines=commentable,
    )


def nearest_commentable_line(parsed: ParsedFile, line: int) -> int | None:
    """Snap a model-reported line to the closest valid commentable line.

    The model occasionally reports a line a few off from an added line (e.g. it
    points at a function signature when the real change is one line below). Rather
    than dropping the finding, we snap to the nearest commentable line within a
    small window; if nothing is close, we drop it (return ``None``).
    """
    if line in parsed.commentable_lines:
        return line
    if not parsed.commentable_lines:
        return None
    candidates = sorted(parsed.commentable_lines, key=lambda c: abs(c - line))
    best = candidates[0]
    return best if abs(best - line) <= 3 else None
