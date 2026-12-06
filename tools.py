"""Tools the coding agent can call. All file paths are confined to the workspace root."""

import fnmatch
import os
import re
import signal
import subprocess
import tempfile
import uuid
from pathlib import Path

MAX_OUTPUT_CHARS = 20_000
SHELL_TIMEOUT = 120  # seconds
MAX_SEARCH_MATCHES = 200
MAX_SEARCH_LINE_CHARS = 300
MAX_SEARCH_FILE_BYTES = 1_000_000
# Tool, cache and environment folders that search skips; they are noise, not the project's code.
SEARCH_SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".ruff_cache",
                    ".mypy_cache", ".tox"}

# Credentials loaded from .env; kept out of run_shell so the model can't read (and send on) the keys.
SECRET_ENV_VARS = {"OPENROUTER_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"}

# The optional Docker sandbox for run_shell (see DockerShell). Build the image with: docker build -t <image> evals/sandbox
SANDBOX_IMAGE = "agent-bench-sandbox"
SANDBOX_CPUS = "2"
SANDBOX_MEMORY = "2g"
SANDBOX_PIDS = 256
# Where sandboxed work folders are made. The Docker daemon often runs in a VM that sees only part of this machine's
# disk: colima shares just the home folder, so a folder in the system temp dir (/var/folders on macOS) would be
# mounted as an empty directory. Every common setup (Docker Desktop, colima, native Linux) shares the home folder.
SANDBOX_WORK_DIR = Path.home() / ".cache" / "agent-bench" / "work"

TOOLS = [
    {
        "name": "list_dir",
        "description": "List files and directories at a path (relative to the workspace root).",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Directory path, '.' for the root."}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_file",
        "description": "Read a text file and return its contents.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "write_file",
        "description": "Create or overwrite a file with the given content. Creates parent directories.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "edit_file",
        "description": (
            "Replace one exact occurrence of old_string with new_string in a file. "
            "Fails if old_string is missing or appears more than once, so include enough context to be unique."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
            },
            "required": ["path", "old_string", "new_string"],
            "additionalProperties": False,
        },
    },
    {
        "name": "run_shell",
        "description": "Run a shell command in the workspace root and return exit code, stdout and stderr. The user must approve each command. "
                       "stdin is closed; background processes are stopped when the command returns.",
        "input_schema": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
            "additionalProperties": False,
        },
    },
]

# Opt-in navigation tools (--nav-tools): read_file that can page through a long file, and a search tool.
# They are off by default, so the default tool definitions, which every request carries, stay those of the
# published results.
PAGED_READ_FILE = {
    "name": "read_file",
    "description": (
        "Read a text file and return its contents. For a long file, pass offset and/or limit to read one page: "
        "the lines come back numbered, with the offset to continue from."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "offset": {"type": "integer", "description": "First line to read, counting from 1 (default 1)."},
            "limit": {"type": "integer", "description": "Maximum number of lines to read (default: to the end)."},
        },
        "required": ["path"],
        "additionalProperties": False,
    },
}
SEARCH_TOOL = {
    "name": "search",
    "description": (
        "Search file contents for a regular expression (Python syntax; start it with (?i) to ignore case). "
        "Returns matching lines as path:line: text. Read-only."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Regular expression to look for in each line."},
            "path": {"type": "string", "description": "File or directory to search (default '.', the root)."},
            "glob": {"type": "string", "description": "Only search files whose name matches, e.g. '*.py'."},
        },
        "required": ["pattern"],
        "additionalProperties": False,
    },
}


def tool_definitions(nav_tools: bool = False) -> list[dict]:
    """The tools offered to the model: TOOLS, or with nav_tools the paged read_file plus search."""
    if not nav_tools:
        return TOOLS
    tools = []
    for tool in TOOLS:
        tools += [PAGED_READ_FILE, SEARCH_TOOL] if tool["name"] == "read_file" else [tool]
    return tools


# Tools that change state and need user approval before running.
NEEDS_APPROVAL = {"write_file", "edit_file", "run_shell"}


class ToolError(Exception):
    """Raised for expected failures; the message is returned to the model as an error result."""


def _resolve(root: Path, path: str) -> Path:
    full = (root / path).resolve()
    if full != root and root not in full.parents:
        raise ToolError(f"Path '{path}' is outside the workspace.")
    return full


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [truncated {len(text) - MAX_OUTPUT_CHARS} chars]"


