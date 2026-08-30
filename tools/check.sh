#!/usr/bin/env bash
set -uo pipefail

fail=0

step() {
    printf '\n==> %s\n' "$1"
}

step "Python compile"
if ! python3 -m compileall -q astra; then
    fail=1
fi

step "pytest"
if ! python3 -m pytest -q; then
    fail=1
fi

step "fixture matrix"
if ! PYTHONPATH="$PWD" python3 tools/run_fixture_matrix.py "$HOME/astra_test_lab"; then
    fail=1
fi

step "import/API smoke test"
if ! python3 - <<'PY2'
import astra
from astra.core.legacy import detect_response
from astra.detection.detector import detect
from astra.detection.shell import classify_command
from astra.planning.normalize import normalize

assert callable(detect_response)
assert callable(detect)
assert callable(classify_command)
assert callable(normalize)

print("OK: core modular detector/planning imports are healthy")
PY2
then
    fail=1
fi

step "legacy detector references"
if grep -R -n -E '_looks_like_shell|_shell_split_top_level|_shell_has_top_level_pipeline|_extract_shell_commands|_shell_command_nodes|_classify_command' \
    astra/core/legacy.py; then
    printf 'FAIL: obsolete detector references remain in legacy.py\n'
    fail=1
else
    printf 'OK: no obsolete detector references in legacy.py\n'
fi

step "legacy compatibility"
if ! python3 - <<'PY'
from astra.core.legacy import detect_response
from astra.detection.detector import detect

samples = [
    "```bash\npytest -q\n```",
    "```bash\nrm -rf build\n```",
]

for text in samples:
    a = detect_response(text)
    b = detect(text)
    assert a.kind == b.kind
    assert [(c.command, c.risk) for c in a.commands] == [(c.command, c.risk) for c in b.commands]

print("OK: legacy compatibility wrapper matches modular detector")
PY
then
    fail=1
fi

printf '\n'
if [ "$fail" -eq 0 ]; then
    printf '========================================\n'
    printf 'ASTRA REGRESSION GATE: PASS\n'
    printf '========================================\n'
else
    printf '========================================\n'
    printf 'ASTRA REGRESSION GATE: FAIL\n'
    printf '========================================\n'
fi

exit "$fail"
