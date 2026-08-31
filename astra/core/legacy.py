#!/usr/bin/env python3
# language: Python, file: astra.py, target: Arch Linux / Terminal
"""
Unified CLI for the local clipboard-bridge workflow.

    python astra.py                    # smart dispatcher: inspects state, tells you what to do
    python astra.py auto               # same as above, explicit
    python astra.py pack [task]        # full codebase -> clipboard (task: debug/review/architecture)
    python astra.py sync               # tests + git diff + untracked files -> clipboard
    python astra.py diff               # just git diff -> clipboard (lightweight review)
    python astra.py apply              # detect/validate/apply model response (diff, files, manifest)
    python astra.py inspect           # classify clipboard response without changing files
    python astra.py rollback           # undo the last apply's checkpoint
    python astra.py loop               # sync, and if tests fail, walk straight into the prompt
    python astra.py status             # what you last ran, and whether tests were passing
    python astra.py metrics            # file/extension/token breakdown of what pack would send
    python astra.py history            # last 10 things copied to clipboard, with an index
    python astra.py restore <n>        # put history item n back on the clipboard
    python astra.py clean              # remove temp.patch and __pycache__ clutter

Architecture (for anyone extending this file):
    1. Command Registry   -> self-registering subcommands, no central if/elif ladder.
    2. Environment layer   -> all git/pytest/clipboard calls go through adapters.
    3. Storage manager     -> single owner of .astra_state.json + .astra_history/.
    4. Auto rule pipeline  -> `auto`/`do` walks an ordered, appendable list of rules.
Adding a new subcommand or a new `auto` heuristic never requires touching the
dispatch code in main() or cmd_auto() — see the bottom of each section.
"""
from __future__ import annotations

from astra.security.command_policy import allowed_unattended, SAFE_COMMAND_PATTERNS_35
from astra.execution.commands import run_safe_command
from astra.execution.patch import _make_unified_patch
from astra.execution.patch_safety import sanitize_patch, run_syntax_preflight
from astra.execution.transaction import create_checkpoint
from astra.planning.planner import _workspace_fingerprint as _workspace_fingerprint_35
from astra.planning.planner import plan as _plan_35

import json
import difflib
import hashlib
import shlex
import os
import py_compile
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

THIS_SCRIPT = Path(__file__).name

# A minimal but reasonably strict signal that clipboard text is a unified diff.
# Real .patch files use "diff --git" + "@@ ... @@" hunk headers; both should
# be present in anything git apply would accept.
DIFF_GIT_HEADER = re.compile(r'^diff --git ', re.MULTILINE)
HUNK_HEADER = re.compile(r'^@@ .* @@', re.MULTILINE)

CHECKPOINT_LABEL = "astra-checkpoint"

# ---------------------------------------------------------------------------
# Pack task presets — validated set only; an unrecognized preset name is a
# hard error with the valid list shown, never a silent fallback to generic.
# ---------------------------------------------------------------------------

PACK_PRESETS = {
    'debug': (
        "I'm hunting a bug in this codebase. Here's the full baseline.\n"
        "Please look for the likely cause before I describe symptoms — ask me for "
        "the specific error or behavior if you need it, then reply with a fix as a unified git diff."
    ),
    'review': (
        "Please review this codebase for code quality, security issues, and anything "
        "that looks fragile or worth cleaning up. Summarize findings first; only propose "
        "a diff for anything you'd consider a real problem, not style nitpicks."
    ),
    'architecture': (
        "Please look at the overall structure of this codebase — module boundaries, "
        "coupling, anything that looks like it'll cause pain as this grows. "
        "I'm looking for structural feedback, not a line-by-line review."
    ),
    'refactor': (
        "Here's my current codebase. I want to refactor [describe the target area] "
        "without changing behavior. Propose the refactor as a unified git diff, and call out "
        "anywhere the behavior might shift even slightly."
    ),
}


# =============================================================================
# TERMINAL STYLING
#
# A tiny ANSI helper so warnings, successes, and tips are visually distinct
# in the terminal — zero dependencies, stdlib escape codes only. This is
# strictly a terminal-output concern: colored output is NEVER written into
# clipboard payloads, history archives, or the state file — copy_to_clipboard
# and everything upstream of it (pack/sync/diff bundles) never touch UI.*, so
# colored escape codes can't leak into what gets pasted elsewhere.
# =============================================================================

class Style:
    """Prefix + color for each message level, auto-disabled when it would do
    more harm than good (non-TTY output, NO_COLOR set, or piped/redirected).

    Also the single choke point all stdout writes pass through (_print_lock),
    which is what lets a live Spinner and a plain UI.info()/warn()/etc. share
    the terminal safely — see Spinner below.
    """

    RESET = "\033[0m"
    BOLD = "\033[1m"
    _COLORS = {
        'blue': "\033[94m",
        'green': "\033[92m",
        'yellow': "\033[93m",
        'red': "\033[91m",
        'cyan': "\033[96m",
        'magenta': "\033[95m",
    }
    # level -> (bracket text, color)
    _LEVELS = {
        'info': ('[*]', 'blue'),
        'success': ('[+]', 'green'),
        'warn': ('[!]', 'yellow'),
        'error': ('[-]', 'red'),
        'tip': ('[>]', 'cyan'),
        'ask': ('[?]', 'magenta'),
    }

    def __init__(self) -> None:
        self.enabled = (
            sys.stdout.isatty()
            and not os.environ.get('NO_COLOR')
            and not os.environ.get('ASTRA_NO_COLOR')
        )
        # Guards every stdout write astra.py makes through UI.*, so a Spinner
        # thread redrawing its line and the main thread printing a warning
        # mid-operation can never interleave into garbled output.
        self._print_lock = threading.Lock()
        self._active_spinner: Optional["Spinner"] = None

    def _tag(self, level: str) -> str:
        bracket, color = self._LEVELS[level]
        if not self.enabled:
            return bracket
        return f"{self.BOLD}{self._COLORS[color]}{bracket}{self.RESET}"

    def _emit(self, level: str, msg: str) -> None:
        with self._print_lock:
            if self._active_spinner is not None:
                self._active_spinner._clear_line_locked()
            print(f"{self._tag(level)} {msg}")

    def info(self, msg: str) -> None:
        self._emit('info', msg)

    def success(self, msg: str) -> None:
        self._emit('success', msg)

    def warn(self, msg: str) -> None:
        self._emit('warn', msg)

    def error(self, msg: str) -> None:
        self._emit('error', msg)

    def tip(self, msg: str) -> None:
        self._emit('tip', msg)

    def ask(self, msg: str) -> str:
        with self._print_lock:
            if self._active_spinner is not None:
                self._active_spinner._clear_line_locked()
        return input(f"{self._tag('ask')} {msg}")

    def prompt_block(self, message: str) -> None:
        """The clearly-delimited block telling the user exactly what to
        type/paste next, so there's nothing to remember or improvise."""
        bar = self._COLORS['cyan'] + ("-" * 60) + self.RESET if self.enabled else "-" * 60
        with self._print_lock:
            if self._active_spinner is not None:
                self._active_spinner._clear_line_locked()
            print("\n" + bar)
            print(f"{self._tag('tip')} Say this in the chat (data is already on your clipboard):")
            print(bar)
            print(message)
            print(bar + "\n")

    def spinner(self, message: str) -> "Spinner":
        """Context manager: `with UI.spinner("Running tests..."): ...`. Live
        animated status while the wrapped block runs, on a TTY; a single
        static line (no redraws) everywhere else, so piped/redirected output
        stays clean plain text."""
        return Spinner(self, message)


class Spinner:
    """Non-blocking live status line for a blocking call (subprocess.run,
    typically). Draws in a background thread via carriage-return redraws;
    the wrapped call still runs — and blocks — on the calling thread, so
    this never changes execution order, only what's visible while waiting.
    """

    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    INTERVAL = 0.08

    def __init__(self, ui: Style, message: str) -> None:
        self.ui = ui
        self.message = message
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._start_time = 0.0
        self._frame = 0
        self._line_len = 0

    def _render(self) -> str:
        elapsed = time.time() - self._start_time
        glyph = self.FRAMES[self._frame % len(self.FRAMES)]
        return f"{self.ui._tag('info')} {glyph} {self.message} ({elapsed:0.1f}s)"

    def _clear_line_locked(self) -> None:
        """Caller must hold ui._print_lock. Wipes the current spinner line
        so a normal UI.* message (or the final result) can print cleanly."""
        if self._line_len:
            sys.stdout.write("\r" + " " * self._line_len + "\r")
            sys.stdout.flush()
            self._line_len = 0

    def _loop(self) -> None:
        while not self._stop.is_set():
            with self.ui._print_lock:
                line = self._render()
                pad = max(0, self._line_len - len(line))
                sys.stdout.write("\r" + line + (" " * pad))
                sys.stdout.flush()
                self._line_len = len(line)
            self._frame += 1
            self._stop.wait(self.INTERVAL)

    def __enter__(self) -> "Spinner":
        if not self.ui.enabled:
            # Non-TTY / NO_COLOR: one static line, no redraws — never write
            # carriage returns into piped or redirected output.
            print(f"{self.ui._tag('info')} {self.message}")
            return self
        self._start_time = time.time()
        self.ui._active_spinner = self
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if self._thread is not None:
            self._stop.set()
            self._thread.join()
            with self.ui._print_lock:
                self._clear_line_locked()
            self.ui._active_spinner = None
        return False  # never swallow exceptions from the wrapped block


UI = Style()

from astra.execution.report import (
    print_artifact_report,
    print_prompt_block,
)
from astra.execution.untracked import build_untracked_section



# =============================================================================
# 1. MODULAR CORE & COMMAND REGISTRY
#
# Any subcommand self-registers its name, aliases, description and execution
# logic via @COMMANDS.register(...). main() never needs to know the list of
# commands in advance — it just asks the registry.
# =============================================================================

@dataclass(frozen=True)
class CommandSpec:
    name: str
    description: str
    handler: Callable[["AppContext", list[str]], None]
    aliases: tuple[str, ...] = ()
    arg_hint: str = ""


