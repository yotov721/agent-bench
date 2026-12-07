"""A small coding agent: a free LLM (via OpenRouter) + a tool-use loop over file and shell tools, traced with Langfuse."""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import openai
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")  # before tracing/client setup, which read env vars

import tracing  # noqa: E402
from tools import NEEDS_APPROVAL, ToolError, describe_call, execute, tool_definitions  # noqa: E402

DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning:free"  # free models come and go; check before relying on it
BASE_URL = os.environ.get("LLM_BASE_URL", "https://openrouter.ai/api/v1")
MAX_TOKENS = 8000
MAX_TURNS = 40  # safety cap on model calls per user message

# Retries of a single model call, so a rate limit costs a wait rather than the work done so far.
CALL_RETRIES = 5
RETRY_MAX_WAIT = 120  # seconds; if the server asks for longer, the error is raised instead of waiting
RATE_LIMIT_DEFAULT_WAIT = 10  # seconds, doubled each retry, when a rate-limit reply doesn't say how long to wait
DAILY_LIMIT_MARKER = "free-models-per-day"  # OpenRouter's daily free-request limit; waiting won't clear it
_sleep = time.sleep  # replaced in tests

# Loop guard (opt-in): limits that count as "not making progress".
REPEAT_LIMIT = 3  # the same tool call, with identical arguments, this many times in a row
REWRITE_LIMIT = 6  # writes or edits to the same file
NUDGE_REPEAT = (
    "You have made the same tool call with the same arguments {count} times in a row, and it is not making progress. "
    "Try something different, or stop and report what you found."
)
NUDGE_REWRITE = (
    "You have changed {path} {count} times. Check whether the task is already done before changing it again; "
    "if it is, stop and report."
)
NUDGE_EMPTY = "Your last reply had no text and no tool call. Continue with the task, or reply with a short summary if you are done."

SYSTEM_PROMPT = """You are a coding assistant working inside a project directory.
Use the tools to explore the code before changing it, make focused edits, and run commands (tests, linters) to check your work.
File paths are relative to the project root. Be concise when reporting what you did."""


def openai_tools(nav_tools: bool = False) -> list[dict]:
    """The tool definitions from tools.py, in the OpenAI function-calling format."""
    return [
        {
            "type": "function",
            "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]},
        }
        for t in tool_definitions(nav_tools)
    ]


OPENAI_TOOLS = openai_tools()  # the default set, sent with every request
NAV_OPENAI_TOOLS = openai_tools(nav_tools=True)  # with the opt-in paged read_file and search

# The SDK's own retries are off: call_model() retries instead, so every request is counted and waits are bounded.
client = openai.OpenAI(base_url=BASE_URL, api_key=os.environ.get("OPENROUTER_API_KEY", "missing"), max_retries=0)


def approve(name: str, args: dict, auto_approve: bool) -> bool:
    if name not in NEEDS_APPROVAL or auto_approve:
        return True
    answer = input(f"\n  Allow {describe_call(name, args)}? [y/N] ").strip().lower()
    return answer in ("y", "yes")


def run_tool(root: Path, call, auto_approve: bool, nav_tools: bool = False, shell=None) -> dict:
    """Execute one tool call and build the matching tool message."""
    name = call.function.name
    is_error = False
    try:
        args = json.loads(call.function.arguments or "{}")
    except json.JSONDecodeError:
        args, content, is_error = {}, "Error: tool arguments were not valid JSON.", True
    if not is_error and not isinstance(args, dict):
        args, content, is_error = {}, "Error: tool arguments must be a JSON object.", True

    with tracing.tool_span(name, args) as span:
        if not is_error:
            if not approve(name, args, auto_approve):
                content, is_error = "The user declined this action.", True
            else:
                print(f"  -> {describe_call(name, args)}")
                try:
                    content = execute(root, name, args, nav_tools=nav_tools, shell=shell)
                except (ToolError, OSError) as e:
                    content, is_error = f"Error: {e}", True
                except Exception as e:  # a bad call from the model must never crash the loop
                    content, is_error = f"Error: {e!r}", True
        span.update(output=content, is_error=is_error)
    return {"role": "tool", "tool_call_id": call.id, "content": content}


