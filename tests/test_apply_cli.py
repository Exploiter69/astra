import subprocess, sys
from pathlib import Path


def _init_repo(tmp_path):
    subprocess.run(['git', 'init', '-q'], cwd=tmp_path, check=True)
    subprocess.run(['git', '-c', 'user.email=t@e', '-c', 'user.name=T', 'config', 'user.email', 't@e'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'config', 'user.name', 'T'], cwd=tmp_path, check=True)
    (tmp_path / 'hello.py').write_text('def greet():\n    return "hi"\n')
    subprocess.run(['git', 'add', '.'], cwd=tmp_path, check=True)
    subprocess.run(['git', 'commit', '-qm', 'init'], cwd=tmp_path, check=True)


def test_apply_restores_uncommitted_work_when_post_checkpoint_apply_fails(tmp_path):
    """Regression test: create_checkpoint's `git stash push` runs *after*
    the dry-run --check but *before* the real apply, reverting the working
    tree to HEAD. If the patch's context only matched the pre-checkpoint
    (dirty) tree, the real apply then fails against the now-reverted tree —
    and the failure path silently left the user's uncommitted work sitting
    in an unmentioned stash instead of restoring it. Reproduces the exact
    TOCTOU: a local uncommitted edit to hello.py that the incoming patch's
    context matches, but HEAD's committed content does not."""
    root = Path(__file__).parents[1]
    _init_repo(tmp_path)

    # Overwrite HEAD's content with something the patch's context won't
    # match, leaving an uncommitted local edit that IS what the patch
    # expects to find.
    (tmp_path / 'hello.py').write_text('def greet():\n    return "LOCAL EDIT VERSION"\n')
    subprocess.run(['git', 'commit', '-aqm', 'local edit committed as baseline'], cwd=tmp_path, check=True)
    (tmp_path / 'hello.py').write_text('def greet():\n    return "UNCOMMITTED WORKING TREE VERSION"\n')

    patch_content = (
        "diff --git a/hello.py b/hello.py\n"
        "index e69de29..f00c965 100644\n"
        "--- a/hello.py\n"
        "+++ b/hello.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def greet():\n"
        "-    return \"UNCOMMITTED WORKING TREE VERSION\"\n"
        "+    return \"MODEL REPLACEMENT\"\n"
    )
    patch_file = tmp_path / "model_response.patch"
    patch_file.write_text(patch_content)

    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'apply', str(patch_file)],
        input='n\n', text=True, capture_output=True, cwd=tmp_path, timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    # The uncommitted local edit must be restored, not silently stashed away.
    assert 'UNCOMMITTED WORKING TREE VERSION' in (tmp_path / 'hello.py').read_text()
    stash_list = subprocess.run(
        ['git', 'stash', 'list'], cwd=tmp_path, capture_output=True, text=True,
    ).stdout
    assert 'astra-checkpoint' not in stash_list, "checkpoint should have been auto-restored, not left in the stash"


def test_apply_end_to_end_against_real_diff(tmp_path):
    """Regression test for two NameErrors (sanitize_patch/run_syntax_preflight
    not imported into core.legacy; create_checkpoint not imported either)
    that only surfaced when `apply` actually ran against a real diff — no
    prior test exercised `apply`, only the read-only `inspect` path."""
    root = Path(__file__).parents[1]
    _init_repo(tmp_path)

    patch_content = (
        "diff --git a/hello.py b/hello.py\n"
        "index e69de29..f00c965 100644\n"
        "--- a/hello.py\n"
        "+++ b/hello.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def greet():\n"
        "-    return \"hi\"\n"
        "+    return \"hello\"\n"
    )
    patch_file = tmp_path / "model_response.patch"
    patch_file.write_text(patch_content)

    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'apply', str(patch_file)],
        input='n\n',
        text=True,
        capture_output=True,
        cwd=tmp_path,
        timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert 'NameError' not in p.stdout + p.stderr
    assert (tmp_path / 'hello.py').read_text().strip() == 'def greet():\n    return "hello"'


def test_apply_end_to_end_against_file_bundle(tmp_path):
    """Regression test: cmd_apply's file-bundle branch called
    _make_unified_patch without it ever being imported into core.legacy —
    only reachable via a non-diff (fenced-file) model response, so the
    unified-diff test above didn't cover it."""
    root = Path(__file__).parents[1]
    _init_repo(tmp_path)

    response = (
        "Here's the fix:\n\n"
        "FILE: hello.py\n"
        "```python\n"
        "def greet():\n"
        "    return \"hello from bundle\"\n"
        "```\n"
    )
    response_file = tmp_path / "model_response.txt"
    response_file.write_text(response)

    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'apply', str(response_file)],
        input='n\n',
        text=True,
        capture_output=True,
        cwd=tmp_path,
        timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert 'NameError' not in p.stdout + p.stderr
    assert 'hello from bundle' in (tmp_path / 'hello.py').read_text()


def test_pack_sync_diff_do_not_crash(tmp_path):
    """Regression test: _workspace_fingerprint_35 was called throughout
    core.legacy (pack/sync/diff/loop/autopilot) but was never defined or
    imported anywhere in the codebase — every one of these commands raised
    NameError. No prior test invoked pack/sync/diff via the CLI."""
    root = Path(__file__).parents[1]
    _init_repo(tmp_path)

    for cmd in ('pack', 'diff', 'sync'):
        p = subprocess.run(
            [sys.executable, str(root / 'astra.py'), cmd],
            text=True,
            capture_output=True,
            cwd=tmp_path,
            timeout=30,
        )
        assert p.returncode == 0, f"{cmd} failed:\n{p.stdout}{p.stderr}"
        assert 'NameError' not in p.stdout + p.stderr, f"{cmd}:\n{p.stdout}{p.stderr}"


def test_autopilot_stale_response_check_does_not_crash(tmp_path):
    """Regression test for the same _workspace_fingerprint_35 NameError,
    specifically through the safety-critical stale-response guard in
    autopilot (and _plan_35, also missing/unimported)."""
    root = Path(__file__).parents[1]
    _init_repo(tmp_path)

    subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'pack'],
        cwd=tmp_path, check=True, capture_output=True, text=True,
    )
    # Drift the workspace after the context was packed.
    (tmp_path / 'drift.py').write_text("print('drift')\n")

    patch_content = (
        "diff --git a/hello.py b/hello.py\n"
        "index e69de29..f00c965 100644\n"
        "--- a/hello.py\n"
        "+++ b/hello.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def greet():\n"
        "-    return \"hi\"\n"
        "+    return \"hello\"\n"
    )
    patch_file = tmp_path / "model_response.patch"
    patch_file.write_text(patch_content)

    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'autopilot', str(patch_file), '--yes'],
        text=True,
        capture_output=True,
        cwd=tmp_path,
        timeout=30,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert 'NameError' not in p.stdout + p.stderr
    assert 'STALE RESPONSE' in p.stdout
