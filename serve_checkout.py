"""Serve the single-file MetaMask checkout page locally for demos."""

from __future__ import annotations

import functools
import http.server
import os
from pathlib import Path

CHECKOUT_DIR = Path(__file__).resolve().parent / "checkout"
PORT = int(os.getenv("CHECKOUT_PORT", "8765"))


def main() -> None:
    handler = functools.partial(
        http.server.SimpleHTTPRequestHandler,
        directory=str(CHECKOUT_DIR),
    )
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), handler)
    print(f"Serving PayFi Escrow checkout page at http://localhost:{PORT}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