class CommandRegistry:
    """Self-registering command table. Replaces the old rigid global dict —
    a new subcommand is added by decorating its handler, nowhere else."""

    def __init__(self) -> None:
        self._by_name: dict[str, CommandSpec] = {}
        self._order: list[CommandSpec] = []  # insertion order, primary names only

    def register(self, name: str, description: str, aliases: tuple[str, ...] = (), arg_hint: str = ""):
        def decorator(func: Callable[["AppContext", list[str]], None]):
            spec = CommandSpec(name=name, description=description, handler=func,
                                aliases=aliases, arg_hint=arg_hint)
            self._by_name[name] = spec
            for alias in aliases:
                self._by_name[alias] = spec
            self._order.append(spec)
            return func
        return decorator

    def get(self, name: str) -> Optional[CommandSpec]:
        return self._by_name.get(name)

    def __contains__(self, name: str) -> bool:
        return name in self._by_name

    # Preferred display order for `--help`; commands not listed here (i.e.
    # anything registered later by a future extension) simply appear after,
    # in registration order — the registry stays authoritative, this is
    # purely cosmetic.
    DISPLAY_ORDER = (
        'pack', 'sync', 'diff', 'inspect', 'apply', 'rollback', 'loop',
        'status', 'metrics', 'history', 'restore', 'clean', 'auto', 'plan', 'loop', 'recover', 'autopilot', 'memory', 'run-safe', 'doctor',
    )

    def usage(self) -> str:
        lines = [
            "Unified CLI for the local clipboard-bridge workflow.\n",
            "    python astra.py                    # smart dispatcher: inspects state, tells you what to do",
        ]
        rank = {name: i for i, name in enumerate(self.DISPLAY_ORDER)}
        ordered = sorted(self._order, key=lambda s: rank.get(s.name, len(rank)))
        for spec in ordered:
            label = spec.name
            if spec.arg_hint:
                label += " " + spec.arg_hint
            if spec.aliases:
                label += " / " + " / ".join(spec.aliases)
            lines.append(f"    python astra.py {label:<22} # {spec.description}")
        return "\n".join(lines)


COMMANDS = CommandRegistry()


# =============================================================================
# 2. ENVIRONMENT & TOOL ADAPTER LAYER
#
# Every external system call (git, pytest, the clipboard) lives behind one of
# these adapters. Command logic never shells out directly — it goes through
# `ctx.env.git`, `ctx.env.clipboard`, or `ctx.env.tests`, which keeps the
# actual subprocess plumbing swappable (e.g. a future macOS `pbcopy` adapter)
# without touching any command implementation.
# =============================================================================

