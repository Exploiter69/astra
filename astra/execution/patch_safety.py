"""Execution patch safety helpers."""
from pathlib import Path
import ast
import py_compile
import re

# Header lines that can appear between "diff --git" and a hunk's "@@" line —
# never part of a hunk body, so sanitize_patch must not touch them even
# while "in_hunk" bookkeeping is being reset around them.
_PATCH_FILE_HEADER_PREFIXES = (
    "diff --git", "index ", "--- ", "+++ ",
    "new file mode", "deleted file mode", "similarity index",
    "rename from", "rename to", "copy from", "copy to",
    "old mode", "new mode", "Binary files",
)

HUNK_BODY_HEADER = re.compile(r'^@@ -\d+(,\d+)? \+\d+(,\d+)? @@')


def extract_patched_python_files(patch_content: str) -> list[Path]:
    """Pull the post-patch file paths out of a unified diff's '+++ b/...'
    lines, filtered to .py files that still exist (skips deleted files)."""
    paths = []
    for match in re.finditer(r'^\+\+\+ b/(.+)$', patch_content, re.MULTILINE):
        candidate = match.group(1).strip()
        if candidate == '/dev/null':
            continue  # file was deleted by this patch
        p = Path(candidate)
        if p.suffix == '.py' and p.exists():
            paths.append(p)
    return paths


def sanitize_patch(patch_content: str) -> str:
    """Repair the #1 cause of 'corrupt patch' on clipboard-pasted diffs:
    an unchanged blank line inside a hunk must be encoded as a single
    space (' '), but terminal/clipboard/markdown pipelines routinely
    strip trailing whitespace, collapsing it to an empty string. git
    apply then can't classify the line and aborts. This restores the
    required leading marker without touching any line's actual content."""
    # str.split("\n") can't tell "the string is simply \n-terminated" apart
    # from "there's a genuine blank line at the end" — both produce a
    # trailing "" element. Strip exactly one trailing newline (the string
    # terminator) first so a real trailing blank line (from "\n\n") still
    # shows up as "", but mere \n-termination doesn't spuriously synthesize
    # a bogus blank hunk line. That bogus line silently padded the hunk
    # body on modify patches (masked by `--recount`) and broke file-creation
    # patches outright ("depends on old contents"), since a new file can't
    # have a context line at all.
    had_trailing_newline = patch_content.endswith("\n")
    body = patch_content[:-1] if had_trailing_newline else patch_content
    lines = body.split("\n")
    out = []
    in_hunk = False

    for line in lines:
        if line.startswith(_PATCH_FILE_HEADER_PREFIXES):
            in_hunk = False
            out.append(line)
            continue

        if HUNK_BODY_HEADER.match(line):
            in_hunk = True
            out.append(line)
            continue

        if in_hunk:
            if line == "":
                out.append(" ")
            elif line[0] not in (" ", "+", "-", "\\"):
                out.append(" " + line)
            else:
                out.append(line)
        else:
            out.append(line)

    result = "\n".join(out)
    if not result.endswith("\n"):
        result += "\n"
    return result

def run_syntax_preflight(patch_content: str) -> bool:
    """Compile-check every .py file the patch touched. Returns False if any
    of them fail to compile — this only validates Python files; anything
    else the patch touched isn't covered by this check."""
    # Deferred import: core.legacy imports this module at load time, so a
    # top-level import of UI here would be circular. UI only needs to exist
    # by the time this function is actually called, well after both modules
    # have finished loading.
    from ..core.legacy import UI

    py_files = extract_patched_python_files(patch_content)
    if not py_files:
        return True

    failures = []
    for f in py_files:
        try:
            py_compile.compile(str(f), doraise=True)
        except py_compile.PyCompileError as e:
            failures.append((f, str(e)))

    if failures:
        UI.error(f"Syntax check FAILED on {len(failures)} of {len(py_files)} Python file(s):")
        for f, err in failures:
            print(f"    {f}: {err.splitlines()[-1] if err else 'compile error'}")
        UI.info("The patch is already applied. Run 'python astra.py rollback' to undo it.")
        return False

    UI.success(f"{len(py_files)} Python file(s) checked, syntax OK.")
    return True
