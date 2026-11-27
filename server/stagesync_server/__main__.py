"""CLI entry point for the standalone MIT-licensed StageSync room server."""

from __future__ import annotations

import argparse
import asyncio
import logging

from .server import StageSyncServer


def main() -> int:
    parser = argparse.ArgumentParser(description="StageSync standalone real-time collaboration server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="TCP port (default: 8765)")
    parser.add_argument(
        "--keep-empty-rooms",
        action="store_true",
        help="Keep room snapshots in memory even after all artists disconnect",
    )
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    server = StageSyncServer(
        host=args.host,
        port=args.port,
        keep_empty_rooms=args.keep_empty_rooms,
    )
    try:
        asyncio.run(server.serve_forever())
    except KeyboardInterrupt:
        print("\nStageSync server stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
