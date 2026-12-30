"""Allow ``python -m nova.acp`` as an ACP Agent command."""

from __future__ import annotations

import argparse
import asyncio

from nova.acp.runtime import run_acp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Nova as an ACP Agent")
    parser.add_argument("--agent", default="main", help="Nova agent key")
    parser.add_argument("--provider", default=None, help="Provider override")
    parser.add_argument("--model", default=None, help="Model override")
    parser.add_argument("--effort", default=None, help="Reasoning effort override")
    args = parser.parse_args()
    asyncio.run(
        run_acp(
            agent_key=args.agent,
            provider=args.provider,
            model=args.model,
            reasoning_effort=args.effort,
        )
    )


if __name__ == "__main__":
    main()
