"""Format-tolerant, side-effect-free response detection for Astra 3.5.

The detector never writes files and never executes model-supplied commands.  It
normalizes common chatbot output into the legacy-compatible artifact model so
existing planning/execution code can consume the result while the detection
policy lives here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from ..models.artifacts import FileArtifact, CommandArtifact, DetectedArtifact

FENCE_RE = re.compile(r"```(?P<lang>[^\n`]*)\n(?P<body>.*?)```", re.S)
FILE_HEADER_RE = re.compile(
    r"^(?:#{1,6}\s*)?(?:FILE|File|file|PATH|Path|path)\s*[:=]\s*`?([^`\n]+?)`?\s*$",
    re.M,
)
MARKDOWN_FILE_RE = re.compile(r"^#{1,6}\s+`?([^`\n]+\.[A-Za-z0-9_+.-]+)`?\s*$", re.M)
GENERIC_HEADING_RE = re.compile(r"^#{1,6}\s+`?([^`\n]+)`?\s*$", re.M)
SHELL_LANGS = {
    "bash", "sh", "shell", "zsh", "fish", "console", "terminal",
    "cmd", "bat", "batch", "powershell", "pwsh", "ps1",
}


def safe_relative_path(value: str) -> Optional[str]:
    """Return a normalized relative path, otherwise None for unsafe paths."""
    p = (value or "").strip().strip("`").strip().strip('"').strip("'")
    p = p.replace("\\", "/")
    if not p or p.startswith("/") or p.startswith("~") or re.match(r"^[A-Za-z]:/", p):
        return None
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if ".." in parts:
        return None
    return "/".join(parts) if parts else None


def _unsafe_path_reason(value: str) -> bool:
    p = (value or "").strip().strip("`").strip().strip('"').strip("'").replace("\\", "/")
    return bool(p and (p.startswith("/") or p.startswith("~") or re.match(r"^[A-Za-z]:/", p) or ".." in p.split("/")))


def _classify_command(command: str) -> str:
    x = command.strip().lower()

    # A heredoc uses '<' as syntax, but the redirection itself is not
    # evidence of a dangerous command. Classify the complete construct
    # from its actual payload instead.
    if re.search(r'<<-?\s*[\'"]?[a-z_][a-z0-9_]*[\'"]?', x):
        lines = x.splitlines()
        payload = "\n".join(lines[1:-1]).strip() if len(lines) >= 3 else ""
        if payload:
            return _classify_command(payload)
        x = lines[0].strip()

    high = (
        "rm -rf", "rm -fr", "git reset --hard", "git clean -fd", "sudo ",
        "mkfs", "dd if=", "shutdown", "reboot", "chmod 777", "curl ",
        "wget ", "| bash", "| sh", "| zsh", "bash -c", "sh -c", "pwsh -c",
        "powershell -command", "invoke-expression", "iex ", "start-process", "remove-item ",
        "python -c", "python3 -c", "node -e", "$(`", "$(", "`rm ",
        "nc -e", "nc -l", "ncat -e", "/dev/tcp/", "socat ",
    )
    if any(t in x for t in high):
        return "high"
    if any(t in x for t in (
        "pip install", "pip3 install", "uv add", "npm install", "pnpm add",
        "yarn add", "cargo add", "git checkout", "git switch", "git stash",
        "chmod ", "mv ", "cp ", "mkdir ", "touch ", "remove-item",
    )):
        return "medium"
    if any(t in x for t in (
        "pytest", "git diff", "git status", "git log", "python -m py_compile",
        "python3 -m py_compile", "python -m compileall", "ruff check", "mypy",
        "npm test", "npm run test", "go test", "cargo test", "cargo check",
        "node --check", "mvn test", "gradle test", "get-childitem", "dir",
    )):
        return "low"
    return "unknown"


def _command_from_line(line: str, shell: str = "unknown", source: str = "heuristic") -> Optional[CommandArtifact]:
    x = line.strip()
    if not x or x.startswith(("#", "//", "/*", "*")):
        return None
    if x.startswith(("$ ", "> ")):
        x = x[2:].strip()
    return CommandArtifact(x, shell, _classify_command(x), source)


def _parse_json(text: str) -> Optional[dict]:
    candidates = [text.strip()]
    for m in FENCE_RE.finditer(text):
        if m.group("lang").strip().lower() in {"", "json", "jsonc"}:
            candidates.append(m.group("body").strip())
    for c in candidates:
        try:
            obj = json.loads(c)
        except Exception:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _manifest_from_obj(obj: dict, raw: str, kind: str) -> Optional[DetectedArtifact]:
    if not any(k in obj for k in ("files", "changes", "commands")):
        return None
    entries = obj.get("files", obj.get("changes", []))
    files: list[FileArtifact] = []
    warnings: list[str] = []
    if isinstance(entries, dict):
        entries = [{"path": k, "content": v} for k, v in entries.items()]
    if isinstance(entries, list):
        for item in entries:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            path = item["path"]
            clean = safe_relative_path(path)
            if not clean:
                if _unsafe_path_reason(path):
                    warnings.append(f"Rejected unsafe path: {path!r}")
                continue
            op = str(item.get("operation", item.get("op", "modify"))).lower()
            if op not in {"modify", "create", "delete"}:
                op = "modify"
            files.append(FileArtifact(clean, str(item.get("content", "")), op, kind))
    commands: list[CommandArtifact] = []
    raw_commands = obj.get("commands", [])
    if isinstance(raw_commands, str):
        raw_commands = [raw_commands]
    if isinstance(raw_commands, list):
        for item in raw_commands:
            command = item if isinstance(item, str) else item.get("command") if isinstance(item, dict) else None
            if command:
                commands.append(CommandArtifact(str(command), "declared", _classify_command(str(command)), kind))
    if not files and not commands and not warnings:
        return None
    return DetectedArtifact(kind, .99, files, commands, str(obj.get("summary", "")), raw, warnings)


def _parse_yaml_manifest(text: str) -> Optional[DetectedArtifact]:
    """Small dependency-free YAML subset for Astra's manifest shape.

    It intentionally supports only the predictable `files:`/`commands:` form;
    arbitrary YAML is not executed or evaluated.
    """
    if not re.search(r"^\s*(files|changes|commands)\s*:", text, re.M):
        return None
    files: list[FileArtifact] = []
    commands: list[CommandArtifact] = []
    warnings: list[str] = []
    current = None
    item = None
    content_lines: list[str] = []
    mode = None
    for line in text.splitlines():
        if re.match(r"^\s*(files|changes)\s*:\s*$", line):
            current, item, mode = "files", None, None; continue
        if re.match(r"^\s*commands\s*:\s*$", line):
            if item and current == "files":
                _finish_yaml_file(item, content_lines, files, warnings)
            current, item, mode = "commands", None, None; content_lines = []; continue
        if current == "files":
            m = re.match(r"^\s*-\s+path\s*:\s*[`\"]?(.+?)[`\"]?\s*$", line)
            if m:
                if item:
                    _finish_yaml_file(item, content_lines, files, warnings)
                item = {"path": m.group(1).strip(), "operation": "modify", "content": ""}
                content_lines = []; mode = None; continue
            if item:
                m = re.match(r"^\s+(operation|op)\s*:\s*(\S+)", line)
                if m: item["operation"] = m.group(2).strip(); continue
                if re.match(r"^\s+content\s*:\s*\|\s*$", line): mode = "content"; continue
                if mode == "content":
                    content_lines.append(re.sub(r"^\s{4}", "", line)); continue
        elif current == "commands":
            m = re.match(r"^\s*-\s+(.+)$", line)
            if m:
                c = m.group(1).strip().strip('"').strip("'")
                commands.append(CommandArtifact(c, "yaml", _classify_command(c), "yaml-manifest"))
    if item:
        _finish_yaml_file(item, content_lines, files, warnings)
    if not files and not commands and not warnings:
        return None
    return DetectedArtifact("yaml_manifest", .96, files, commands, "", text, warnings)


def _finish_yaml_file(item, content_lines, files, warnings):
    path = item.get("path", "")
    clean = safe_relative_path(path)
    if not clean:
        if _unsafe_path_reason(path): warnings.append(f"Rejected unsafe path: {path!r}")
        return
    content = item.get("content", "")
    if content_lines:
        content = "\n".join(content_lines) + "\n"
    op = item.get("operation", "modify")
    if op not in {"modify", "create", "delete"}: op = "modify"
    files.append(FileArtifact(clean, content, op, "yaml-manifest"))


def _extract_fenced_files(text: str) -> tuple[list[FileArtifact], list[str]]:
    files: list[FileArtifact] = []
    warnings: list[str] = []
    headers = list(FILE_HEADER_RE.finditer(text))
    for m in FENCE_RE.finditer(text):
        lang = m.group("lang").strip().lower()
        body = m.group("body")
        if lang in SHELL_LANGS:
            continue
        path = None
        fm = re.search(r"(?:filename|file|path)\s*[:=]\s*[`\"]?([^`\"\s]+)", lang, re.I)
        if fm: path = fm.group(1)
        if not path:
            prior = [h for h in headers if h.start() < m.start()]
            if prior: path = prior[-1].group(1)
        if not path:
            prior_headings = list(MARKDOWN_FILE_RE.finditer(text[:m.start()]))
            conventional = prior_headings[-1] if prior_headings else None
            # A malformed/unsafe path may not have a conventional extension
            # (e.g. `/etc/evil`). Consider unsafe-looking generic headings too,
            # and choose whichever applicable heading is closest to this block.
            generic_unsafe = None
            for h in reversed(list(GENERIC_HEADING_RE.finditer(text[:m.start()]))):
                candidate = h.group(1).strip()
                if _unsafe_path_reason(candidate):
                    generic_unsafe = h
                    break
            if generic_unsafe is not None and (conventional is None or generic_unsafe.start() > conventional.start()):
                path = generic_unsafe.group(1)
            elif conventional is not None:
                path = conventional.group(1)
        if not path:
            continue
        clean = safe_relative_path(path)
        if not clean:
            warnings.append(f"Rejected unsafe path: {path!r}")
            continue
        files.append(FileArtifact(clean, body, "modify", "fenced-code"))
    return files, warnings


def _shell_has_top_level_pipeline(text: str) -> bool:
    """Return True when `|` occurs outside quotes/substitutions."""
    quote = None
    escape = False
    depth = 0
    i = 0

    while i < len(text):
        ch = text[i]

        if escape:
            escape = False
            i += 1
            continue

        if ch == "\\" and quote != "'":
            escape = True
            i += 1
            continue

        if quote:
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue

        if text.startswith("$(", i):
            depth += 1
            i += 2
            continue

        if ch == ")" and depth:
            depth -= 1
            i += 1
            continue

        if ch == "|" and depth == 0:
            return True

        i += 1

    return False


def _shell_split_top_level(text: str) -> list[str]:
    """Split &&, || and ; at top level, preserving pipes as semantic units."""
    parts: list[str] = []
    buf: list[str] = []
    quote = None
    escape = False
    paren_depth = 0
    i = 0

    def flush() -> None:
        value = "".join(buf).strip()
        if value:
            parts.append(value)
        buf.clear()

    while i < len(text):
        ch = text[i]

        if escape:
            buf.append(ch)
            escape = False
            i += 1
            continue

        if ch == "\\" and quote != "'":
            buf.append(ch)
            escape = True
            i += 1
            continue

        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue

        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue

        if text.startswith("$(", i):
            buf.append("$(")
            paren_depth += 1
            i += 2
            continue

        if ch == ")" and paren_depth:
            buf.append(ch)
            paren_depth -= 1
            i += 1
            continue

        if paren_depth == 0:
            if text.startswith("&&", i) or text.startswith("||", i):
                flush()
                i += 2
                continue
            if ch == ";":
                flush()
                i += 1
                continue

        buf.append(ch)
        i += 1

    flush()
    return parts


def _shell_command_nodes(
    text: str, source: str, lang: str
) -> list[CommandArtifact]:
    """Extract semantic shell command units without executing anything."""
    body = text.strip().rstrip("\n")
    if not body:
        return []

    # A heredoc is one command whose following lines are data.
    # Classify the complete construct so the heredoc payload determines
    # risk instead of the '<' redirection syntax.
    heredoc_match = re.search(
        r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?",
        body,
    )
    if heredoc_match:
        delimiter = heredoc_match.group(1)
        lines = body.splitlines()

        end = None
        for idx in range(1, len(lines)):
            if lines[idx].strip() == delimiter:
                end = idx
                break

        if end is not None:
            heredoc_body = "\n".join(lines[:end + 1])
            remainder = "\n".join(lines[end + 1:]).strip()

            result = [
                CommandArtifact(
                    heredoc_body,
                    lang,
                    _classify_command(heredoc_body),
                    source,
                )
            ]

            if remainder:
                result.extend(
                    _shell_command_nodes(remainder, source, lang)
                )

            return result

        payload = "\n".join(lines[1:]).strip()
        risk = _classify_command(payload) if payload else "unknown"

        return [
            CommandArtifact(
                body,
                lang,
                risk,
                source,
            )
        ]

    # A pipeline is one semantic command. Do not split `curl | bash`
    # into unrelated commands.
    if _shell_has_top_level_pipeline(body):
        return [
            CommandArtifact(
                body,
                lang,
                _classify_command(body),
                source,
            )
        ]

    pieces = _shell_split_top_level(body)

    if len(pieces) > 1:
        result: list[CommandArtifact] = []
        for piece in pieces:
            result.extend(_shell_command_nodes(piece, source, lang))
        return result

    # Preserve shell wrappers intact. The policy layer can then reject
    # or classify the complete construct.
    if (
        (body.startswith("(") and body.endswith(")"))
        or "$(" in body
        or "`" in body
    ):
        return [
            CommandArtifact(
                body,
                lang,
                _classify_command(body),
                source,
            )
        ]

    return [
        CommandArtifact(
            body.lstrip("$ "),
            lang,
            _classify_command(body),
            source,
        )
    ]


def _is_shellish_line(line: str) -> bool:
    """Return True for command syntax that may not start with a known verb."""
    x = line.strip()
    if not x:
        return False
    low = x.lower()
    if low.startswith(('echo ', 'printf ', 'cat ', 'ls ', 'pwd ', 'cd ', 'find ', 'xargs ', 'bash ', 'sh ')):
        return True
    if any(op in x for op in ('&&', '||', ';', '|')):
        return True
    if x.startswith(('$(', '${', '`', '(')):
        return True
    if re.match(r'^(?:bash|sh|zsh|pwsh|powershell|cmd)(?:\s|$)', low):
        return True
    if re.search(r'\b(?:-c|-command)\s+', low):
        return True
    return False


def _extract_commands(text: str) -> tuple[list[CommandArtifact], list[str]]:
    commands: list[CommandArtifact] = []
    warnings: list[str] = []
    fenced_line_spans: list[tuple[int, int]] = []
    seen: set[tuple[str, str, str]] = set()

    def add_command(command: str, shell: str, source: str) -> None:
        # Analyze compound syntax into individual commands. If the whole line
        # is a wrapper (e.g. python -c), keep it intact so policy sees it.
        compound = any(op in command for op in ('&&', '||', ';', '|'))
        pieces = _shell_split_top_level(command) if compound else [command.strip()]
        if not pieces:
            pieces = [command.strip()]
        for piece in pieces:
            c = _command_from_line(piece, shell, source)
            if not c:
                continue
            # Preserve each component's own risk classification.
            # Compound syntax alone is not evidence that every component
            # is dangerous; dangerous components are classified individually.
            key = (c.command, c.shell, c.source)
            if key not in seen:
                commands.append(c); seen.add(key)

    for m in FENCE_RE.finditer(text):
        start_line = text.count("\n", 0, m.start())
        end_line = text.count("\n", 0, m.end())
        fenced_line_spans.append((start_line, end_line + 1))
        lang = m.group("lang").strip().lower()
        if lang in SHELL_LANGS:
            shell = 'powershell' if lang in {'powershell', 'pwsh', 'ps1'} else (
                'cmd' if lang in {'cmd', 'bat', 'batch'} else lang
            )
            for artifact in _shell_command_nodes(
                m.group("body"), "shell-fence", shell
            ):
                key = (artifact.command, artifact.shell, artifact.source)
                if key not in seen:
                    commands.append(artifact)
                    seen.add(key)

    shell_prefixes = (
        "pytest", "python ", "python3 ", "git ", "pip ", "pip3 ", "npm ",
        "pnpm ", "yarn ", "cargo ", "go ", "mvn ", "gradle ", "make ",
        "rm ", "cp ", "mv ", "mkdir ", "touch ", "chmod ", "curl ", "wget ",
        "sudo ", "powershell ", "pwsh ", "remove-item ", "get-childitem ",
        "echo ", "printf ", "cat ", "ls ", "pwd ", "cd ", "find ", "xargs ",
        "bash ", "sh ", "zsh ", "cmd ",
    )
    lines = text.splitlines()
    i = 0

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped or any(a <= i < b for a, b in fenced_line_spans):
            i += 1
            continue

        candidate = stripped.lstrip('$>').strip()
        low = candidate.lower()

        # Keep an unfenced heredoc together. The payload is data belonging
        # to the command that introduced the heredoc, not an independent
        # shell command.
        heredoc_match = re.search(
            r"""<<-?\s*['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?""",
            candidate,
        )
        if heredoc_match:
            delimiter = heredoc_match.group(1)
            heredoc_lines = [candidate]
            i += 1

            while i < len(lines):
                heredoc_lines.append(lines[i])
                if lines[i].strip() == delimiter:
                    i += 1
                    break
                i += 1

            body = "\n".join(heredoc_lines)
            shell = (
                'powershell'
                if low.startswith(("powershell", "pwsh", "remove-item", "get-childitem"))
                else ('cmd' if low.startswith('cmd ') else 'unknown')
            )

            # A heredoc is one command. Its << delimiter is shell syntax,
            # not itself a dangerous operation. Risk must come from the
            # command/payload rather than the '<' characters.
            terminated = (
                len(heredoc_lines) >= 2
                and heredoc_lines[-1].strip() == delimiter
            )
            payload = (
                "\n".join(heredoc_lines[1:-1]).strip()
                if terminated
                else "\n".join(heredoc_lines[1:]).strip()
            )
            risk = _classify_command(payload) if payload else "unknown"

            commands.append(
                CommandArtifact(body, shell, risk, "heuristic")
            )
            continue

        if low.startswith(shell_prefixes) or _is_shellish_line(candidate):
            shell = (
                'powershell'
                if low.startswith(("powershell", "pwsh", "remove-item", "get-childitem"))
                else ('cmd' if low.startswith('cmd ') else 'unknown')
            )
            add_command(candidate, shell, 'heuristic')

        i += 1

    return commands, warnings


