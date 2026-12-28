"""Optional Antigravity PreToolUse hook blocking accidental edits/staging of secret files.

Enable in `.agents/hooks.json` by setting `"enabled": true`.
Follows the Antigravity camelCase JSON stdin/stdout hook contract.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SENSITIVE_BASENAMES = {
    ".env",
    ".env.prod",
    ".env.local",
    "secrets.enc",
    ".vault.key",
}

SENSITIVE_CMD_RE = re.compile(
    r"git\s+add\b.*(?:^|[\s/\\'\"]+)(\.env(?:\.prod|\.local)?|secrets\.enc|\.vault\.key)(?:$|[\s'\"])",
    re.IGNORECASE,
)


def main() -> int:
    try:
        raw = sys.stdin.read().lstrip("\ufeff")
        payload = json.loads(raw)
    except Exception:
        print(json.dumps({"decision": "allow"}))
        return 0

    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    args = tool_call.get("args") or {}

    if tool_name in {"write_file", "edit_file"}:
        target = str(args.get("Path") or "")
        basename = Path(target.replace("\\", "/")).name.lower() if target else ""
        if basename in SENSITIVE_BASENAMES:
            print(
                json.dumps(
                    {
                        "decision": "ask",
                        "reason": (
                            f"WinQuant secret guard: modifying sensitive file '{basename}' "
                            "requires explicit user confirmation."
                        ),
                    }
                )
            )
            return 0

    if tool_name == "run_command":
        cmd = str(args.get("CommandLine") or "")
        if SENSITIVE_CMD_RE.search(cmd):
            print(
                json.dumps(
                    {
                        "decision": "deny",
                        "reason": (
                            "WinQuant secret guard: refusing to stage sensitive "
                            "secret/env files in Git."
                        ),
                    }
                )
            )
            return 0

    print(json.dumps({"decision": "allow"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