class ClipboardAdapter:
    """Wayland (wl-copy/wl-paste) or X11 (xclip) clipboard access."""

    def _copy_cmd(self) -> list[str]:
        return ['wl-copy'] if os.environ.get('WAYLAND_DISPLAY') else ['xclip', '-selection', 'clipboard']

    def _paste_cmd(self) -> list[str]:
        return ['wl-paste'] if os.environ.get('WAYLAND_DISPLAY') else ['xclip', '-o', '-selection', 'clipboard']

    def copy(self, text: str) -> bool:
        try:
            subprocess.run(
                self._copy_cmd(),
                input=text.encode('utf-8'),
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            UI.success("Copied to clipboard.")
            return True
        except Exception as e:
            UI.error(f"Clipboard copy failed: {e}. Printing to console instead.")
            print(text[:500] + "\n... [truncated]")
            return False

    def paste(self) -> str:
        try:
            result = subprocess.run(self._paste_cmd(), capture_output=True, text=True, check=True)
            return result.stdout
        except Exception as e:
            UI.error(f"Failed to read clipboard: {e}")
            return ""


class GitAdapter:
    """All git subprocess calls, isolated in one place."""

    def is_repo(self, root: Path = Path('.')) -> bool:
        return (root / '.git').exists()

    def status_porcelain(self) -> str:
        result = subprocess.run(['git', 'status', '--porcelain'], capture_output=True, text=True, check=False)
        return result.stdout

    def current_branch(self) -> str:
        """Read-only current branch using fixed git arguments."""
        result = subprocess.run(
            ['git', 'branch', '--show-current'],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip() if result.returncode == 0 else 'unknown'

    def head_commit(self) -> str:
        """Read-only HEAD query using fixed git arguments."""
        result = subprocess.run(
            ['git', 'rev-parse', 'HEAD'],
            capture_output=True,
            text=True,
            check=False,
        )
        return result.stdout.strip() if result.returncode == 0 else 'unknown'

    def has_uncommitted_changes(self) -> bool:
        return bool(self.status_porcelain().strip())

    def untracked_files(self, root: Path = Path('.')) -> list[Path]:
        """Files git sees as new/untracked — `git diff` alone misses these
        entirely, so sync/diff would silently omit brand-new files otherwise."""
        if not self.is_repo(root):
            return []
        untracked = []
        for line in self.status_porcelain().splitlines():
            # '??' = untracked file, per `git status --porcelain` format
            if line.startswith('?? '):
                untracked.append(root / line[3:].strip())
        return untracked

    def diff(self) -> str:
        result = subprocess.run(['git', 'diff'], capture_output=True, text=True, check=False)
        return result.stdout

    def check_ignore(self, paths: list[Path]) -> set[str]:
        result = subprocess.run(
            ['git', 'check-ignore', '--stdin'],
            input='\n'.join(str(p) for p in paths),
            capture_output=True, text=True, check=False,
        )
        if result.returncode not in (0, 1):
            UI.warn(f"Warning: git check-ignore exited with code {result.returncode}: {result.stderr.strip()}")
            return set()
        return set(result.stdout.splitlines())

    def stash_push(self, message: str) -> subprocess.CompletedProcess:
        return subprocess.run(['git', 'stash', 'push', '-m', message], capture_output=True, text=True, check=False)

    def stash_list(self) -> subprocess.CompletedProcess:
        return subprocess.run(['git', 'stash', 'list'], capture_output=True, text=True, check=False)

    def stash_pop(self, ref: str) -> subprocess.CompletedProcess:
        return subprocess.run(['git', 'stash', 'pop', ref], capture_output=True, text=True, check=False)

    def reset_hard_head(self) -> subprocess.CompletedProcess:
        return subprocess.run(['git', 'reset', '--hard', 'HEAD'], capture_output=True, text=True, check=False)

    def apply_check(self, patch_path: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            ['git', 'apply', '--check', '--whitespace=fix', '--recount', str(patch_path)],
            capture_output=True, text=True, check=False,
        )

    def apply(self, patch_path: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            ['git', 'apply', '--whitespace=fix', '--recount', str(patch_path)],
            capture_output=True, text=True, check=False,
        )


class TestRunner:
    """pytest invocation, isolated so swapping test runners is a one-class change."""

    def run(self) -> tuple[bool, str]:
        try:
            with UI.spinner("Running local test suite..."):
                result = subprocess.run(
                    ['pytest', '--maxfail=1', '--disable-warnings', '-q'],
                    capture_output=True, text=True, check=False,
                )
            return result.returncode == 0, result.stdout + result.stderr
        except FileNotFoundError:
            return False, "[-] Error: 'pytest' command not found on PATH."


class Environment:
    """Single provider for every external-system adapter. Command code depends
    on this, not on subprocess/os directly, so the whole tool stays testable
    and portable to a different OS/clipboard/test-runner with local changes."""

    def __init__(self) -> None:
        self.git = GitAdapter()
        self.clipboard = ClipboardAdapter()
        self.tests = TestRunner()


# =============================================================================
# 3. PLUGGABLE STATE & STORAGE MANAGER
#
# Single owner of .astra_state.json and .astra_history/: pruning, gitignore
# syncing, and secret filtering all happen here, uniformly, instead of being
# re-implemented per command.
# =============================================================================

class StorageManager:
    STATE_PATH = Path('.astra_state.json')
    HISTORY_DIR = Path('.astra_history')
    HISTORY_CAP = 10

    EXCLUDE_DIRS = {'.git', 'data', 'node_modules', '__pycache__', '.venv', 'venv', 'dist', 'build', HISTORY_DIR.name}
    # Binary/compiled/archive artifacts — never useful as pasted "code" and,
    # for true binaries, unsafe to even open in text mode (garbage bytes via
    # errors='replace'). Deliberately broad: covers common object/library/
    # executable/archive/media formats, not just the ones a given test hits.
    EXCLUDE_EXTS = {
        '.db', '.pyc', '.pyo', '.zip', '.png', '.jpg', '.jpeg', '.gif', '.ico',
        '.csv', '.parquet', '.tar', '.gz', '.bz2', '.xz', '.7z', '.rar',
        '.o', '.obj', '.a', '.lib', '.so', '.dll', '.dylib', '.class', '.jar',
        '.exe', '.bin', '.wasm', '.pdf', '.mp3', '.mp4', '.wav', '.mov',
    }

    FORBIDDEN_FILENAMES = {
        'secrets.env',
        'id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa',
    }
    FORBIDDEN_EXTENSIONS = {'.key', '.pem', '.cert', '.p12'}

    # Our own tooling/state — never part of packed/diffed project context.
    OWN_FILES = {THIS_SCRIPT, 'sync_bridge.py', 'local_agent.py', 'apply_patch.py', STATE_PATH.name}

    def __init__(self, env: Environment) -> None:
        self.env = env

    # -- .gitignore ----------------------------------------------------------

    def ensure_gitignored(self, entry: str) -> None:
        """Append `entry` to .gitignore if a .gitignore exists and doesn't
        already list it. Never creates a .gitignore from scratch — that's a
        project-level decision this tool shouldn't make unasked."""
        gitignore = Path('.gitignore')
        try:
            if gitignore.exists():
                if entry not in gitignore.read_text(encoding='utf-8'):
                    with gitignore.open('a', encoding='utf-8') as f:
                        f.write(f'\n{entry}\n')
        except Exception:
            pass  # non-critical — worst case it shows up in `git status`

    # -- state file ------------------------------------------------------------
    # Local bookkeeping only. Never stores diff/patch content or anything
    # from is_secret_file() candidates; just timestamps, the action name,
    # and a test pass/fail flag. Intended to be .gitignore'd.

    def load_state(self) -> dict:
        if not self.STATE_PATH.exists():
            return {}
        try:
            return json.loads(self.STATE_PATH.read_text(encoding='utf-8'))
        except Exception:
            return {}

    def save_state(self, action: str, tests_passed, **metadata) -> None:
        # Load-then-update rather than rebuild from scratch. This file is
        # shared with the engineering-memory store (MEMORY_KEY) and with the
        # workspace fingerprint the autonomous stale-response guard reads, so
        # constructing a fresh dict here silently destroyed state this call
        # does not own. _record_35 and save_memory_records already load before
        # writing; this matches them.
        state = self.load_state()
        state.update({
            'last_action': action,
            'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
            'tests_passed': tests_passed,  # True / False / None (not run this action)
        })
        # Phase 3.5 metadata is additive; old callers remain valid.
        state.update(metadata)
        try:
            self.STATE_PATH.write_text(json.dumps(state, indent=2), encoding='utf-8')
        except Exception as e:
            UI.warn(f"Warning: could not write {self.STATE_PATH}: {e}")
        self.ensure_gitignored(self.STATE_PATH.name)


    # -- engineering memory --------------------------------------------------

    MEMORY_KEY = 'engineering_memory'

    def load_memory_records(self):
        """Load valid engineering-memory records from the existing state file."""
        from astra.memory.models import MemoryRecord

        state = self.load_state()
        raw_records = state.get(self.MEMORY_KEY, [])
        if not isinstance(raw_records, list):
            return []

        records = []
        for item in raw_records:
            try:
                if isinstance(item, dict):
                    records.append(MemoryRecord.from_dict(item))
            except (TypeError, ValueError):
                # Corrupt individual memory records are ignored; they never
                # become authoritative merely because they exist on disk.
                continue

        return sorted(
            records,
            key=lambda record: (
                record.timestamp,
                record.category.value,
                record.record_id,
            ),
        )

    def save_memory_records(self, records) -> bool:
        """Persist memory through the existing StorageManager/state mechanism."""
        state = self.load_state()
        state[self.MEMORY_KEY] = [
            record.to_dict()
            for record in sorted(
                records,
                key=lambda record: (
                    record.timestamp,
                    record.category.value,
                    record.record_id,
                ),
            )
        ]

        try:
            self.STATE_PATH.write_text(
                json.dumps(state, indent=2),
                encoding='utf-8',
            )
            self.ensure_gitignored(self.STATE_PATH.name)
            return True
        except Exception as exc:
            UI.warn(f"Warning: could not persist engineering memory: {exc}")
            return False


    # -- clipboard history -----------------------------------------------------
    # Every successful clipboard copy also archives a timestamped copy
    # locally, capped at HISTORY_CAP with automatic pruning, so an accidental
    # overwrite doesn't lose an earlier bundle or patch. Guardrails:
    # .astra_history/ is gitignored, excluded from pack's own file walk, and
    # hard-capped.

    def archive_to_history(self, text: str, label: str) -> None:
        try:
            self.HISTORY_DIR.mkdir(exist_ok=True)
            self.ensure_gitignored(self.HISTORY_DIR.name + '/')

            ts = time.strftime('%Y-%m-%d_%H-%M-%S')
            base = f"{label}_{ts}"
            candidate = self.HISTORY_DIR / f"{base}.txt"
            n = 1
            while candidate.exists():  # tiebreaker for same-second collisions
                n += 1
                candidate = self.HISTORY_DIR / f"{base}_{n}.txt"
            candidate.write_text(text, encoding='utf-8')

            # Prune down to the cap, oldest first, by filesystem mtime.
            entries = sorted(self.HISTORY_DIR.glob('*.txt'), key=lambda p: p.stat().st_mtime)
            while len(entries) > self.HISTORY_CAP:
                oldest = entries.pop(0)
                oldest.unlink(missing_ok=True)
        except Exception as e:
            UI.warn(f"Warning: could not archive to history: {e}")

    def list_history(self) -> list[Path]:
        """Most-recent-first, capped list of archived clipboard items."""
        if not self.HISTORY_DIR.exists():
            return []
        return sorted(self.HISTORY_DIR.glob('*.txt'), key=lambda p: p.stat().st_mtime, reverse=True)

    # -- secret filtering & file safety -----------------------------------------
    # Uniform gatekeeping used by pack, metrics, and the untracked-file walk
    # in sync/diff, so "what's safe to leave the machine" is defined once.

    def is_secret_file(self, path: Path) -> bool:
        if path.name.startswith('.env'):
            return True
        if path.name in self.FORBIDDEN_FILENAMES:
            return True
        if path.suffix in self.FORBIDDEN_EXTENSIONS:
            return True
        return False

    def list_candidate_files(self, root: Path) -> list[Path]:
        files = []
        for path in root.rglob('*'):
            if any(part in self.EXCLUDE_DIRS for part in path.parts):
                continue
            if path.is_file():
                files.append(path)
        return files

    def get_ignored_paths(self, root: Path, candidate_files: list[Path]) -> set[str]:
        if not self.env.git.is_repo(root):
            UI.warn("Warning: not a git repository — .gitignore filtering disabled, relying on the static backstop only.")
            return set()
        if not candidate_files:
            return set()
        try:
            return self.env.git.check_ignore(candidate_files)
        except Exception as e:
            UI.error(f"Failed to batch-check .gitignore patterns: {e}")
            return set()

    def is_safe_file(self, path: Path, ignored_paths: set[str]) -> bool:
        if path.name in self.OWN_FILES:
            return False
        if path.suffix in self.EXCLUDE_EXTS:
            return False
        if self.is_secret_file(path):
            UI.warn(f"Skipping potential secret file: {path}")
            return False
        if str(path) in ignored_paths:
            return False
        return True


# =============================================================================
# Application context — bundles env + storage so command handlers take one
# argument instead of threading globals through every call.
# =============================================================================

@dataclass
class AppContext:
    env: Environment
    storage: StorageManager

    def copy_to_clipboard(self, text: str, label: str = "copy", archive: bool = True) -> bool:
        if archive:
            self.storage.archive_to_history(text, label)
        return self.env.clipboard.copy(text)

    def read_clipboard(self) -> str:
        return self.env.clipboard.paste()


# ---------------------------------------------------------------------------
# Small stateless helpers shared across commands (no external I/O of their
# own, so they stay plain functions rather than adapter/storage methods).
# ---------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    return len(text) // 4


def estimate_tokens_by_chars(char_count: int) -> int:
    return char_count // 4


def build_ascii_tree(paths: list[Path], root: Path = Path('.')) -> str:
    """Compact directory tree from a flat file list, for a quick structural
    overview at the top of the pack payload."""
    tree: dict = {}
    for p in paths:
        parts = p.relative_to(root).parts
        node = tree
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node.setdefault('__files__', []).append(parts[-1])

    lines: list[str] = []

    def walk(node: dict, prefix: str = ''):
        dirs = sorted(k for k in node if k != '__files__')
        files = sorted(node.get('__files__', []))
        entries = [(d, True) for d in dirs] + [(f, False) for f in files]
        for i, (name, is_dir) in enumerate(entries):
            connector = '└── ' if i == len(entries) - 1 else '├── '
            lines.append(f"{prefix}{connector}{name}{'/' if is_dir else ''}")
            if is_dir:
                extension = '    ' if i == len(entries) - 1 else '│   '
                walk(node[name], prefix + extension)

    walk(tree)
    return '\n'.join(lines) if lines else '(empty)'



# =============================================================================
# RESPONSE INGESTION / NORMALIZATION
#
# Phase 1 makes the bridge tolerant of model output formats.  The chatbot may
# still prefer unified diffs; Astra no longer assumes that is the only useful
# representation.  Nothing in this layer executes model-supplied commands.
# =============================================================================

from ..models.artifacts import (
    FileArtifact,
    CommandArtifact,
    DetectedArtifact,
)

from ..detection.detector import detect


def detect_response(text: str) -> DetectedArtifact:
    """Compatibility entry point backed by the modular 3.5 detector.

    Restored as Bug 12: tools/check.sh's own regression-gate script imports
    this symbol to verify the legacy compatibility surface matches the
    modular detector — it was dropped outright (not relocated) during the
    detector-cleanup extraction, breaking that tool even though every
    in-repo caller had already been migrated to call detect() directly.
    """
    return detect(text)






def looks_like_diff(text: str) -> bool:
    """Heuristic pre-flight check, not a guarantee. Real validation still
    happens via `git apply --check` — this just catches the common mistake
    of pasting the wrong thing (or nothing) before we touch disk."""
    if not text.strip():
        return False
    return bool(DIFF_GIT_HEADER.search(text)) or bool(HUNK_HEADER.search(text))


def find_checkpoint_ref(ctx: AppContext) -> Optional[str]:
    result = ctx.env.git.stash_list()
    for line in result.stdout.splitlines():
        if CHECKPOINT_LABEL in line:
            return line.split(':', 1)[0].strip()  # e.g. "stash@{0}"
    return None


# =============================================================================
# Commands
# =============================================================================

# ---------------------------------------------------------------------------
# history / restore
# ---------------------------------------------------------------------------

@COMMANDS.register('history', "last 10 things copied to clipboard, with an index")
def cmd_history(ctx: AppContext, args: list[str]) -> None:
    entries = ctx.storage.list_history()
    if not entries:
        UI.info("No history yet — it fills in as you run pack/sync/diff.")
        return
    UI.info(f"Last {len(entries)} clipboard item(s) (most recent first):")
    for i, path in enumerate(entries, start=1):
        size_kb = path.stat().st_size / 1024
        mtime = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(path.stat().st_mtime))
        print(f"    {i}. {path.stem}  ({size_kb:.1f} KB, {mtime})")
    print("\n[>] Run 'python astra.py restore <n>' to put one back on your clipboard.")


@COMMANDS.register('restore', "put history item n back on the clipboard", arg_hint='<n>')
def cmd_restore(ctx: AppContext, args: list[str]) -> None:
    if not args:
        UI.error("Usage: python astra.py restore <n>   (see 'python astra.py history' for indices)")
        raise SystemExit(1)
    try:
        index = int(args[0])
    except ValueError:
        UI.error("That's not a number. Run 'python astra.py history' to see valid indices.")
        raise SystemExit(1)

    entries = ctx.storage.list_history()
    if not entries:
        UI.error("No history yet.")
        return
    if not (1 <= index <= len(entries)):
        UI.error(f"No item #{index}. Valid range: 1-{len(entries)}.")
        return

    chosen = entries[index - 1]
    ctx.copy_to_clipboard(chosen.read_text(encoding='utf-8'), archive=False)
    UI.success(f"Restored '{chosen.stem}' to your clipboard.")


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

@COMMANDS.register('status', "what you last ran, and whether tests were passing")
def cmd_status(ctx: AppContext, args: list[str]) -> None:
    state = ctx.storage.load_state()
    if not state:
        UI.info("No recorded state yet — run 'pack', 'sync', or 'apply' at least once.")
        return

    tests = state.get('tests_passed')
    tests_str = {True: 'PASSING', False: 'FAILING', None: 'not run'}.get(tests, 'unknown')
    changes_str = "Yes" if ctx.env.git.has_uncommitted_changes() else "No"

    print("ASTRA STATUS")
    print(f"Last action:        {state.get('last_action', 'unknown')}")
    print(f"When:                {state.get('timestamp', 'unknown')}")
    print(f"Tests:               {tests_str}")
    print(f"Uncommitted changes: {changes_str}")


# ---------------------------------------------------------------------------
# pack — full codebase
# ---------------------------------------------------------------------------

@COMMANDS.register('pack', "full codebase -> clipboard (task: debug/review/architecture)", arg_hint='[task]')
def cmd_pack(ctx: AppContext, args: list[str]) -> None:
    task = args[0] if args else None
    if task is not None and task not in PACK_PRESETS:
        UI.error(f"Unknown pack preset '{task}'. Valid options: {', '.join(PACK_PRESETS)}")
        UI.info("Nothing was packed — run again with a valid preset or no preset for the generic prompt.")
        return

    root = Path('.')
    with UI.spinner("Scanning project tree..."):
        candidates = ctx.storage.list_candidate_files(root)

    with UI.spinner("Resolving .gitignore patterns (batch mode)..."):
        ignored_paths = ctx.storage.get_ignored_paths(root, candidates)

    safe_paths = [p for p in candidates if ctx.storage.is_safe_file(p, ignored_paths)]
    tree = build_ascii_tree(safe_paths, root)

    bundle = ["=== CODEBASE BASELINE BUNDLE ===", "\n=== PROJECT STRUCTURE ===", tree]
    file_count = 0
    for path in safe_paths:
        bundle.append(f"\n\n==================== FILE: {path} ====================")
        try:
            bundle.append(path.read_text(encoding='utf-8', errors='replace'))
            file_count += 1
        except Exception as err:
            bundle.append(f"[Error reading file: {err}]")

    full_text = "\n".join(bundle)
    tokens = estimate_tokens(full_text)
    UI.success(f"Bundled {file_count} files (~{tokens:,} estimated tokens).")
    if tokens > 100_000:
        UI.warn("Warning: payload exceeds ~100k tokens. Consider 'python astra.py diff' instead.")

    ctx.copy_to_clipboard(full_text, label='pack')
    ctx.storage.save_state('pack', tests_passed=None, workspace_fingerprint=_workspace_fingerprint_35(ctx), last_result='outbound')
    prompt = PACK_PRESETS.get(task) if task else (
        "Here's my current codebase baseline. I'd like your help with [describe the task].\n"
        "When you give me a fix, please reply with the change as a unified git diff."
    )
    print_prompt_block(prompt)


# ---------------------------------------------------------------------------
# metrics
# ---------------------------------------------------------------------------

@COMMANDS.register('metrics', "file/extension/token breakdown of what pack would send")
def cmd_metrics(ctx: AppContext, args: list[str]) -> None:
    """Shows what `pack` would actually send, before you send it — per-extension
    file counts and a total token estimate, using the same filtering pack uses."""
    root = Path('.')
    candidates = ctx.storage.list_candidate_files(root)
    ignored_paths = ctx.storage.get_ignored_paths(root, candidates)

    counts: dict[str, int] = {}
    total_chars = 0
    secret_skipped = 0

    for path in candidates:
        if ctx.storage.is_secret_file(path):
            secret_skipped += 1
            continue
        if not ctx.storage.is_safe_file(path, ignored_paths):
            continue
        ext = path.suffix or '(no extension)'
        counts[ext] = counts.get(ext, 0) + 1
        try:
            total_chars += path.stat().st_size
        except OSError:
            pass

    if not counts:
        UI.info("Nothing to pack — check you're in the right directory.")
        return

    UI.info("What 'pack' would currently send:")
    for ext, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"    {ext:<16} {count}")
    total_files = sum(counts.values())
    tokens = estimate_tokens_by_chars(total_chars)
    print(f"    {'—' * 24}")
    print(f"    {total_files} files, ~{tokens:,} estimated tokens")
    if secret_skipped:
        UI.warn(f"{secret_skipped} secret file(s) excluded from this count.")
    if tokens > 100_000:
        UI.warn("That would exceed ~100k tokens — consider 'python astra.py diff' instead of a full pack.")


