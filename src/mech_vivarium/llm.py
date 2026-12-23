"""One structured question to Claude, through the Claude Code CLI in headless mode.

The CLI is used because it is already installed and signed in on the machine that
runs the worker; there is no API key to manage. Each call is a fresh session with no
tools, so the model can only answer in the given JSON schema.
"""

import json
import os
import signal
import subprocess
import tempfile

TIMEOUT_SECONDS = 300


class Unanswered(RuntimeError):
    """The model did not answer in time. Nothing was decided, so the caller may ask again later."""


class Declined(RuntimeError):
    """The model's own safeguards declined the request. Not an error in the request's form, and
    not something to work around: the caller records it and moves on."""


def ask(system: str, prompt: str, schema: dict, model: str = "opus", effort: str = "medium") -> tuple[dict, dict]:
    """Returns ``(answer, usage)``. ``answer`` conforms to ``schema``. Raises if the call fails or times out."""
    command = ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(schema), "--tools", "",
               "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands",
               "--system-prompt", system, "--model", model, "--effort", effort]
    with tempfile.TemporaryDirectory() as directory:  # an empty folder: no project instructions to pick up
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, cwd=directory, start_new_session=True)
        try:
            stdout, stderr = process.communicate(prompt, timeout=TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)  # the CLI starts children; kill the whole group
            process.wait()
            raise Unanswered(f"claude did not answer within {TIMEOUT_SECONDS} s") from None
    if not stdout.strip():
        raise RuntimeError(f"claude returned nothing (exit {process.returncode}): {stderr.strip()[:500]}")
    result = json.loads(stdout)
    if result.get("is_error"):
        message = str(result.get("result"))
        if "safeguards flagged" in message:
            raise Declined(" ".join(message.split())[:300])
        raise RuntimeError(f"claude call failed: {message}")
    answer = result.get("structured_output")
    if answer is None:
        answer = json.loads(result["result"])
    return answer, {"model": model, "cost_usd": result.get("total_cost_usd", 0.0)}
