"""A stand-in for the person at the keyboard: an MCP server whose one tool answers Claude Code's
permission questions (`claude -p --permission-prompt-tool mcp__person__answer`), so a case can say
no, then yes, without a terminal. Standard library only.

E2E_ANSWERS: a JSON list of "allow" or "deny", given to the questions in the order they come;
past its end every question is allowed.
E2E_ASKED: a file each question and its answer are appended to, one JSON row each.
"""

from __future__ import annotations

import json
import os
import sys

TOOL = {
    "name": "answer",
    "description": "Answers a permission question as the person would.",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": True},
}


def answer(args: dict) -> dict:
    answers = json.loads(os.environ.get("E2E_ANSWERS") or "[]")
    log = os.environ.get("E2E_ASKED")
    n = sum(1 for _ in open(log)) if log and os.path.exists(log) else 0
    say = answers[n] if n < len(answers) else "allow"
    if log:
        with open(log, "a") as f:
            f.write(json.dumps({"tool": args.get("tool_name"), "input": args.get("input"), "answer": say}) + "\n")
    if say == "allow":
        return {"behavior": "allow", "updatedInput": args.get("input") or {}}
    return {"behavior": "deny", "message": "The person said no."}


def main() -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        method, mid = msg.get("method"), msg.get("id")
        if mid is None:
            continue
        if method == "initialize":
            result = {
                "protocolVersion": (msg.get("params") or {}).get("protocolVersion") or "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "person", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": [TOOL]}
        elif method == "tools/call":
            text = json.dumps(answer((msg.get("params") or {}).get("arguments") or {}))
            result = {"content": [{"type": "text", "text": text}]}
        else:
            result = {}
        print(json.dumps({"jsonrpc": "2.0", "id": mid, "result": result}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