# ---------------------------------------------------------------------------
# sync / loop — tests + diff (the debugging loop)
# ---------------------------------------------------------------------------

@COMMANDS.register('sync', "tests + git diff + untracked files -> clipboard")
def cmd_sync(ctx: AppContext, args: list[str], precomputed: Optional[tuple] = None) -> bool:
    """precomputed, if given, is (success, test_log) from a test run the
    caller already did — lets `auto` avoid running pytest twice."""
    if precomputed is not None:
        success, test_log = precomputed
    else:
        success, test_log = ctx.env.tests.run()

    diff_text = ctx.env.git.diff() or "No uncommitted changes to tracked files."
    untracked_section = build_untracked_section(ctx)

    payload = "=== LOCAL AGENT STATE REPORT ===\n"
    payload += f"Tests Passed: {success}\n\n"
    payload += f"=== TEST LOGS ===\n{test_log}\n\n"
    payload += f"=== GIT DIFF (tracked files) ===\n{diff_text}\n"
    payload += untracked_section

    ctx.copy_to_clipboard(payload, label='sync')
    ctx.storage.save_state('sync', tests_passed=success, workspace_fingerprint=_workspace_fingerprint_35(ctx), last_result='outbound')

    if success:
        print_prompt_block(
            "Tests are passing. Here's my current diff — could you review it "
            "for anything worth improving before I commit?"
        )
    else:
        print_prompt_block(
            "My tests are failing — here's the actual test output and my current diff. "
            "Please diagnose the failure and reply with a fix as a unified git diff."
        )
    return success


# ---------------------------------------------------------------------------
# diff — lightweight, no test run
# ---------------------------------------------------------------------------

@COMMANDS.register('diff', "just git diff -> clipboard (lightweight review)")
def cmd_diff(ctx: AppContext, args: list[str]) -> None:
    try:
        diff_text = ctx.env.git.diff() or "No uncommitted local changes found in git."
        untracked_section = build_untracked_section(ctx)
        output = f"=== LOCAL GIT DIFF DELTA ===\n{diff_text}{untracked_section}"
        ctx.copy_to_clipboard(output, label='diff')
        ctx.storage.save_state('diff', tests_passed=None, workspace_fingerprint=_workspace_fingerprint_35(ctx), last_result='outbound')
        UI.success(f"Git diff copied (~{estimate_tokens(output):,} tokens).")
        if untracked_section:
            UI.info("Included new/untracked files not yet tracked by git.")
        print_prompt_block(
            "Here's what I just changed locally. Take a look and let me know if it's correct, "
            "or reply with a fix as a unified git diff if something's off."
        )
    except Exception as e:
        UI.error(f"Failed to run git diff: {e}")


# ---------------------------------------------------------------------------
# apply — validated clipboard diff -> git apply
# ---------------------------------------------------------------------------

@COMMANDS.register('apply', "detect and validate model response; apply safe file changes", arg_hint='[file]')
def cmd_apply(ctx: AppContext, args: list[str]) -> None:
    """Phase-1 format-agnostic ingestion.

    Unified diffs remain first-class. Complete-file bundles and JSON manifests
    are converted into a local unified diff and validated with git apply --check.
    Model-supplied commands are detected and displayed, but NOT executed yet.
    """
    if args:
        source_path = Path(args[0])
        if not source_path.exists():
            UI.error(f"No such file: {source_path}")
            return
        UI.info(f"Reading model response from file: {source_path}...")
        raw_content = source_path.read_text(encoding='utf-8', errors='replace')
    else:
        UI.info("Reading model response from clipboard...")
        raw_content = ctx.read_clipboard()

    artifact = detect(raw_content)
    print_artifact_report(artifact)

    if artifact.kind == "empty":
        UI.error("Nothing to apply — the response is empty.")
        return

    if artifact.commands:
        UI.warn("Command/script content was detected. Phase 1 will NOT execute model-supplied commands.")

    if artifact.kind == "unified_diff":
        patch_content = sanitize_patch(raw_content)
    elif artifact.files:
        if not ctx.env.git.is_repo():
            UI.error("No .git directory found here — run this from your project root.")
            return
        patch_content, warnings = _make_unified_patch(artifact.files)
        artifact.warnings.extend(warnings)
        for warning in warnings:
            UI.warn(warning)
        patch_content = sanitize_patch(patch_content)
    else:
        UI.error("No safely actionable file change was detected.")
        UI.info("Accepted formats: unified diff, fenced files with filenames, or a JSON change manifest.")
        return

    if not patch_content.strip():
        UI.info("No file changes remain after normalization.")
        return
    if not ctx.env.git.is_repo():
        UI.error("No .git directory found here — run this from your project root.")
        return

    patch_path = Path("temp.patch")
    patch_path.write_text(patch_content, encoding='utf-8')
    try:
        with UI.spinner("Verifying normalized change with dry-run check..."):
            check_res = ctx.env.git.apply_check(patch_path)
        if check_res.returncode != 0:
            UI.error("Change verification failed — nothing was applied.")
            print(check_res.stderr or check_res.stdout)
            UI.info("The response was detected successfully, but its change cannot be applied cleanly to the current workspace.")
            return

        UI.success("Normalized change passed git dry-run validation.")
        if artifact.commands:
            UI.info("Commands detected above are informational only until command execution is added in a later phase.")

        checkpoint_created = create_checkpoint(ctx)
        with UI.spinner("Applying validated file changes..."):
            apply_res = ctx.env.git.apply(patch_path)
        if apply_res.returncode != 0:
            UI.error(f"Unexpected apply failure:\n{apply_res.stderr}")
            # The dry-run check passed against the tree as it stood *before*
            # the checkpoint — but create_checkpoint's `git stash push` just
            # rewrote that same tree back to HEAD to make room for the
            # checkpoint, so a real apply failure here is most often the
            # checkpoint invalidating its own just-passed check (e.g. the
            # file had uncommitted local edits the diff's context matched,
            # which the stash then reverted). Restore that stash immediately
            # rather than leaving the user's uncommitted work sitting in it
            # with no indication anything was stashed at all.
            if checkpoint_created:
                ref = find_checkpoint_ref(ctx)
                if ref:
                    with UI.spinner("Restoring your pre-apply state..."):
                        restore_res = ctx.env.git.stash_pop(ref)
                    if restore_res.returncode == 0:
                        UI.info("Your working tree has been restored to how it was before this apply attempt.")
                    else:
                        UI.warn(f"Could not auto-restore your pre-apply state: {restore_res.stderr.strip()}")
                        print(f"    Your local changes are safe in the stash ({ref}) — restore them with 'git stash pop' or 'python astra.py rollback'.")
            return

        UI.success("File changes applied successfully to workspace!")
        syntax_ok = run_syntax_preflight(patch_content)
        ctx.storage.save_state('apply', tests_passed=None)
        if not syntax_ok:
            return
        answer = UI.ask("Run tests now to confirm it works? (y/n): ").strip().lower()
        if answer == 'y':
            cmd_sync(ctx, [])
        else:
            UI.tip("Okay — run 'python astra.py sync' whenever you're ready to check.")
    finally:
        patch_path.unlink(missing_ok=True)


