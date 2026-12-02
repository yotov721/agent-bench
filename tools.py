"""Tools the coding agent can call. All file paths are confined to the workspace root."""

import os
import signal
import subprocess
import tempfile
from pathlib import Path

MAX_OUTPUT_CHARS = 20_000
SHELL_TIMEOUT = 120  # seconds

# Credentials loaded from .env; kept out of run_shell so the model can't read (and send on) the keys.
SECRET_ENV_VARS = {"OPENROUTER_API_KEY", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"}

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


def describe_call(name: str, args: dict) -> str:
    """Human-readable summary used for approval prompts and logs."""
    if name == "run_shell":
        return f"run_shell: {args.get('command', '')}"
    if name == "write_file":
        return f"write_file: {args.get('path', '')} ({len(str(args.get('content', '')))} chars)"
    return f"{name}: {args.get('path', '')}"


def execute(root: Path, name: str, args: dict) -> str:
    """Run a tool and return its text result. Raises ToolError on expected failures."""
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
            return _truncate(target.read_text())
        except UnicodeDecodeError:
            raise ToolError(f"'{args['path']}' is not a text file.")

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
        # stdin is closed so a prompting command can't read the user's terminal. Output goes to temporary files
        # and only the shell is waited on, so a process it backgrounds can't hold the call open. The command runs
        # in its own process group, which is killed afterwards so nothing it started outlives it.
        with tempfile.TemporaryFile("w+", errors="replace") as out, \
                tempfile.TemporaryFile("w+", errors="replace") as err:
            proc = subprocess.Popen(
                args["command"], shell=True, cwd=root,
                stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                env={k: v for k, v in os.environ.items() if k not in SECRET_ENV_VARS},
                start_new_session=True,
            )
            try:
                proc.wait(timeout=SHELL_TIMEOUT)
            except subprocess.TimeoutExpired:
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

    raise ToolError(f"Unknown tool '{name}'.")
