from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

from ..security.command_policy import allowed_unattended


def run_safe_command(
    command: str,
    cwd: Path,
    timeout: int = 300,
) -> tuple[bool, str]:
    if not allowed_unattended(command):
        return False, "Command is not in Astra 3.5 unattended allow-list."

    try:
        argv = shlex.split(command, posix=True)
        result = subprocess.run(
            argv,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        output = (result.stdout or "") + (result.stderr or "")
        return result.returncode == 0, output

    except subprocess.TimeoutExpired as exc:
        output = (
            (exc.stdout or "") + (exc.stderr or "")
            if isinstance(exc.stdout, str)
            else ""
        )
        return False, output + f"\n[timeout after {timeout}s]"

    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