@COMMANDS.register('inspect', "detect and summarize the current model response without changing files")
def cmd_inspect(ctx: AppContext, args: list[str]) -> None:
    raw = (sys.stdin.read() if args and args[0] == '-' else Path(args[0]).read_text(encoding='utf-8', errors='replace')) if args else ctx.read_clipboard()
    artifact = detect(raw)
    print_artifact_report(artifact)
    if artifact.kind == 'unified_diff':
        UI.info("This response can be validated as a unified diff.")
    elif artifact.files:
        UI.info("These file artifacts can be normalized into a local unified diff.")
    elif artifact.commands:
        UI.warn("Commands were detected but are not executable by this phase of Astra.")
    else:
        UI.info("No recognized actionable artifact found.")


# ---------------------------------------------------------------------------
# rollback
# ---------------------------------------------------------------------------

@COMMANDS.register('rollback', "undo the last apply's checkpoint")
def cmd_rollback(ctx: AppContext, args: list[str]) -> None:
    if not ctx.env.git.is_repo():
        UI.error("No .git directory found here — run this from your project root.")
        return
    ref = find_checkpoint_ref(ctx)
    if not ref:
        UI.error(f"No '{CHECKPOINT_LABEL}' stash found. Nothing to roll back — "
                 "either you haven't run 'apply' yet, or you already rolled back.")
        return

    # Rollback means "discard whatever the patch did and restore the
    # pre-patch state" — so the current (post-patch) working tree changes
    # are expected to be thrown away here, not merged with the stash.
    UI.warn("This will discard the current changes in your working tree (the applied patch)")
    print(f"    and restore the state saved in '{CHECKPOINT_LABEL}'.")
    confirm = UI.ask("Continue? (y/n): ").strip().lower()
    if confirm != 'y':
        UI.info("Rollback cancelled. Your stash is still there if you change your mind.")
        return

    with UI.spinner("Restoring working tree..."):
        reset_res = ctx.env.git.reset_hard_head()
    if reset_res.returncode != 0:
        UI.error(f"Could not clear the working tree before rollback: {reset_res.stderr.strip()}")
        print(f"    Your checkpoint is still safe in the stash ({ref}) — nothing was lost.")
        return

    with UI.spinner("Restoring checkpoint..."):
        result = ctx.env.git.stash_pop(ref)
    if result.returncode == 0:
        UI.success(f"Rolled back to the state before the last apply (popped {ref}).")
    else:
        UI.error(f"Rollback failed: {result.stderr.strip()}")
        print(f"    Your checkpoint is still in the stash ({ref}) — resolve manually with 'git stash list'.")


# ---------------------------------------------------------------------------
# clean
# ---------------------------------------------------------------------------

@COMMANDS.register('clean', "remove temp.patch and __pycache__ clutter")
def cmd_clean(ctx: AppContext, args: list[str]) -> None:
    removed = []
    temp = Path('temp.patch')
    if temp.exists():
        temp.unlink()
        removed.append(str(temp))
    for cache_dir in Path('.').rglob('__pycache__'):
        if any(part in ctx.storage.EXCLUDE_DIRS for part in cache_dir.parts if part != '__pycache__'):
            continue
        shutil.rmtree(cache_dir, ignore_errors=True)
        removed.append(str(cache_dir))
    if removed:
        UI.success(f"Cleaned up {len(removed)} item(s):")
        for r in removed:
            print(f"    {r}")
    else:
        UI.info("Nothing to clean.")


# =============================================================================
# 4. EXTENSIBLE RULE PIPELINE FOR THE SMART DISPATCHER (`auto`)
# =============================================================================

@COMMANDS.register('auto', "smart dispatcher: inspects state, tells you what to do", aliases=('do',))
def cmd_auto(ctx: AppContext, args: list[str]) -> None:
    """Never applies or overwrites anything without confirmation. Walks
    AUTO_RULES in order until one of them claims the turn."""
    state = ctx.storage.load_state()
    if state:
        tests = state.get('tests_passed')
        tests_str = {True: 'passing', False: 'failing', None: 'not recorded'}.get(tests, 'unknown')
        UI.info(f"Last recorded action: {state.get('last_action', 'unknown')} "
                f"({state.get('timestamp', 'unknown')}) — tests were {tests_str}.")
    else:
        UI.info("No recorded state yet — this looks like a fresh start.")

    deps = AutoRuleDependencies(
        ctx=ctx,
        ui=UI,
        looks_like_diff=looks_like_diff,
        cmd_apply=cmd_apply,
        cmd_sync=cmd_sync,
        cmd_diff=cmd_diff,
    )
    auto_state = AutoState(ctx=ctx, state=state, deps=deps)
    evaluate_auto_rules(auto_state)


# =============================================================================
# ASTRA 3.5 — AUTONOMOUS OBSERVE / PLAN / VALIDATE / RECOVER LOOP
# =============================================================================

@dataclass
class LoopDecision:
    action: str
    confidence: float
    reason: str
    requires_confirmation: bool = False


def _print_plan_35(plan: dict) -> None:
    print('ASTRA 3.5 ACTION PLAN')
    print()
    print(f"Action ID:   {plan['action_id']}")
    print(f"Artifact:    {plan['artifact_kind']} ({plan['confidence']:.0%})")
    print(f"Risk:        {plan['risk'].upper()}")
    print(f"Project:     {plan['project']['language']}")
    print()
    if plan['files']:
        print('Files:')
        for f in plan['files']:
            state = 'no-op' if f.get('changed') is False else f['operation']
            print(f"  [{state:<6}] {f['path']}")
    else:
        print('Files:       none')
    if plan['commands']:
        print('Commands:')
        for c in plan['commands']:
            print(f"  [{c['risk'].upper():<7}] {c['command']}")
    else:
        print('Commands:    none')
    print()
    print('Dry-run only: no files or model commands were executed.')


@COMMANDS.register('plan', 'build a dry-run action plan from the current model response')
def cmd_plan_35(ctx: AppContext, args: list[str]) -> None:
    raw = Path(args[0]).read_text(encoding='utf-8', errors='replace') if args else ctx.read_clipboard()
    artifact = detect(raw)
    if artifact.kind == 'empty':
        UI.info('No model response found.')
        return
    plan = _plan_35(ctx, artifact)
    _print_plan_35(plan)
    if plan['risk'] in {'high', 'unknown'}:
        UI.warn('This plan is not eligible for unattended execution.')


@COMMANDS.register('loop', 'observe the workspace and model response, then choose the next safe action')
def cmd_loop_35(ctx: AppContext, args: list[str]) -> None:
    raw = Path(args[0]).read_text(encoding='utf-8', errors='replace') if args else ctx.read_clipboard()
    artifact = detect(raw)
    state = ctx.storage.load_state()
    current_fp = _workspace_fingerprint_35(ctx)
    saved_fp = state.get('workspace_fingerprint')
    stale = bool(saved_fp and saved_fp != current_fp)

    if not raw.strip():
        action, confidence, reason, confirm = 'wait', 1.0, 'Clipboard is empty.', False
    elif stale:
        action, confidence, reason, confirm = 'rebase_response', .99, 'Workspace changed since the recorded model context.', True
    elif artifact.kind == 'unknown':
        action, confidence, reason, confirm = 'inspect', artifact.confidence, 'Response is not confidently actionable.', False
    elif any(c.risk in {'high', 'unknown'} for c in artifact.commands):
        action, confidence, reason, confirm = 'review', artifact.confidence, 'Unsafe or unknown commands require explicit review.', True
    else:
        action, confidence, reason, confirm = 'plan', artifact.confidence, 'A recognized artifact is ready for a dry-run plan.', False

    decision = LoopDecision(
        action=action,
        confidence=confidence,
        reason=reason,
        requires_confirmation=confirm,
    )

    print('ASTRA 3.5 LOOP')
    print()
    print(f'Workspace fingerprint: {current_fp[:16]}')
    print(f'Response:              {artifact.kind} ({artifact.confidence:.0%})')
    print(f'Stale:                 {"YES" if stale else "NO"}')
    print(f'Next action:           {decision.action}')
    print(f'Confidence:            {decision.confidence:.0%}')
    print(f'Reason:                {decision.reason}')
    if decision.requires_confirmation:
        print('Confirmation:          REQUIRED')


