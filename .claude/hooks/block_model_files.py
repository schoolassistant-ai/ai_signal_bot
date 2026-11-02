"""PreToolUse hook (Edit|Write): model files are produced only by train.py, never hand-edited."""
import json
import sys


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0

    file_path = (data.get("tool_input") or {}).get("file_path") or ""
    if not file_path:
        return 0

    parts = file_path.replace(chr(92), "/").split("/")
    if any(p.lower() == "models" for p in parts[:-1]):
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "model files are produced only by train.py",
            }
        }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
