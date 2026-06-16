from __future__ import annotations

import argparse

import uvicorn

from .server import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="AcadFlip content generation service")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--checkpoint-root", default=".acadflip_checkpoints")
    parser.add_argument("--output-root", default="output")
    args = parser.parse_args()

    app = create_app(checkpoint_root=args.checkpoint_root, output_root=args.output_root)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
