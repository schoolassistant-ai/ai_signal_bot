"""PreToolUse hook (Bash): block force-pushes, pushes to master/main, Railway production
writes, and printing of .env / KEY-SECRET-TOKEN-named env vars. The user pushes to master
and manages Railway production themselves - Claude Code must never do either."""
import json
import re
import shlex
import subprocess
import sys


def deny(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }))


def current_branch() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        return out.stdout.strip()
    except Exception:
        return ""


def tokens(command: str):
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return command.split()


def check_force_push(command: str, toks) -> str:
    if not re.search(r"\bgit\b.*\bpush\b", command):
        return ""
    force_flags = {"--force", "-f", "--force-with-lease"}
    if any(t in force_flags or t.startswith("--force-with-lease=") for t in toks):
        return ("force-push (--force/-f/--force-with-lease) is disabled - the user pushes "
                "themselves, Claude Code must never force-push")
    return ""


def check_push_to_master(command: str, toks) -> str:
    if not re.search(r"\bgit\b.*\bpush\b", command):
        return ""
    try:
        push_idx = toks.index("push")
    except ValueError:
        return ""
    targets = toks[push_idx + 1:]
    for t in targets:
        if t.startswith("-"):
            continue
        base = t.split(":")[-1].split("/")[-1]
        if base in ("master", "main"):
            return "this command pushes directly to master/main - the user pushes to master themselves"
        if base == "HEAD":
            branch = current_branch()
            if branch in ("master", "main"):
                return (f"this command pushes HEAD (currently '{branch}') directly to master/main - "
                        "the user pushes to master themselves")
    if not any(not t.startswith("-") for t in targets):
        branch = current_branch()
        if branch in ("master", "main"):
            return (f"bare 'git push' on branch '{branch}' would push directly to master/main - "
                    "the user pushes to master themselves")
    return ""


def check_railway(lower_cmd: str) -> str:
    if not re.search(r"\brailway\b", lower_cmd):
        return ""
    if re.search(r"\brailway\s+variables?\s+set\b", lower_cmd):
        return "'railway variables set' changes production environment variables - not allowed from Claude Code"
    if re.search(r"\brailway\s+up\b", lower_cmd):
        return "'railway up' deploys to production - not allowed from Claude Code"
    if re.search(r"\brailway\s+redeploy\b", lower_cmd):
        return "'railway redeploy' redeploys production - not allowed from Claude Code"
    return ""


def check_secrets(command: str, lower_cmd: str, toks) -> str:
    print_cmds = {"cat", "type", "more", "less", "head", "tail", "bat"}
    for t in toks:
        name = t.split("/")[-1].split(chr(92))[-1]
        if name == ".env" and any(c in print_cmds for c in toks):
            return "printing .env would expose secrets - not allowed from Claude Code"

    if _looks_like_secret_var(command):
        print_markers = ("echo", "printf", "printenv", "print(", "write-output", "get-content", "env")
        if any(m in lower_cmd for m in print_markers) or re.search(r"\$\{?[A-Za-z_]", command):
            return ("command appears to print an environment variable whose name contains "
                    "KEY, SECRET or TOKEN - not allowed from Claude Code")
    return ""


def _looks_like_secret_var(command: str) -> bool:
    """True iff `command` contains an UPPER_SNAKE_CASE identifier (the real env-var naming
    convention) with KEY/SECRET/TOKEN as one of its underscore-delimited segments. A substring
    match alone is unsafe: it would false-positive on everyday words like "monkeypatch" (contains
    "key"), "secretary" or "tokenize"."""
    for word in re.findall(r"\b[A-Za-z][A-Za-z0-9_]*\b", command):
        if not word.isupper():
            continue
        if any(seg in ("KEY", "SECRET", "TOKEN") for seg in word.split("_")):
            return True
    return False


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0

    command = (data.get("tool_input") or {}).get("command") or ""
    if not command:
        return 0

    toks = tokens(command)
    lower_cmd = command.lower()

    for check in (check_force_push, check_push_to_master):
        reason = check(command, toks)
        if reason:
            deny(reason)
            return 0

    reason = check_railway(lower_cmd)
    if reason:
        deny(reason)
        return 0

    reason = check_secrets(command, lower_cmd, toks)
    if reason:
        deny(reason)
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
