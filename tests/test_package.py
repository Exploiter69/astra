import sys, subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parents[1]))
from astra.detection.detector import detect
from astra.detection.diff import looks_like_diff
from astra.detection.markdown import fenced_blocks
from astra.detection.shell import allowed_unattended
from astra.workspace import Workspace

def test_diff(): assert looks_like_diff('diff --git a/a b/b')
def test_detector(): assert detect('diff --git a/a b/b') is not None
def test_fence(): assert fenced_blocks('```python\nprint(1)\n```')[0][0]=='python'
def test_policy(): assert allowed_unattended('pytest -q'); assert not allowed_unattended('rm -rf x')
def test_policy_rejects_chaining():
    # '&&'/'&' must not slip past the allow-list: the trailing '.*' in the
    # exact patterns would otherwise swallow an appended malicious command.
    assert not allowed_unattended('git status && rm -rf /')
    assert not allowed_unattended('git diff & rm -rf ~')
    assert not allowed_unattended('pytest -q &')
def test_policy_rejects_non_space_whitespace_separators():
    # The allow patterns' trailing `(?:\s+.*)?$` matches on any whitespace
    # \s recognizes, not just the plain space used to separate real
    # arguments. Tab/vertical-tab/form-feed are also word separators to
    # shlex.split downstream, reproducing the same argument-injection shape
    # as '&' above; Unicode whitespace (NBSP, em space, line separator)
    # matches the regex too and must be rejected for the same contract
    # reason even though shlex doesn't split on it.
    for sep in ('\t', '\x0b', '\x0c', '\xa0', '\u2003', '\u2028', '\u2029'):
        assert not allowed_unattended(f'git status{sep}id'), repr(sep)
    # plain space must still work as a normal argument separator
    assert allowed_unattended('git status --short')
def test_clean_path_rejects_windows_drive_letters():
    # execution/patch.py's _clean_path is a second line of defense behind
    # detection/detector.py's safe_relative_path, which already rejects
    # drive-letter paths (^[A-Za-z]:/) — the two must agree.
    from astra.execution.patch import _clean_path
    assert _clean_path('C:/evil/foo.py') is None
    assert _clean_path('D:/x') is None
    assert _clean_path('normal/path.py') == 'normal/path.py'
def test_detect_response_compatibility_shim():
    # Bug 12: detect_response was a one-line compatibility wrapper around
    # detect() that tools/check.sh's own regression gate depends on to
    # verify legacy/modular parity. It was dropped outright during the
    # detector-cleanup extraction (not just moved without an import, like
    # the other bugs this audit found) — restored as a thin pass-through,
    # so it must always agree with detect() on kind/commands/risk.
    from astra.core.legacy import detect_response
    samples = [
        "```bash\npytest -q\n```",
        "```bash\nrm -rf build\n```",
        "diff --git a/a b/b",
    ]
    for text in samples:
        a = detect_response(text)
        b = detect(text)
        assert a.kind == b.kind
        assert [(c.command, c.risk) for c in a.commands] == [(c.command, c.risk) for c in b.commands]
def test_workspace(tmp_path):
    subprocess.run(['git','init','-q'],cwd=tmp_path,check=True)
    (tmp_path/'x').write_text('a'); subprocess.run(['git','add','.'],cwd=tmp_path,check=True)
    subprocess.run(['git','-c','user.email=t@e','-c','user.name=T','commit','-qm','i'],cwd=tmp_path,check=True)
    w=Workspace(tmp_path); a=w.fingerprint(); (tmp_path/'x').write_text('b'); assert a!=w.fingerprint()