def _whole_number(args: dict, key: str) -> int | None:
    """An optional positive integer argument. Models sometimes send numbers as strings, so "10" is accepted too."""
    value = args.get(key)
    if value is None:
        return None
    number = None
    if not isinstance(value, bool):
        try:
            if float(value) == int(value):  # int() alone would turn 2.5 into 2
                number = int(value)
        except (TypeError, ValueError):
            pass
    if number is None or number < 1:
        raise ToolError(f"{key} must be a whole number of at least 1.")
    return number


def _page(text: str, path: str, offset: int | None, limit: int | None) -> str:
    """Lines offset..offset+limit-1 of text, numbered, cut at a line boundary to fit MAX_OUTPUT_CHARS."""
    lines = text.splitlines()
    first = offset or 1
    if first > max(len(lines), 1):
        raise ToolError(f"offset {first} is past the end of '{path}' ({len(lines)} lines).")
    wanted = lines[first - 1:] if limit is None else lines[first - 1:first - 1 + limit]
    out, size = [], 0
    for number, line in enumerate(wanted, start=first):
        numbered = f"{number:>6}\t{line}"
        if out and size + len(numbered) + 1 > MAX_OUTPUT_CHARS:
            break
        out.append(numbered[:MAX_OUTPUT_CHARS])  # a single line longer than the cap is cut
        size += len(numbered) + 1
    last = first + len(out) - 1
    if last < len(lines):
        out.append(f"... [lines {first}-{last} of {len(lines)}; continue with offset={last + 1}]")
    return "\n".join(out) if out else "(empty file)"


def _search(root: Path, args: dict) -> str:
    try:
        regex = re.compile(args["pattern"])
    except re.error as e:
        raise ToolError(f"Invalid regular expression: {e}.")
    path = args.get("path") or "."
    base = _resolve(root, path)
    if base.is_file():
        files = [base]
    elif base.is_dir():
        files = []
        for folder, dirs, names in os.walk(base):  # does not follow symlinked directories
            dirs[:] = sorted(d for d in dirs if d not in SEARCH_SKIP_DIRS)
            files += [Path(folder) / n for n in sorted(names)]
    else:
        raise ToolError(f"'{path}' does not exist.")

    glob = args.get("glob")
    matches = []
    for file in files:
        if glob and not fnmatch.fnmatch(file.name, glob):
            continue
        real = file.resolve()
        if real != root and root not in real.parents:
            continue  # a symlink to something outside the workspace
        try:
            if real.stat().st_size > MAX_SEARCH_FILE_BYTES:
                continue
            text = real.read_text()
        except (OSError, UnicodeDecodeError):
            continue  # unreadable or binary
        if "\x00" in text:
            continue
        rel = file.relative_to(root).as_posix()
        for number, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                matches.append(f"{rel}:{number}: {line[:MAX_SEARCH_LINE_CHARS]}")
    if not matches:
        return "No matches."
    shown = matches[:MAX_SEARCH_MATCHES]
    if len(matches) > len(shown):
        shown.append(f"... [{len(matches) - len(shown)} more matches; narrow the pattern, path or glob]")
    return _truncate("\n".join(shown))


def describe_call(name: str, args: dict) -> str:
    """Human-readable summary used for approval prompts and logs."""
    if name == "search":
        return f"search: {args.get('pattern', '')!r} in {args.get('path') or '.'}"
    if name == "run_shell":
        return f"run_shell: {args.get('command', '')}"
    if name == "write_file":
        return f"write_file: {args.get('path', '')} ({len(str(args.get('content', '')))} chars)"
    return f"{name}: {args.get('path', '')}"