@COMMANDS.register('recover', 'generate a fresh recovery prompt from the current workspace')
def cmd_recover_35(ctx: AppContext, args: list[str]) -> None:
    failure = ' '.join(args).strip() if args else ''
    try:
        if not ctx.env.git.is_repo():
            status = 'git status unavailable'
        else:
            status = ctx.env.git.status_porcelain()
    except Exception:
        status = 'git status unavailable'
    prompt = (
        'ASTRA RECOVERY REQUEST\n\n'
        'The previous model-generated change did not complete successfully.\n'
        'Work against the CURRENT workspace, not an older copy.\n\n'
        f'Failure:\n{failure or "The previous Astra action failed validation or application."}\n\n'
        f'Current Git status:\n{status.strip() or "clean"}\n\n'
        'Return the smallest correction required for the current workspace. '
        'Use any Astra-supported artifact format. Do not assume the previous patch still applies.'
    )
    if ctx.copy_to_clipboard(prompt, label='recovery'):
        UI.success('Recovery prompt copied to clipboard.')


# =============================================================================
# ASTRA 3.5 FINAL — CONTROLLED AUTONOMOUS LOOP
#
# 3.5 turns the Phase-1/2/3 pieces into a conservative observation -> plan ->
# validation -> execution -> verification loop. It never executes an arbitrary
# model-supplied shell line just because a heuristic labeled it "low".
# Only commands in the exact read/validation allow-list below can run unattended.
# Medium/high/unknown commands stay approval-gated.
# =============================================================================

def _record_35(ctx: AppContext, action: str, **extra) -> dict:
    state = ctx.storage.load_state()
    state.update(extra)
    state['last_action'] = action
    state['timestamp'] = time.strftime('%Y-%m-%d %H:%M:%S')
    try:
        ctx.storage.STATE_PATH.write_text(json.dumps(state, indent=2), encoding='utf-8')
        ctx.storage.ensure_gitignored(ctx.storage.STATE_PATH.name)
    except Exception as e:
        UI.warn(f'Could not persist Astra 3.5 state: {e}')
    return state


def _project_profile_final_35(ctx: AppContext) -> dict:
    root = Path('.')
    markers = []
    if (root / 'pyproject.toml').exists() or (root / 'requirements.txt').exists() or (root / 'pytest.ini').exists():
        markers.append('python')
    if (root / 'package.json').exists():
        markers.append('javascript')
        if (root / 'tsconfig.json').exists():
            markers.append('typescript')
    if (root / 'go.mod').exists(): markers.append('go')
    if (root / 'Cargo.toml').exists(): markers.append('rust')
    if (root / 'pom.xml').exists(): markers.append('maven')
    if (root / 'build.gradle').exists() or (root / 'build.gradle.kts').exists(): markers.append('gradle')
    if (root / 'Makefile').exists() or (root / 'makefile').exists(): markers.append('make')
    language = 'unknown'
    for candidate in ('typescript', 'python', 'go', 'rust', 'maven', 'gradle', 'javascript', 'make'):
        if candidate in markers:
            language = candidate
            break
    tests = []
    if 'python' in markers:
        tests += ['pytest', 'python -m pytest']
    if 'javascript' in markers:
        tests += ['npm test']
    if 'typescript' in markers:
        tests += ['npm run typecheck', 'npx tsc --noEmit']
    if 'go' in markers: tests += ['go test ./...']
    if 'rust' in markers: tests += ['cargo test']
    if 'maven' in markers: tests += ['mvn test']
    if 'gradle' in markers: tests += ['gradle test']
    return {'language': language, 'markers': markers, 'test_candidates': tests}


def _plan_summary_35_final(ctx: AppContext, raw: str) -> tuple[DetectedArtifact, dict]:
    artifact = detect(raw)
    plan = _plan_35(ctx, artifact)
    # Commands marked low by the parser are still not automatically executable
    # unless the exact command passes the allow-list.
    for c in plan.get('commands', []):
        c['unattended_allowed'] = allowed_unattended(c['command'])
        if not c['unattended_allowed'] and c['risk'] == 'low':
            c['effective_risk'] = 'review'
        else:
            c['effective_risk'] = c['risk']
    if any(c['effective_risk'] in {'high', 'unknown', 'review'} for c in plan.get('commands', [])):
        plan['risk'] = 'high'
    plan['project'] = _project_profile_final_35(ctx)
    return artifact, plan


@COMMANDS.register('doctor', 'inspect project tooling and Astra execution capabilities')
def cmd_doctor_35(ctx: AppContext, args: list[str]) -> None:
    profile = _project_profile_final_35(ctx)
    print('ASTRA 3.5 DOCTOR')
    print()
    print(f"Project language: {profile['language']}")
    print(f"Project markers:  {', '.join(profile['markers']) or 'none detected'}")
    print(f"Test candidates:  {', '.join(profile['test_candidates']) or 'none detected'}")
    print(f"Git repository:   {'yes' if ctx.env.git.is_repo() else 'no'}")
    print(f"Clipboard:        {'available' if ctx.read_clipboard() != '' else 'empty/unavailable'}")
    print(f"Python:           {sys.executable}")
    print(f"Safe commands:    {len(SAFE_COMMAND_PATTERNS_35)} exact patterns")


@COMMANDS.register('run-safe', 'run one exact allow-listed validation/read-only command')
def cmd_run_safe_35(ctx: AppContext, args: list[str]) -> None:
    command = ' '.join(args).strip()
    if not command:
        UI.error("Usage: python astra.py run-safe <command>")
        return
    if not allowed_unattended(command):
        UI.error('Blocked: command is not in the unattended allow-list.')
        UI.info('Use the normal shell yourself for anything outside Astra\'s safe validation/read-only policy.')
        return
    ok, output = run_safe_command(command, Path('.'))
    print(output.rstrip())
    if ok:
        UI.success('Safe command completed successfully.')
    else:
        UI.error('Safe command failed.')


def _apply_artifact_non_interactive(ctx: AppContext, raw: str, artifact) -> ApplyResult:
    """Apply one already-detected artifact without interactive prompts.

    For tracked dirty workspaces, the existing ASTRA checkpoint is created only
    after git.apply --check succeeds. The checkpoint is resolved through the
    existing CHECKPOINT_LABEL resolver; no arbitrary stash index is guessed.
    """
    from ..automation.decisions import ApplyResult, BlockReason

    if not artifact or artifact.kind in {'empty', 'unknown'} or not artifact.files:
        return ApplyResult(
            success=False,
            mutation_attempted=False,
            error="No actionable artifact files found",
            block_reason=BlockReason.NO_ACTIONABLE_CHANGES,
        )

    if ctx.env.git.untracked_files():
        return ApplyResult(
            success=False,
            mutation_attempted=False,
            error="Untracked files are present; autonomous checkpointing is unsafe.",
            block_reason=BlockReason.UNTRACKED_FILES_PRESENT,
        )

    if artifact.kind == 'unified_diff':
        patch_text = sanitize_patch(raw)
    else:
        patch_text, warnings = _make_unified_patch(artifact.files)
        for warning in warnings:
            UI.warn(warning)
        patch_text = sanitize_patch(patch_text)

    if not patch_text.strip():
        return ApplyResult(
            success=False,
            mutation_attempted=False,
            error="Empty patch generated from artifact",
            block_reason=BlockReason.NO_ACTIONABLE_CHANGES,
        )

    dirty = bool(ctx.env.git.has_uncommitted_changes())
    patch_path = Path("temp.patch")
    checkpoint_created = False
    checkpoint_ref = None

    try:
        patch_path.write_text(patch_text, encoding='utf-8')
        check_res = ctx.env.git.apply_check(patch_path)
        if check_res.returncode != 0:
            return ApplyResult(
                success=False,
                mutation_attempted=False,
                error=f"git.apply_check failed: {check_res.stderr.strip()}",
                block_reason=BlockReason.APPLY_CHECK_FAILED,
            )

        if dirty:
            checkpoint_created = bool(create_checkpoint(ctx))
            if not checkpoint_created:
                return ApplyResult(
                    success=False,
                    mutation_attempted=False,
                    error="Checkpoint creation failed on dirty workspace; aborting before mutation.",
                    block_reason=BlockReason.CHECKPOINT_FAILED,
                )

            checkpoint_ref = find_checkpoint_ref(ctx)
            if not checkpoint_ref:
                return ApplyResult(
                    success=False,
                    mutation_attempted=False,
                    checkpoint_created=True,
                    checkpoint_ref=None,
                    error=(
                        "Checkpoint was created but its exact checkpoint_ref could not be resolved; "
                        "aborting before mutation without resetting or guessing a stash."
                    ),
                    block_reason=BlockReason.CHECKPOINT_REF_MISSING,
                )

            recheck_res = ctx.env.git.apply_check(patch_path)
            if recheck_res.returncode != 0:
                restore_res = ctx.env.git.stash_pop(checkpoint_ref)
                error = f"git.apply_check failed after checkpointing: {recheck_res.stderr.strip()}"
                if restore_res.returncode != 0:
                    error += f"; checkpoint restore also failed: {restore_res.stderr.strip()}"
                    block_reason = BlockReason.CHECKPOINT_FAILED
                else:
                    block_reason = BlockReason.APPLY_CHECK_FAILED
                return ApplyResult(
                    success=False,
                    mutation_attempted=False,
                    checkpoint_created=True,
                    checkpoint_ref=checkpoint_ref,
                    error=error,
                    block_reason=block_reason,
                )

        apply_res = ctx.env.git.apply(patch_path)
        if apply_res.returncode != 0:
            return ApplyResult(
                success=False,
                mutation_attempted=True,
                checkpoint_created=checkpoint_created,
                checkpoint_ref=checkpoint_ref,
                error=f"git.apply failed: {apply_res.stderr.strip()}",
                block_reason=BlockReason.APPLY_FAILED,
            )

        if not run_syntax_preflight(patch_text):
            return ApplyResult(
                success=False,
                mutation_attempted=True,
                checkpoint_created=checkpoint_created,
                checkpoint_ref=checkpoint_ref,
                error="Syntax preflight check failed",
                block_reason=BlockReason.SYNTAX_PREFLIGHT_FAILED,
            )

        return ApplyResult(
            success=True,
            mutation_attempted=True,
            checkpoint_created=checkpoint_created,
            checkpoint_ref=checkpoint_ref,
        )
    finally:
        patch_path.unlink(missing_ok=True)


