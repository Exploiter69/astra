import subprocess, sys
from pathlib import Path


def test_sanitize_patch_does_not_corrupt_trailing_newline():
    """Regression test: str.split("\\n") on a \\n-terminated string produces
    a trailing "" element that isn't a real line. sanitize_patch was
    treating that artifact as a genuine blank line inside the hunk and
    padding it to " ", corrupting every patch it touched. Masked for
    modify patches by git apply's --recount, but fatal for new-file
    patches ("depends on old contents"), since a new file can't have a
    context line at all."""
    from astra.execution.patch_safety import sanitize_patch

    patch = "--- /dev/null\n+++ b/normal.py\n@@ -0,0 +1 @@\n+print('ok')\n"
    assert sanitize_patch(patch) == patch

    # A genuinely blank line stripped to "" by a lossy clipboard pipeline
    # must still be restored to " " — the fix must not lose that repair.
    lossy = (
        "diff --git a/x b/x\n"
        "index 000..111 100644\n"
        "--- a/x\n"
        "+++ b/x\n"
        "@@ -1,3 +1,3 @@\n"
        " line1\n"
        "\n"
        " line3\n"
    )
    fixed = sanitize_patch(lossy)
    assert "\n \n" in fixed


def _init_repo(tmp_path):
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'config', 'user.email', 't@e'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'config', 'user.name', 'T'], cwd=tmp_path, check=True)


def test_apply_creates_new_file_via_manifest(tmp_path):
    """Regression test for the sanitize_patch trailing-newline bug above,
    exercised through the real CLI: creating a brand-new file via a JSON
    manifest previously failed with 'new file ... depends on old contents'."""
    root = Path(__file__).parents[1]
    _init_repo(tmp_path)
    (tmp_path / 'a.py').write_text('x=1\n')
    subprocess.run(['git', 'add', '.'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'commit', '-qm', 'init'], cwd=tmp_path, check=True)

    manifest = tmp_path / 'manifest.json'
    manifest.write_text(
        '{"files": [{"path": "normal.py", "content": "print(\\"ok\\")\\n", "operation": "create"}]}'
    )

    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'apply', str(manifest)],
        input='n\n', text=True, capture_output=True, cwd=tmp_path, timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert (tmp_path / 'normal.py').exists(), p.stdout + p.stderr
    assert 'ok' in (tmp_path / 'normal.py').read_text()


def test_apply_multi_file_create_modify_delete_via_manifest(tmp_path):
    """Regression test for _make_unified_patch missing 'diff --git' and
    'new file mode'/'deleted file mode' headers: any patch combining more
    than one file — even two plain single-line modifications — failed to
    apply with 'patch does not apply' or 'dev/null: No such file or
    directory', because git apply cannot reliably delimit concatenated
    file sections without them."""
    root = Path(__file__).parents[1]
    _init_repo(tmp_path)
    (tmp_path / 'a.py').write_text('x=1\n')
    (tmp_path / 'b.py').write_text('y=1\n')
    subprocess.run(['git', 'add', '.'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'commit', '-qm', 'init'], cwd=tmp_path, check=True)

    manifest = tmp_path / 'manifest.json'
    manifest.write_text(
        '{"files": ['
        '{"path": "new1.py", "content": "print(\\"new1\\")\\n", "operation": "create"},'
        '{"path": "a.py", "content": "x=999\\n", "operation": "modify"},'
        '{"path": "b.py", "content": "", "operation": "delete"}'
        ']}'
    )

    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'apply', str(manifest)],
        input='n\n', text=True, capture_output=True, cwd=tmp_path, timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert (tmp_path / 'new1.py').exists()
    assert (tmp_path / 'a.py').read_text() == 'x=999\n'
    assert not (tmp_path / 'b.py').exists()
