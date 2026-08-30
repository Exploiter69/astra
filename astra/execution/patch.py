from pathlib import Path
from typing import Optional
import difflib
import re

from ..models.artifacts import FileArtifact


def _clean_path(value: str) -> Optional[str]:
    value = value.strip().strip("`").strip()
    value = value.replace("\\", "/")
    if (
        not value
        or value.startswith("/")
        or value.startswith("~")
        or re.match(r"^[A-Za-z]:/", value)
    ):
        return None
    p = Path(value)
    if ".." in p.parts:
        return None
    return p.as_posix()

def _make_unified_patch(files: list[FileArtifact]) -> tuple[str, list[str]]:
    """Turn complete-file artifacts into a git-applicable unified diff.

    Existing files are diffed against their current contents. New files and
    deletions use /dev/null. No model content is written before git apply --check.
    """
    chunks = []
    warnings = []
    for artifact in files:
        path = _clean_path(artifact.path)
        if not path:
            warnings.append(f"Rejected unsafe path: {artifact.path!r}")
            continue
        target = Path(path)
        exists = target.exists()
        if exists and target.is_dir():
            warnings.append(f"Rejected directory target: {path}")
            continue
        old = target.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True) if exists else []
        new = artifact.content.splitlines(keepends=True)
        if artifact.operation == "delete":
            if not exists:
                warnings.append(f"Delete target does not exist: {path}")
                continue
            new = []
        if artifact.operation == "create" and exists:
            warnings.append(f"Create target already exists; treating as modify: {path}")
        if old == new:
            warnings.append(f"No changes detected: {path}")
            continue
        fromfile = f"a/{path}" if exists else "/dev/null"
        tofile = f"b/{path}" if new else "/dev/null"
        chunk = list(difflib.unified_diff(old, new, fromfile=fromfile, tofile=tofile, n=max(len(old), len(new))))
        if chunk:
            # git apply needs an explicit "diff --git" line to delimit where
            # one file's patch ends and the next begins. Without it, a
            # concatenated multi-file patch is ambiguous to parse — even two
            # plain single-line modifications back to back fail with
            # "patch does not apply", not just the new-file case.
            chunks.append(f"diff --git a/{path} b/{path}\n")
            # A "new file mode"/"deleted file mode" line is likewise needed
            # once a patch has more than one "diff --git" section: without
            # it, git apply cannot reliably tell a create/delete's /dev/null
            # side apart from an ordinary file in a later section, and fails
            # with a confusing "dev/null: No such file or directory" — even
            # when every individual section is well-formed on its own.
            if not exists:
                chunks.append("new file mode 100644\n")
            elif not new:
                chunks.append("deleted file mode 100644\n")
            chunks.extend(chunk)
    return "".join(chunks), warnings
