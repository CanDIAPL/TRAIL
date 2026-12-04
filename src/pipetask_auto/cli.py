"""CLI for offline deterministic compilation or serving the separate orchestrator."""

import argparse
import json
from pathlib import Path

from .compiler import compile_task
from .registry import catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    compiler = commands.add_parser("compile", help="Generate source without running it")
    compiler.add_argument("manifest", type=Path)
    compiler.add_argument("--output", type=Path)
    server = commands.add_parser("serve", help="Start the authenticated orchestration service")
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.command == "compile":
        result = compile_task(json.loads(args.manifest.read_text()), set(catalog()))
        if args.output:
            args.output.write_text(result["source"], encoding="utf-8")
        else:
            print(result["source"])
    else:
        import uvicorn
        uvicorn.run("pipetask_auto.service:create_app", factory=True, host=args.host, port=args.port, workers=1, proxy_headers=False)


if __name__ == "__main__":
    main()
