"""Start the security layer + dashboard.

    python scripts/run_server.py            # http://127.0.0.1:8000/dashboard
    python scripts/run_server.py --port 9000
"""
from __future__ import annotations
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.config import get_settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    settings = get_settings()
    print(settings.banner())
    print(f"\n  dashboard : http://{args.host}:{args.port}/dashboard")
    print(f"  API docs  : http://{args.host}:{args.port}/docs")
    print("  start the agent in another terminal: python scripts/run_agent.py\n")

    import uvicorn
    from security.api import create_app

    uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
