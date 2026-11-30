"""A localhost OpenAI-compatible endpoint that answers with the Claude Code CLI (``claude -p``).

Use it to build a dataset with Claude instead of a slow local model, on your own Claude
subscription: ``pensieve-traces build convomem --base-url http://127.0.0.1:18765/v1 ...``. The
same endpoint can serve as convomem-arena's judge. It is an example, not part of the package.

Everything sent to it is forwarded to Claude: only use it with text you are fine sending there
(the worked example's synthetic chats, or redacted output). It listens on 127.0.0.1 only. Each
request runs ``claude -p --model <model> --tools ""`` (no tools, no saved session); the model name
in the request is ignored. Stdlib only.

    python examples/claude-ai-sanity/claude_cli_adapter.py [--port 18765] [--model sonnet] [--log calls.jsonl]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--model", default="sonnet", help="claude -p --model value")
    parser.add_argument("--log", help="append every prompt and reply to this JSONL file")
    parser.add_argument("--timeout", type=float, default=110.0, help="seconds per call")
    args = parser.parse_args()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = body.get("messages", [])
            system = "\n".join(m["content"] for m in messages if m["role"] == "system")
            user = "\n\n".join(m["content"] for m in messages if m["role"] != "system")
            cmd = ["claude", "-p", "--model", args.model, "--tools", "", "--no-session-persistence"]
            if system:
                cmd += ["--system-prompt", system]
            start = time.time()
            try:
                done = subprocess.run(
                    cmd,
                    check=False,
                    input=user,
                    capture_output=True,
                    text=True,
                    timeout=args.timeout,
                )
                ok, reply = done.returncode == 0, done.stdout.strip()
            except subprocess.TimeoutExpired:
                ok, reply = False, ""
            if args.log:
                with open(args.log, "a", encoding="utf-8") as fh:
                    record = {"secs": round(time.time() - start, 1), "ok": ok}
                    record |= {"system": system, "user": user, "reply": reply}
                    fh.write(json.dumps(record) + "\n")
            if not ok:
                self.send_response(502)
                self.end_headers()
                return
            out = json.dumps(
                {"choices": [{"message": {"role": "assistant", "content": reply}}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *_: object) -> None:
            pass

    print(f"claude -p adapter on http://127.0.0.1:{args.port}/v1 (Ctrl-C to stop)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
