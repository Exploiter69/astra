from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent

MIGRATIONS = {
    "astra/planning/risk.py": (
        "from ..core.legacy import _risk_summary_35 as risk_summary",
        "from ..core.risk import risk_summary",
    ),
}


def run_tests() -> bool:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=ROOT,
    )
    return result.returncode == 0


def main() -> int:
    print("ASTRA AUTOMATED MIGRATION")
    print("=" * 40)

    print("[1] Baseline test")
    if not run_tests():
        print("STOP: baseline is not green.")
        return 1

    backup = ROOT / ".astra_migration_backup"
    if backup.exists():
        shutil.rmtree(backup)

    print("[2] Creating rollback snapshot")
    backup.mkdir()

    changed = []

    for relative, (old, new) in MIGRATIONS.items():
        path = ROOT / relative

        if old not in path.read_text(encoding="utf-8"):
            continue

        destination = backup / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)

        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
        changed.append(relative)

    if not changed:
        print("[3] Nothing mechanically safe to migrate yet.")
        return 0

    print("[3] Changed:")
    for item in changed:
        print(f"  {item}")

    print("[4] Regression test")
    if run_tests():
        print("PASS: migration preserved the test suite.")
        return 0

    print("FAIL: restoring snapshot")

    for relative in changed:
        shutil.copy2(
            backup / relative,
            ROOT / relative,
        )

    print("ROLLBACK COMPLETE")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