def execute(
    root: Path, name: str, args: dict, nav_tools: bool = False, shell: "HostShell | DockerShell | None" = None
) -> str:
    """Run a tool and return its text result. Raises ToolError on expected failures.

    Without nav_tools, only TOOLS exist, and they behave as they always have: read_file ignores offset and limit.
    shell is where run_shell runs its command: HostShell (the default) or DockerShell.
    """
    if name == "list_dir":
        target = _resolve(root, args["path"])
        if not target.is_dir():
            raise ToolError(f"'{args['path']}' is not a directory.")
        entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name))
        return "\n".join(f"{p.name}/" if p.is_dir() else p.name for p in entries) or "(empty)"

    if name == "read_file":
        target = _resolve(root, args["path"])
        if not target.is_file():
            raise ToolError(f"'{args['path']}' is not a file.")
        try:
            text = target.read_text()
        except UnicodeDecodeError:
            raise ToolError(f"'{args['path']}' is not a text file.")
        if not nav_tools:
            return _truncate(text)
        offset, limit = _whole_number(args, "offset"), _whole_number(args, "limit")
        if offset is None and limit is None:
            if len(text) > MAX_OUTPUT_CHARS:
                hidden = len(text) - MAX_OUTPUT_CHARS
                return text[:MAX_OUTPUT_CHARS] + f"\n... [truncated {hidden} chars; read the rest with offset and limit]"
            return text
        return _page(text, args["path"], offset, limit)

    if name == "search" and nav_tools:
        return _search(root, args)

    if name == "write_file":
        target = _resolve(root, args["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(args["content"])
        return f"Wrote {len(args['content'])} chars to {args['path']}."

    if name == "edit_file":
        target = _resolve(root, args["path"])
        if not target.is_file():
            raise ToolError(f"'{args['path']}' is not a file.")
        try:
            text = target.read_text()
        except UnicodeDecodeError:
            raise ToolError(f"'{args['path']}' is not a text file.")
        count = text.count(args["old_string"])
        if count == 0:
            raise ToolError("old_string not found.")
        if count > 1:
            raise ToolError(f"old_string appears {count} times; add more context to make it unique.")
        target.write_text(text.replace(args["old_string"], args["new_string"], 1))
        return f"Edited {args['path']}."

    if name == "run_shell":
        return (shell or HostShell()).run(root, args["command"])

    raise ToolError(f"Unknown tool '{name}'.")


def _run_process(command: str | list[str], cwd: Path, on_timeout=None) -> str:
    """Run a command (a shell string, or an argv list) and report its exit code and output.

    stdin is closed so a prompting command can't read the user's terminal. Output goes to temporary files and only
    the started process is waited on, so a process it backgrounds can't hold the call open. It runs in its own
    process group, which is killed afterwards so nothing it started outlives it.
    """
    with tempfile.TemporaryFile("w+", errors="replace") as out, tempfile.TemporaryFile("w+", errors="replace") as err:
        proc = subprocess.Popen(
            command, shell=isinstance(command, str), cwd=cwd,
            stdin=subprocess.DEVNULL, stdout=out, stderr=err,
            env={k: v for k, v in os.environ.items() if k not in SECRET_ENV_VARS},
            start_new_session=True,
        )
        try:
            proc.wait(timeout=SHELL_TIMEOUT)
        except subprocess.TimeoutExpired:
            if on_timeout:
                on_timeout()
            raise ToolError(f"Command timed out after {SHELL_TIMEOUT}s.")
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass  # the group has already exited
            proc.wait()
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(), err.read()
    return _truncate(f"exit code: {proc.returncode}\nstdout:\n{stdout}\nstderr:\n{stderr}")


class HostShell:
    """Runs run_shell commands directly on this machine, in the workspace root. The default."""

    def run(self, root: Path, command: str) -> str:
        return _run_process(command, cwd=root)


class DockerShell:
    """Runs each run_shell command in a fresh, locked-down container (opt-in, for benchmark runs).

    The container sees only the workspace, mounted at /work: not the rest of the disk (so not the hidden graders),
    not the network, and not this machine's environment variables. CPU, memory and process count are capped. Each
    command gets a new container, so, as on the host, nothing it starts outlives it.
    """

    def __init__(self, image: str = SANDBOX_IMAGE, cpus: str = SANDBOX_CPUS, memory: str = SANDBOX_MEMORY,
                 pids: int = SANDBOX_PIDS):
        self.image, self.cpus, self.memory, self.pids = image, cpus, memory, pids

    def argv(self, root: Path, command: str, name: str) -> list[str]:
        argv = [
            "docker", "run", "--rm", "--name", name,
            "--network", "none",
            "--cpus", self.cpus, "--memory", self.memory, "--memory-swap", self.memory, "--pids-limit", str(self.pids),
            "--read-only", "--tmpfs", "/tmp",  # only the workspace and /tmp are writable
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--env", "HOME=/tmp",  # the only variable set from outside: the host environment never reaches it
            "--volume", f"{root}:/work", "--workdir", "/work",
        ]
        if hasattr(os, "getuid"):  # files the command writes stay owned by the user running the benchmark
            argv += ["--user", f"{os.getuid()}:{os.getgid()}"]
        return argv + [self.image, "sh", "-c", command]

    def run(self, root: Path, command: str) -> str:
        name = f"agent-bench-{uuid.uuid4().hex[:12]}"

        def kill() -> None:  # stopping the docker client alone would leave the container running
            try:
                subprocess.run(["docker", "kill", name], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                pass  # the timeout is still reported; --rm removes the container once it stops

        return _run_process(self.argv(root, command, name), cwd=root, on_timeout=kill)
