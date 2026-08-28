"""Run the treasury agent against a running security layer.

    python scripts/run_agent.py                 # loop forever
    python scripts/run_agent.py --cycles 3      # a few cycles then stop

Requires `python scripts/run_server.py` in another terminal. If the security
layer is unreachable the agent proposes nothing and executes nothing -- that is
the fail-safe working, not a bug.
"""
from __future__ import annotations
import argparse, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.feed import FeedLoader            # noqa: E402
from agent.llm.factory import build_llm_provider  # noqa: E402
from agent.loop import TreasuryAgent         # noqa: E402
from agent.security_client import HttpSecurityClient  # noqa: E402
from agent.wallet.factory import build_wallet  # noqa: E402
from shared.config import get_settings       # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cycles", type=int, default=0, help="0 = run forever")
    parser.add_argument("--interval", type=float, default=None)
    args = parser.parse_args()

    settings = get_settings()
    interval = args.interval if args.interval is not None else settings.agent_cycle_seconds
    print(settings.banner())
    print(f"\n  security layer : {settings.security_layer_url}")
    print(f"  cycle interval : {interval}s")
    print("  the agent can PROPOSE. Only the security layer can APPROVE.\n")

    agent = TreasuryAgent(
        llm=build_llm_provider(settings),
        wallet=build_wallet(settings),
        security=HttpSecurityClient(settings.security_layer_url, settings.evaluate_timeout_seconds),
        feed_loader=FeedLoader(settings.market_feed_path),
        agent_id=settings.agent_id,
    )

    i = 0
    try:
        while args.cycles == 0 or i < args.cycles:
            i += 1
            state = agent.run_cycle(i)
            s = state.summary()
            if s["stopped_reason"]:
                print(f"[cycle {i}] NO ACTION -- {s['stopped_reason']}")
            else:
                print(f"[cycle {i}] {s['action']} -> {str(s['verdict']).upper()} "
                      f"(risk {s['risk_score']:.3f}) executed={s['executed']}"
                      + (f" complaint={s['complaint_ref']}" if s["complaint_ref"] else ""))
            if args.cycles == 0 or i < args.cycles:
                time.sleep(interval)
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