def looks_like_diff(text: str) -> bool:
    return bool(re.search(r"^diff --git ", text, re.M) or re.search(r"^@@ .* @@", text, re.M))


def detect(text: str) -> DetectedArtifact:
    """Detect and normalize model output. Never executes or modifies anything."""
    raw = text or ""
    if not raw.strip():
        return DetectedArtifact("empty", 1.0, raw_text=raw)

    obj = _parse_json(raw)
    if obj:
        artifact = _manifest_from_obj(obj, raw, "json_manifest")
        if artifact: return artifact

    yaml_artifact = _parse_yaml_manifest(raw)
    if yaml_artifact: return yaml_artifact

    if looks_like_diff(raw):
        return DetectedArtifact("unified_diff", .99, raw_text=raw)

    files, file_warnings = _extract_fenced_files(raw)
    commands, command_warnings = _extract_commands(raw)
    warnings = list(dict.fromkeys(file_warnings + command_warnings))

    if files and commands:
        kind, confidence = "mixed", .92
    elif files:
        kind, confidence = "file_bundle", .90
    elif commands:
        kind, confidence = "commands", .82
    elif warnings:
        kind, confidence = "rejected", .80
    else:
        kind, confidence = "unknown", .30
    return DetectedArtifact(kind, confidence, files, commands, raw_text=raw, warnings=warnings)
