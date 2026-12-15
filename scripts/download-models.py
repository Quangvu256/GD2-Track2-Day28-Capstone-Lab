"""Download the 384-dim multilingual embedding model into ./models offline mount."""

from __future__ import annotations

import os
import sys
from pathlib import Path

MODEL_REPO = os.getenv(
    "EMBED_MODEL_REPO", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
)
TARGET_DIR = Path(__file__).resolve().parent.parent / "models" / "paraphrase-multilingual-MiniLM-L12-v2"


def main() -> int:
    config_file = TARGET_DIR / "config.json"
    if config_file.exists() and any(
        (TARGET_DIR / fname).exists() for fname in ("model.safetensors", "pytorch_model.bin")
    ):
        print(f"Model already present at {TARGET_DIR}; skipping download.")
        return 0

    TARGET_DIR.mkdir(parents=True, exist_ok=True)
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print(
            "huggingface_hub is required. Install with: pip install huggingface_hub",
            file=sys.stderr,
        )
        return 1

    print(f"Downloading {MODEL_REPO} -> {TARGET_DIR} ...")
    snapshot_download(
        repo_id=MODEL_REPO,
        local_dir=str(TARGET_DIR),
        local_dir_use_symlinks=False,
    )
    print(f"Downloaded successfully to {TARGET_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
