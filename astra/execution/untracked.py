from pathlib import Path


def build_untracked_section(ctx, root: Path = Path(".")) -> str:
    from ..core.legacy import UI

    untracked = ctx.env.git.untracked_files(root)
    if not untracked:
        return ""

    parts = ["\n=== NEW / UNTRACKED FILES (not in git diff) ==="]

    for path in untracked:
        if not path.is_file():
            continue
        if path.name in ctx.storage.OWN_FILES:
            continue
        if path.suffix in ctx.storage.EXCLUDE_EXTS:
            continue
        if ctx.storage.is_secret_file(path):
            UI.warn(
                f"Skipping potential secret file (untracked): {path}"
            )
            continue

        parts.append(f"\n---- NEW FILE: {path} ----")

        try:
            parts.append(
                path.read_text(
                    encoding="utf-8",
                    errors="replace",
                )
            )
        except Exception as err:
            parts.append(f"[Error reading file: {err}]")

    return "\n".join(parts)
