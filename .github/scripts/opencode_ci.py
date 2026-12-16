"""Run the pinned inference CLI and verify the model before accepting edits."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


MANIFEST = Path(__file__).resolve().parents[2] / "tools/opencode/package.json"
MODEL = json.loads(MANIFEST.read_text(encoding="utf-8"))["config"]["model"]


def configuration(editable, model=MODEL):
    def rule(action, resource, effect):
        return {"action": action, "resource": resource, "effect": effect}

    return {
        "$schema": "https://opencode.ai/config.json",
        "model": model,
        "agents": {"title": {"model": model}, "summary": {"model": model},
                   "compaction": {"model": model}},
        "update": "disable",
        "share": "disabled",
        "permissions": [
            rule("*", "*", "deny"),
            *(rule(action, "*", "allow") for action in ("read", "glob", "grep")),
            rule("read", ".git*", "deny"),
            rule("read", "*.env", "deny"),
            rule("read", "*.env.*", "deny"),
            *(rule("edit", path, "allow") for path in editable),
        ],
        "policies": [
            rule("provider.use", "*", "deny"),
            rule("provider.use", "opencode", "allow"),
            *(rule(f"{name}.use", "*", "deny") for name in ("plugin", "mcp", "skill", "websearch")),
            *(rule("tool.use", f"{action}:*", "deny")
              for action in ("shell", "subagent", "external_directory", "webfetch", "execute")),
        ],
    }


def completed_session(output):
    events = [json.loads(line) for line in output.splitlines() if line.strip()]
    for event in events:
        if event["type"] == "error":
            category = event.get("error", {}).get("type", "")
            if category not in {"provider.no-route", "provider.rate-limit", "provider.authentication",
                                "provider.error", "session.permission", "unknown"}:
                category = "unclassified"
            raise ValueError(f"OpenCode inference error category: {category}")
    sessions = {event["sessionID"] for event in events if event["type"] == "step_finish"}
    if len(sessions) != 1 or not next(iter(sessions)):
        raise ValueError("OpenCode did not finish an identifiable session")
    return sessions.pop()


def session_counts(messages):
    """Only numeric counters from the sanitized export, not a billing ledger."""
    totals = dict(turns=0, compactions=0, tools=0, missing_usage=0,
                  input=0, output=0, reasoning=0, cache_read=0, cache_write=0)
    for message in messages:
        if message["type"] not in ("assistant", "compaction"):
            continue
        totals["turns" if message["type"] == "assistant" else "compactions"] += 1
        totals["tools"] += sum(part.get("type") == "tool" for part in message.get("content", []))
        tokens = message.get("tokens") or {}
        cache = tokens.get("cache") or {}
        counts = {key: tokens.get(key) for key in ("input", "output", "reasoning")}
        counts.update(cache_read=cache.get("read"), cache_write=cache.get("write"))
        if any(type(n) is not int or n < 0 for n in counts.values()):
            totals["missing_usage"] += 1
            continue
        for key, value in counts.items():
            totals[key] += value
    return totals


def verify_models(output, session, selected=MODEL):
    exported = json.loads(output)
    provider, model = selected.split("/")
    if exported["info"]["id"] != session:
        raise ValueError("Unexpected OpenCode session export")
    assistants = [message for message in exported["messages"] if message["type"] == "assistant"]
    if not assistants:
        raise ValueError("OpenCode session contained no completed assistant turns")
    for message in assistants:
        actual = message.get("model", {})
        if actual.get("providerID") != provider or actual.get("id") != model:
            raise ValueError("OpenCode assistant turn used a different provider or model")
        if message.get("error"):
            raise ValueError("OpenCode session contained an unsuccessful assistant turn")
    print("Session counters", json.dumps(session_counts(exported["messages"])), flush=True)


def run(key, prompt, work, editable, model=MODEL):
    config_path = work / "opencode.json"
    if (work / "opencode.jsonc").exists():
        raise ValueError("Unexpected project OpenCode configuration")
    executable = os.environ.get("OPENCODE_CLI", "opencode")
    with TemporaryDirectory(prefix="opencode-ci-") as folder, config_path.open("x", encoding="utf-8") as config:
        try:
            json.dump(configuration(editable, model), config)
            config.close()
            child = {name: os.environ[name] for name in
                     ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "CI", "LANG")
                     if name in os.environ}
            child.update({f"XDG_{name}_HOME": str(Path(folder) / name.lower())
                          for name in ("CONFIG", "DATA", "CACHE", "STATE")})
            child["OPENCODE_DISABLE_CLAUDE_CODE"] = "true"
            child["OPENCODE_DISABLE_FREE_MODELS"] = "true"
            invocation = {"cwd": work, "stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL,
                          "encoding": "utf-8", "check": False}
            execution = subprocess.run(
                [executable, "run", "--standalone", "--title", "Repository checks",
                 "--format", "json", "--agent", "build",
                 "--model", model, "--", prompt],
                timeout=1800, env={**child, "OPENCODE_API_KEY": key}, stdin=subprocess.DEVNULL, **invocation)
            session = completed_session(execution.stdout)
            if execution.returncode:
                raise ValueError("OpenCode inference exited unsuccessfully")
            print("OpenCode inference completed; verifying the session export.", flush=True)
            exported = subprocess.run(
                [executable, "session", "export", "--standalone", "--sanitize", session],
                timeout=120, env=child, stdin=subprocess.DEVNULL, **invocation)
            if exported.returncode:
                raise ValueError("OpenCode could not export the private session")
            verify_models(exported.stdout, session, model)
            print(f"Verified {model} session.", flush=True)
        finally:
            config_path.unlink()