@COMMANDS.register('autopilot', 'observe, plan, apply file changes, run safe validation, and recover on failure')
def cmd_autopilot_35(ctx: AppContext, args: list[str]) -> None:
    """One conservative end-to-end turn using the bounded turn engine."""
    from ..automation.decisions import BlockReason, TurnStatus
    from ..automation.recovery import execute_checkpoint_rollback
    from ..automation.turn import AutonomousTurnEngine
    from ..memory.manager import EngineeringMemoryEngine

    yes = '--yes' in args or '-y' in args
    source_args = [a for a in args if a not in {'--yes', '-y'}]
    source_path = source_args[0] if source_args else None
    raw = (
        Path(source_path).read_text(encoding='utf-8', errors='replace')
        if source_path
        else ctx.read_clipboard()
    )
    if not raw.strip():
        UI.info('No model response found.')
        return

    artifact, plan = _plan_summary_35_final(ctx, raw)
    print_artifact_report(artifact)
    _print_plan_35(plan)

    memory_engine = EngineeringMemoryEngine(ctx.storage)

    result = AutonomousTurnEngine(
        ctx,
        memory_engine=memory_engine,
    ).execute_turn(
        raw_response=raw,
        artifact=artifact,
        plan=plan,
        yes=yes,
        apply_fn=_apply_artifact_non_interactive,
        get_fingerprint_fn=_workspace_fingerprint_35,
        confirm_fn=UI.ask,
        record_fn=_record_35,
        rollback_fn=execute_checkpoint_rollback,
    )

    if result.status == TurnStatus.BLOCKED:
        block_reason = result.metadata.get('block_reason')
        if block_reason == BlockReason.STALE_WORKSPACE:
            UI.error('STALE RESPONSE — workspace changed since the recorded outbound context. Apply blocked.')
            UI.info("Run 'python astra.py pack' or 'python astra.py diff' to refresh the model context.")
        elif block_reason == BlockReason.UNTRACKED_FILES_PRESENT:
            UI.error('Blocked: untracked files are present in the workspace. Autonomous checkpointing is unsafe.')
        elif block_reason == BlockReason.NO_ACTIONABLE_CHANGES:
            if getattr(artifact, 'commands', None):
                UI.warn('Commands detected, but there are no file changes to apply automatically.')
            else:
                UI.error('No actionable file changes detected.')
        elif block_reason == BlockReason.HIGH_RISK_COMMANDS:
            UI.warn('This response contains commands that are not eligible for unattended execution.')
            for command in plan.get('commands', []):
                print(f"    [{command.get('effective_risk', 'UNKNOWN').upper()}] {command.get('command')}")
            UI.info('Review with: python astra.py plan')
        elif block_reason == BlockReason.NO_VERIFICATION_CANDIDATE:
            UI.warn('No approved verification candidate found for project profile. Turn requires review.')
            UI.info('Review with: python astra.py plan')
        elif block_reason in {
            BlockReason.CHECKPOINT_FAILED,
            BlockReason.CHECKPOINT_REF_MISSING,
            BlockReason.APPLY_CHECK_FAILED,
            BlockReason.APPLY_FAILED,
            BlockReason.SYNTAX_PREFLIGHT_FAILED,
        }:
            UI.error(f'Autonomous apply blocked: {result.failure_reason}')
    elif result.status == TurnStatus.STOPPED_BY_USER:
        UI.info('Autopilot stopped before mutation.')
    elif result.status == TurnStatus.NO_MUTATION:
        UI.warn('No workspace change was observed after apply; stopping the turn.')
        if result.rollback_attempted and not result.rollback_succeeded:
            UI.error(f'Rollback failed: {result.rollback_message}')
    elif result.status == TurnStatus.RECOVERY_REQUIRED:
        if result.rollback_attempted:
            if result.rollback_succeeded:
                UI.warn('Pre-apply workspace checkpoint was automatically restored.')
            else:
                UI.error(f'Rollback failed: {result.rollback_message}')
        UI.error('Validation failed. A fresh recovery prompt was copied to the clipboard.')
    elif result.status == TurnStatus.SUCCEEDED:
        UI.success('ASTRA 3.5 autopilot turn completed.')


def cmd_recovery_text_35(ctx: AppContext, failure: str) -> str:
    from ..automation.recovery import build_recovery_prompt, capture_git_status
    return build_recovery_prompt(failure, capture_git_status(ctx))


# Patch the existing recover handler's prompt generation by wrapping only its
# content source; the public command name and Gucci-facing text remain intact.



@COMMANDS.register(
    'memory',
    'inspect, add, verify, list, retrieve, or export engineering memory',
)
def cmd_memory_35(ctx: AppContext, args: list[str]) -> None:
    """Deterministic engineering-memory CLI."""
    from ..memory.manager import EngineeringMemoryEngine
    from ..memory.models import MemoryCategory, MemoryFilter

    engine = EngineeringMemoryEngine(ctx.storage)

    if not args or args[0] in {'inspect'}:
        summary = engine.state_summary()
        print("ASTRA ENGINEERING MEMORY")
        print(f"  Total:      {summary['total']}")
        print(f"  Verified:   {summary['verified']}")
        print(f"  Unverified: {summary['unverified']}")
        print("  Categories:")
        for name, count in summary["categories"].items():
            print(f"    {name}: {count}")
        return

    subcmd = args[0]

    if subcmd == 'add':
        if len(args) < 5:
            UI.info(
                "Usage: python astra.py memory add "
                "<category> <title> <statement> <evidence> "
                "[path] [version] [tags]"
            )
            return

        try:
            category = MemoryCategory(args[1])
        except ValueError:
            UI.error(f"Unknown memory category: {args[1]}")
            return

        path = args[5] if len(args) > 5 else None
        version = args[6] if len(args) > 6 else "v1.3.0-rc1"
        tags = (
            tuple(x for x in args[7].split(",") if x)
            if len(args) > 7
            else ()
        )

        record = engine.add_record(
            category=category,
            title=args[2],
            statement=args[3],
            evidence=args[4],
            path=path,
            version=version,
            tags=tags,
        )

        print(f"UNVERIFIED RECORD CREATED: {record.record_id}")
        return

    if subcmd == 'verify':
        if len(args) < 2:
            UI.info("Usage: python astra.py memory verify <record_id> [evidence]")
            return

        evidence = args[2] if len(args) > 2 else None
        record = engine.verify_record(
            args[1],
            verifier="cli_user",
            verification_evidence=evidence,
        )

        if record is None:
            UI.error(f"Memory record not found: {args[1]}")
        else:
            UI.success(f"Memory record verified: {record.record_id}")
        return

    if subcmd == 'list':
        category = None
        if len(args) > 1:
            try:
                category = MemoryCategory(args[1])
            except ValueError:
                UI.error(f"Unknown memory category: {args[1]}")
                return

        records = engine.list_records(
            MemoryFilter(
                category=category,
                verified_only=False,
            )
        )

        for record in records:
            state = "VERIFIED" if record.is_verified else "UNVERIFIED"
            print(
                f"[{state}] "
                f"{record.category.value.upper():<12} "
                f"{record.record_id}"
            )
        print(f"\n{len(records)} record(s)")
        return

    if subcmd == 'retrieve':
        records = engine.retrieve_records(
            MemoryFilter(verified_only=True)
        )

        for record in records:
            print(
                f"[VERIFIED] "
                f"{record.category.value.upper():<12} "
                f"{record.title}: {record.statement}"
            )
        return

    if subcmd in {'export', 'context'}:
        path = args[1] if len(args) > 1 else None
        print(engine.export_context(path=path))
        return

    UI.info(
        "Usage: python astra.py memory "
        "[inspect | add | verify | list | retrieve | export]"
    )



@COMMANDS.register('task-plan', 'decompose a bounded task session and display verified memory context')
def cmd_task_plan_40(ctx: AppContext, args: list[str]) -> None:
    from ..automation.decomposition import decompose_task_input
    from ..automation.session import BoundedTaskSessionEngine
    from ..memory.manager import EngineeringMemoryEngine

    source = Path(args[0]).read_text(encoding='utf-8', errors='replace') if args else ctx.read_clipboard()
    if not source.strip():
        UI.info('No task input found.')
        return

    session = decompose_task_input(source, task_description='Task Plan Dry Run')
    engine = BoundedTaskSessionEngine(ctx, memory_engine=EngineeringMemoryEngine(ctx.storage))
    memory = engine.retrieve_verified_memory()

    print('ASTRA BOUNDED TASK PLAN')
    print(f'Session ID: {session.session_id}')
    print(f'Steps:      {len(session.steps)}')
    print(f'Max steps:  {session.max_steps}')
    print(f'Memory:     {"available" if memory else "none"}')
    for step in session.steps:
        scope = ', '.join(step.declared_files) if step.declared_files else 'any'
        print(f'  [{step.step_index + 1}] {step.title} (scope: {scope})')


@COMMANDS.register('task', 'execute a bounded multi-step engineering task using existing ASTRA turn safety')
def cmd_task_40(ctx: AppContext, args: list[str]) -> None:
    from ..automation.decomposition import decompose_task_input
    from ..automation.recovery import execute_checkpoint_rollback
    from ..automation.session import BoundedTaskSessionEngine
    from ..memory.manager import EngineeringMemoryEngine

    yes = '--yes' in args or '-y' in args
    source_args = [arg for arg in args if arg not in {'--yes', '-y'}]
    source = Path(source_args[0]).read_text(encoding='utf-8', errors='replace') if source_args else ctx.read_clipboard()
    if not source.strip():
        UI.info('No task input found.')
        return

    session = decompose_task_input(source, task_description='Autonomous Task Session')
    engine = BoundedTaskSessionEngine(ctx, memory_engine=EngineeringMemoryEngine(ctx.storage))
    result = engine.run_session(
        session=session,
        yes=yes,
        plan_summary_fn=_plan_summary_35_final,
        apply_fn=_apply_artifact_non_interactive,
        get_fingerprint_fn=_workspace_fingerprint_35,
        confirm_fn=UI.ask,
        record_fn=_record_35,
        rollback_fn=execute_checkpoint_rollback,
    )

    print('ASTRA BOUNDED TASK SESSION')
    print(f'Session:   {result.session_id}')
    print(f'Status:    {result.status.value}')
    print(f'Completed: {result.completed_steps}/{result.total_steps}')
    print(f'Memory:    {"yes" if result.memory_context_used else "no"}')
    if result.failed_step_index is not None:
        print(f'Failed:    step {result.failed_step_index + 1}')
    if result.reason:
        print(f'Reason:    {result.reason}')

    if result.status.value == 'completed':
        UI.success('Bounded task session completed successfully.')
    elif result.status.value == 'recovery_required':
        UI.error('Bounded task session requires recovery.')
    elif result.status.value == 'stopped_by_user':
        UI.info('Bounded task session stopped by user.')
    elif result.status.value == 'max_steps_exceeded':
        UI.warn('Bounded task session reached its maximum step bound.')
    else:
        UI.error(f'Bounded task session did not complete: {result.reason or "blocked"}')

