import subprocess, sys
from pathlib import Path

def test_inspect_accepts_stdin_dash():
    root = Path(__file__).parents[1]
    p = subprocess.run([sys.executable, str(root/'astra.py'), 'inspect', '-'], input='```bash\npytest -q\n```\n', text=True, capture_output=True)
    assert p.returncode == 0
    assert 'commands' in p.stdout.lower()


def test_inspect_auto_reads_piped_stdin():
    root = Path(__file__).parents[1]
    p = subprocess.run([sys.executable, str(root/'astra.py'), 'inspect'], input='```bash\npytest -q\n```\n', text=True, capture_output=True)
    assert p.returncode == 0
    assert 'commands' in p.stdout.lower()

def test_inspect_stdin_preserves_safe_redirection():
    root = Path(__file__).parents[1]
    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'inspect', '-'],
        input='cat < input.txt > output.txt\n',
        text=True,
        capture_output=True,
    )
    assert p.returncode == 0
    assert 'high' not in p.stdout.lower()


def test_inspect_stdin_detects_dangerous_command():
    root = Path(__file__).parents[1]
    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'inspect', '-'],
        input='rm -rf build\n',
        text=True,
        capture_output=True,
    )
    assert p.returncode == 0
    assert 'high' in p.stdout.lower()


def test_inspect_stdin_detects_dangerous_heredoc_payload():
    root = Path(__file__).parents[1]
    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'inspect', '-'],
        input='cat <<EOF\nrm -rf build\nEOF\n',
        text=True,
        capture_output=True,
    )
    assert p.returncode == 0
    assert 'high' in p.stdout.lower()


def test_inspect_stdin_does_not_mark_safe_chain_high():
    root = Path(__file__).parents[1]
    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'inspect', '-'],
        input='echo ok && echo done\n',
        text=True,
        capture_output=True,
    )
    assert p.returncode == 0
    assert 'high' not in p.stdout.lower()


def test_inspect_stdin_marks_dangerous_part_of_chain_high():
    root = Path(__file__).parents[1]
    p = subprocess.run(
        [sys.executable, str(root / 'astra.py'), 'inspect', '-'],
        input='echo ok && rm -rf build\n',
        text=True,
        capture_output=True,
    )
    assert p.returncode == 0
    assert 'high' in p.stdout.lower()