def _asked_wait(error: openai.APIError) -> float | None:
    """Seconds the server asked us to wait, from Retry-After(-Ms) or X-RateLimit-Reset; None if it didn't say."""
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    try:
        if headers.get("retry-after-ms"):
            return float(headers["retry-after-ms"]) / 1000
        if headers.get("retry-after"):
            value = headers["retry-after"]
            try:
                return float(value)
            except ValueError:  # an HTTP date
                return (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
        if headers.get("x-ratelimit-reset"):
            value = float(headers["x-ratelimit-reset"])
            if value > 1e12:  # epoch milliseconds (OpenRouter)
                value /= 1000
            return value - time.time() if value > 1e9 else value  # an epoch time, or seconds from now
    except (TypeError, ValueError):
        pass
    return None


def _retry_wait(error: openai.APIError, attempt: int) -> float | None:
    """How long to wait before retrying a failed call, or None if it should not be retried."""
    if isinstance(error, openai.RateLimitError):
        if DAILY_LIMIT_MARKER in str(error):
            return None
        asked = _asked_wait(error)
        wait = RATE_LIMIT_DEFAULT_WAIT * 2**attempt if asked is None else max(asked, 0.0)
        return None if wait > RETRY_MAX_WAIT else wait
    if isinstance(error, (openai.APIConnectionError, openai.InternalServerError)):  # transient: the SDK retried these too
        return min(2.0**attempt, RETRY_MAX_WAIT)
    return None


def call_model(model: str, messages: list, stats: dict, nav_tools: bool = False):
    """One model call, retried in place on rate limits and transient errors so the run keeps its progress.
    Counts every request in stats["requests"]; raises the last error once retrying is pointless or used up."""
    for attempt in range(CALL_RETRIES + 1):
        stats["requests"] += 1
        try:
            return client.chat.completions.create(
                model=model,
                max_tokens=MAX_TOKENS,
                tools=NAV_OPENAI_TOOLS if nav_tools else OPENAI_TOOLS,
                messages=[{"role": "system", "content": SYSTEM_PROMPT}, *messages],
            )
        except openai.APIError as e:
            wait = _retry_wait(e, attempt)
            if wait is None or attempt == CALL_RETRIES:
                raise
            print(f"\n[{type(e).__name__}; retrying in {wait:.0f}s ({attempt + 1}/{CALL_RETRIES})]", flush=True)
            _sleep(wait)


class LoopGuard:
    """Spots a run that is not making progress: the same tool call over and over, the same file rewritten again
    and again, or a reply with neither text nor a tool call. The first time, the model gets one corrective message;
    the next time, the run ends."""

    def __init__(self):
        self.last_call = None
        self.repeats = 0
        self.writes: dict[str, int] = {}
        self.nudged = False

    def after_tool_calls(self, calls) -> str | None:
        """Count this turn's tool calls; return the corrective message if a limit was reached."""
        for call in calls:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = call.function.arguments
            key = (call.function.name, json.dumps(args, sort_keys=True))
            self.repeats = self.repeats + 1 if key == self.last_call else 1
            self.last_call = key
            if call.function.name in ("write_file", "edit_file") and isinstance(args, dict):
                path = os.path.normpath(str(args.get("path", "")))
                self.writes[path] = self.writes.get(path, 0) + 1
        if self.repeats >= REPEAT_LIMIT:
            count, self.repeats = self.repeats, 0  # after a nudge the count starts again
            return NUDGE_REPEAT.format(count=count)
        for path, count in self.writes.items():
            if count >= REWRITE_LIMIT:
                self.writes[path] = 0
                return NUDGE_REWRITE.format(path=path, count=count)
        return None

    def nudge(self, messages: list, text: str, stats: dict) -> bool:
        """Send the corrective message once. Returns False when it was already sent, so the run should end."""
        if self.nudged:
            print("\n[No progress after a corrective message; stopping.]")
            stats["ended"] = "no_progress"
            return False
        self.nudged = True
        stats["nudges"] += 1
        print(f"\n[Loop guard: {text}]")
        messages.append({"role": "user", "content": text})
        return True


def respond(
    model: str,
    messages: list,
    root: Path,
    auto_approve: bool,
    nav_tools: bool = False,
    loop_guard: bool = False,
    stats: dict | None = None,
    shell=None,
) -> dict:
    """Run the agent loop for the latest user message, appending to `messages` in place.
    nav_tools (off by default) also offers the paged read_file and the search tool.

    Returns run stats: model calls, API requests (including retries), tool calls, token counts and why the loop
    ended ("done", "length", "max_turns", or "no_progress" when the loop guard stopped it).
    loop_guard (off by default) enables LoopGuard, and adds a "nudges" count to the stats.
    Pass a stats dict to have it filled in place, so the counts survive an API error that ends the run.
    shell is where run_shell commands run (tools.HostShell by default, or tools.DockerShell).
    """
    stats = {} if stats is None else stats
    stats.update(steps=0, requests=0, tool_calls=0, prompt_tokens=0, completion_tokens=0, ended="max_turns")
    guard = LoopGuard() if loop_guard else None
    if guard:
        stats["nudges"] = 0
    for _ in range(MAX_TURNS):
        with tracing.generation(model, messages) as gen:
            response = call_model(model, messages, stats, nav_tools)
            choice = response.choices[0]
            gen.update(output=choice.message.model_dump(exclude_none=True), usage=response.usage)

        stats["steps"] += 1
        if response.usage:
            stats["prompt_tokens"] += response.usage.prompt_tokens
            stats["completion_tokens"] += response.usage.completion_tokens

        msg = choice.message
        entry = {"role": "assistant", "content": msg.content or ""}
        # A reply cut off by the length limit is not acted on, so its tool calls are dropped:
        # history must never hold tool calls without matching tool results.
        if msg.tool_calls and choice.finish_reason != "length":
            entry["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
                for c in msg.tool_calls
            ]
        messages.append(entry)

        if msg.content and msg.content.strip():
            print(f"\n{msg.content}")

        if guard and not entry["content"].strip() and "tool_calls" not in entry:
            if not guard.nudge(messages, NUDGE_EMPTY, stats):
                return stats
            continue
        if choice.finish_reason == "length":
            print("\n[Response hit the token limit and was cut off.]")
            stats["ended"] = "length"
            return stats
        if not msg.tool_calls:
            stats["ended"] = "done"
            return stats

        for call in msg.tool_calls:
            stats["tool_calls"] += 1
            messages.append(run_tool(root, call, auto_approve, nav_tools=nav_tools, shell=shell))
        # Checked after every call has its result, so the history stays valid whether the run goes on or ends here.
        problem = guard.after_tool_calls(msg.tool_calls) if guard else None
        if problem and not guard.nudge(messages, problem, stats):
            return stats

    print(f"\n[Stopped after {MAX_TURNS} model calls.]")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Coding agent")
    parser.add_argument("--root", default=".", help="Project directory the agent works in (default: cwd)")
    parser.add_argument(
        "--model", default=os.environ.get("LLM_MODEL", DEFAULT_MODEL), help=f"Model id (default: {DEFAULT_MODEL})"
    )
    parser.add_argument("--yes", action="store_true", help="Run edits and shell commands without asking")
    parser.add_argument("--nav-tools", action="store_true", help="Also offer paged read_file and a search tool")
    args = parser.parse_args()

    if not os.environ.get("OPENROUTER_API_KEY"):
        sys.exit("Set OPENROUTER_API_KEY (free key at https://openrouter.ai/keys).")
    root = Path(args.root).resolve()
    if not root.is_dir():
        sys.exit(f"Not a directory: {root}")

    print(f"Coding agent in {root}  (model: {args.model}, tracing: {'on' if tracing.enabled() else 'off'})")
    print("Type a task, or 'exit' to quit.\n")

    messages: list = []
    with tracing.session(tags=[args.model], metadata={"model": args.model}):
        while True:
            try:
                user_input = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not user_input:
                continue
            if user_input in ("exit", "quit"):
                break
            turn_start = len(messages)
            messages.append({"role": "user", "content": user_input})
            try:
                respond(args.model, messages, root, args.yes, nav_tools=args.nav_tools)
            except openai.APIError as e:
                print(f"\n[API error: {e}]")
                del messages[turn_start:]  # drop the failed turn so history stays valid
    tracing.flush()


if __name__ == "__main__":
    main()
