from __future__ import annotations

import ast
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ASTRA = ROOT / "astra"


def run_tests() -> tuple[bool, str]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=ROOT,
        text=True,
        capture_output=True,
    )
    return result.returncode == 0, (result.stdout or "") + (result.stderr or "")


def scan_legacy_imports() -> dict[str, list[dict[str, str]]]:
    findings: dict[str, list[dict[str, str]]] = defaultdict(list)

    for path in sorted(ASTRA.rglob("*.py")):
        if path == Path(__file__):
            continue

        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue

        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""

                if not module.endswith("core.legacy"):
                    continue

                relative = "." * node.level + module

                for alias in node.names:
                    if alias.name == "*":
                        continue

                    findings[relative].append(
                        {
                            "file": str(path.relative_to(ROOT)),
                            "symbol": alias.name,
                            "alias": alias.asname or alias.name,
                        }
                    )

    return dict(findings)


def scan_legacy_definitions() -> dict[str, list[str]]:
    result: dict[str, list[str]] = defaultdict(list)

    legacy = ASTRA / "core" / "legacy.py"

    try:
        tree = ast.parse(legacy.read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as exc:
        return {"__error__": [str(exc)]}

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            result["definitions"].append(node.name)

    return dict(result)


def classify(symbol: str) -> str:
    name = symbol.lower()

    if any(x in name for x in ("risk", "plan", "action")):
        return "planning"

    if any(x in name for x in ("apply", "checkpoint", "transaction")):
        return "execution"

    if any(x in name for x in ("rollback", "recovery")):
        return "recovery"

    if any(x in name for x in ("project", "validate")):
        return "validation"

    if any(x in name for x in ("autopilot", "auto")):
        return "automation"

    if "detect" in name or "parse" in name:
        return "detection"

    return "core"


def main() -> int:
    print("ASTRA AUTOMATED MIGRATION AUDIT")
    print("=" * 42)

    print("\n[1] REGRESSION GATE")
    ok, output = run_tests()
    print(output.rstrip())

    if not ok:
        print("\nSTOP: baseline tests are failing.")
        return 1

    imports = scan_legacy_imports()
    definitions = scan_legacy_definitions()

    print("\n[2] LEGACY DEPENDENCIES")

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)

    for entries in imports.values():
        for entry in entries:
            grouped[classify(entry["symbol"])].append(entry)

    if not grouped:
        print("No external core.legacy imports found.")
    else:
        for subsystem in sorted(grouped):
            print(f"\n  {subsystem.upper()}")
            for entry in grouped[subsystem]:
                print(
                    f"    {entry['file']}: "
                    f"{entry['symbol']}"
                )

    print("\n[3] LEGACY DEFINITIONS")
    for name in definitions.get("definitions", []):
        print(f"  {name}")

    plan = {
        "baseline": {
            "tests_pass": True,
        },
        "legacy_imports": imports,
        "legacy_definitions": definitions,
        "groups": {
            key: sorted(
                {
                    item["symbol"]
                    for item in value
                }
            )
            for key, value in grouped.items()
        },
    }

    output_path = ROOT / ".astra_migration_plan.json"
    output_path.write_text(
        json.dumps(plan, indent=2, sort_keys=True),
        encoding="utf-8",
    )

    print("\n[4] MACHINE PLAN")
    print(f"  {output_path}")

    print("\n" + "=" * 42)
    print("MIGRATION AUDIT: PASS")
    print("No source files were modified.")
    print("Baseline remains green.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
