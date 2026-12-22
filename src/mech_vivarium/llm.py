"""One structured question to Claude, through the Claude Code CLI in headless mode.

The CLI is used because it is already installed and signed in on the machine that
runs the worker; there is no API key to manage. Each call is a fresh session with no
tools, so the model can only answer in the given JSON schema.
"""

import json
import subprocess
import tempfile


def ask(system: str, prompt: str, schema: dict, model: str = "opus") -> tuple[dict, dict]:
    """Returns ``(answer, usage)``. ``answer`` conforms to ``schema``. Raises if the call fails."""
    with tempfile.TemporaryDirectory() as directory:  # an empty folder: no project instructions to pick up
        completed = subprocess.run(
            ["claude", "-p", "--output-format", "json", "--json-schema", json.dumps(schema), "--tools", "",
             "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands",
             "--system-prompt", system, "--model", model],
            input=prompt, capture_output=True, text=True, cwd=directory,
        )
    if not completed.stdout.strip():
        raise RuntimeError(f"claude returned nothing (exit {completed.returncode}): {completed.stderr.strip()[:500]}")
    result = json.loads(completed.stdout)
    if result.get("is_error"):
        raise RuntimeError(f"claude call failed: {result.get('result')}")
    answer = result.get("structured_output")
    if answer is None:
        answer = json.loads(result["result"])
    return answer, {"model": model, "cost_usd": result.get("total_cost_usd", 0.0)}
