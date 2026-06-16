from __future__ import annotations

import os

from acadflip_content_api.server import create_app


def _checkpoint_root() -> str:
    return os.getenv("ACADFLIP_CHECKPOINT_ROOT", ".acadflip_checkpoints")


def _output_root() -> str:
    return os.getenv("ACADFLIP_OUTPUT_ROOT", "output")


app = create_app(checkpoint_root=_checkpoint_root(), output_root=_output_root())