@COMMANDS.register('task-run', 'execute an executable evidence-grounded task plan')
def cmd_task_run_40(ctx: AppContext, args: list[str]) -> None:
    import json
    from ..automation.recovery import execute_checkpoint_rollback
    from ..automation.session import BoundedTaskSessionEngine
    from ..automation.session_models import SessionTerminalStatus
    from ..memory.manager import EngineeringMemoryEngine
    from ..planning.autonomous import EvidenceGroundedPlanner
    from ..planning.evidence import EvidenceCollector
    from ..planning.normalizer import normalize_task_goal
    from ..planning.observation import observe_repository

    yes = '--yes' in args or '-y' in args
    source_args = [x for x in args if x not in {'--yes', '-y'}]
    source = (
        Path(source_args[0]).read_text(encoding='utf-8', errors='replace')
        if source_args and Path(source_args[0]).exists()
        else (' '.join(source_args).strip() or ctx.read_clipboard())
    )

    if not source.strip():
        UI.info('Usage: python astra.py task-run [--yes] <executable plan json>')
        return

    try:
        payload = json.loads(source)
    except (TypeError, ValueError):
        UI.error('task-run requires JSON input.')
        return

    if not isinstance(payload, dict) or not payload.get('goal'):
        UI.error('task-run input requires a non-empty "goal".')
        return

    goal = normalize_task_goal(
        str(payload['goal']),
        explicit_files=payload.get('files'),
        explicit_verification=payload.get('verification'),
        constraints=payload.get('constraints'),
    )
    observation = observe_repository(ctx)
    memory = EngineeringMemoryEngine(ctx.storage)
    evidence = EvidenceCollector(memory).collect_evidence(goal, observation)
    plan = EvidenceGroundedPlanner().create_plan(
        goal,
        observation,
        evidence,
        executable_payloads=payload.get('steps'),
    )

    if plan.is_blocked:
        UI.error(
            'Task plan blocked: '
            f'{plan.metadata.get("block_reason", "blocked")}'
        )
        return

    if not plan.is_executable:
        UI.error(
            'Task plan is dry-run only. '
            'Executable raw_response/patch payloads are required.'
        )
        return

    result = BoundedTaskSessionEngine(
        ctx,
        memory_engine=memory,
    ).run_plan(
        plan=plan,
        yes=yes,
        plan_summary_fn=_plan_summary_35_final,
        apply_fn=_apply_artifact_non_interactive,
        get_fingerprint_fn=_workspace_fingerprint_35,
        confirm_fn=UI.ask,
        record_fn=_record_35,
        rollback_fn=execute_checkpoint_rollback,
    )

    print('ASTRA EVIDENCE-GROUNDED TASK RUN')
    print(f'Plan:      {plan.plan_id}')
    print(f'Status:    {result.status.value}')
    print(f'Completed: {result.completed_steps}/{result.total_steps}')
    if result.reason:
        print(f'Reason:    {result.reason}')

    if result.status == SessionTerminalStatus.COMPLETED:
        UI.success('Evidence-grounded task plan completed successfully.')
    elif result.status == SessionTerminalStatus.RECOVERY_REQUIRED:
        UI.error('Task plan requires recovery.')
    else:
        UI.warn('Task plan did not complete.')

# =============================================================================
# entrypoint
# =============================================================================

def build_context() -> AppContext:
    env = Environment()
    storage = StorageManager(env)
    return AppContext(env=env, storage=storage)



@COMMANDS.register(
    'autonomous-run',
    'run one bounded plan-orchestrate-replan cycle through existing ASTRA safety',
)
def cmd_autonomous_run_80(ctx: AppContext, args: list[str]) -> None:
    """Run the v1.8 bounded autonomous orchestrator."""
    import json

    from ..automation.orchestrator import BoundedAutonomousOrchestrator

    yes = '--yes' in args or '-y' in args
    source_args = [x for x in args if x not in {'--yes', '-y'}]

    source = (
        Path(source_args[0]).read_text(
            encoding='utf-8',
            errors='replace',
        )
        if source_args and Path(source_args[0]).exists()
        else (' '.join(source_args).strip() or ctx.read_clipboard())
    )

    if not source.strip():
        UI.info(
            'Usage: python astra.py autonomous-run [--yes] '
            '<goal or JSON task manifest>'
        )
        return

    executable_payloads = None
    replan_payloads = None
    goal_text = source

    if source.lstrip().startswith('{'):
        try:
            payload = json.loads(source)
        except (TypeError, ValueError):
            payload = None

        if isinstance(payload, dict):
            goal_text = str(payload.get('goal', '')).strip() or source
            executable_payloads = payload.get('steps')

            repl = payload.get('replan_steps')
            if isinstance(repl, list):
                replan_payloads = repl

    from ..automation.recovery import execute_checkpoint_rollback

    result = BoundedAutonomousOrchestrator(
        ctx,
        max_steps=5,
    ).run_goal(
        goal_text,
        executable_payloads=executable_payloads,
        replan_payloads=replan_payloads,
        yes=yes,
        plan_summary_fn=_plan_summary_35_final,
        apply_fn=_apply_artifact_non_interactive,
        get_fingerprint_fn=_workspace_fingerprint_35,
        confirm_fn=UI.ask,
        record_fn=_record_35,
        rollback_fn=execute_checkpoint_rollback,
    )

    print('ASTRA BOUNDED AUTONOMOUS ORCHESTRATION')
    print(f'Goal:              {result.goal}')
    print(f'Initial Plan:      {result.initial_plan_id}')
    print(f'Initial Status:    {result.initial_status}')
    print(
        f'Initial Progress:  {result.initial_completed_steps}/'
        f'{result.initial_total_steps}'
    )
    print(f'Replanned:         {result.replanned}')

    if result.replanned:
        print(f'Replan ID:         {result.replan_id}')
        print(f'Replan Status:     {result.replan_status}')
        print(
            f'Replan Progress:   {result.replan_completed_steps}/'
            f'{result.replan_total_steps}'
        )

    if result.reason:
        print(f'Reason:            {result.reason}')

    if result.succeeded:
        UI.success('Bounded autonomous orchestration completed.')
    else:
        UI.warn('Bounded autonomous orchestration stopped without completion.')


@COMMANDS.register(
    'autonomous-cycle',
    'run one complete bounded autonomous engineering cycle',
)
def cmd_autonomous_cycle_90(ctx: AppContext, args: list[str]) -> None:
    """Run the v1.9 final bounded autonomous engineering cycle."""
    from ..automation.cycle import (
        BoundedAutonomousEngineeringCycle,
        parse_cycle_input,
    )

    yes = '--yes' in args or '-y' in args
    source_args = [x for x in args if x not in {'--yes', '-y'}]

    source = (
        Path(source_args[0]).read_text(
            encoding='utf-8',
            errors='replace',
        )
        if source_args and Path(source_args[0]).exists()
        else (' '.join(source_args).strip() or ctx.read_clipboard())
    )

    goal, executable_payloads, replan_payloads = parse_cycle_input(source)

    if not goal:
        UI.info(
            'Usage: python astra.py autonomous-cycle [--yes] '
            '<goal or JSON manifest>'
        )
        return

    from ..automation.recovery import execute_checkpoint_rollback

    result = BoundedAutonomousEngineeringCycle(
        ctx,
        max_steps=5,
    ).run(
        goal,
        executable_payloads=executable_payloads,
        replan_payloads=replan_payloads,
        yes=yes,
        plan_summary_fn=_plan_summary_35_final,
        apply_fn=_apply_artifact_non_interactive,
        get_fingerprint_fn=_workspace_fingerprint_35,
        confirm_fn=UI.ask,
        record_fn=_record_35,
        rollback_fn=execute_checkpoint_rollback,
    )

    print('ASTRA FINAL BOUNDED AUTONOMOUS CYCLE')
    print(f'Goal:          {result.goal}')
    print(f'State:         {result.state.value}')
    print(f'Initial Plan:  {result.orchestration.initial_plan_id}')
    print(f'Initial Status:{result.orchestration.initial_status}')
    print(
        f'Initial Steps: {result.orchestration.initial_completed_steps}/'
        f'{result.orchestration.initial_total_steps}'
    )
    print(f'Replanned:     {result.orchestration.replanned}')

    if result.orchestration.replanned:
        print(f'Replan ID:     {result.orchestration.replan_id}')
        print(f'Replan Status: {result.orchestration.replan_status}')
        print(
            f'Replan Steps:  {result.orchestration.replan_completed_steps}/'
            f'{result.orchestration.replan_total_steps}'
        )

    print(f'Reason:        {result.orchestration.reason}')

    if result.recovery_bundle is not None:
        print()
        print(result.recovery_bundle.render())

    if result.succeeded:
        UI.success('ASTRA final bounded autonomous cycle completed.')
    elif result.state.value == 'recovering':
        UI.error('ASTRA cycle requires recovery; see the recovery bundle above.')
    else:
        UI.warn('ASTRA autonomous cycle stopped without completion.')

def main() -> None:
    ctx = build_context()

    # Bare invocation -> expose the complete CLI contract.
    # The smart dispatcher remains available explicitly through `auto` / `do`.
    if len(sys.argv) < 2:
        print(COMMANDS.usage())
        return

    arg = sys.argv[1]

    if arg in ('-h', '--help'):
        print(COMMANDS.usage())
        return

    spec = COMMANDS.get(arg)
    if spec is None:
        UI.error(f"Unknown command '{arg}'.\n")
        print(COMMANDS.usage())
        sys.exit(1)

    spec.handler(ctx, sys.argv[2:])


from astra.automation.rules import (
    AUTO_RULES,
    AutoRuleDependencies,
    AutoState,
    auto_rule,
    evaluate_auto_rules,
    rule_pending_patch,
    rule_failing_tests,
    rule_uncommitted_changes,
    rule_nothing_to_do,
)


if __name__ == '__main__':
    main()
