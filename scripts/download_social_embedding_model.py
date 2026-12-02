from __future__ import annotations

import argparse
from pathlib import Path

from huggingface_hub import snapshot_download


MODEL_ID = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MODEL_REVISION = "e8f8c211226b894fcb81acc59f3b34ba3efd5f42"
DEFAULT_PATH = Path("/var/cache/tejrun-embeddings/model")
MODEL_FILES = [
    "config.json",
    "config_sentence_transformers.json",
    "sentence_bert_config.json",
    "modules.json",
    "1_Pooling/config.json",
    "sentencepiece.bpe.model",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "onnx/model_quint8_avx2.onnx",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Download the pinned local RAG embedding model")
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()
    args.path.mkdir(parents=True, exist_ok=True)
    downloaded = snapshot_download(
        repo_id=MODEL_ID,
        revision=MODEL_REVISION,
        local_dir=str(args.path),
        allow_patterns=MODEL_FILES,
    )
    marker = args.path / ".model_revision"
    marker.write_text(MODEL_REVISION + "\n")
    print(f"Downloaded {MODEL_ID}@{MODEL_REVISION} to {downloaded}")


if __name__ == "__main__":
    main()
