"""Small loopback-only Sentence Transformers service for social-chatbot RAG."""

from __future__ import annotations

import json
import logging
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


logger = logging.getLogger("local_embedding_service")
MODEL_ID = os.environ.get(
    "SOCIAL_MEDIA_CHATBOT_EMBEDDING_MODEL",
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
)
MODEL_REVISION = os.environ.get(
    "SOCIAL_MEDIA_CHATBOT_EMBEDDING_MODEL_REVISION",
    "e8f8c211226b894fcb81acc59f3b34ba3efd5f42",
)
MODEL_PATH = Path(
    os.environ.get(
        "SOCIAL_MEDIA_CHATBOT_LOCAL_EMBEDDING_MODEL_PATH",
        "/var/cache/tejrun-embeddings/model",
    )
)
EMBEDDING_DIMENSIONS = 384
MAX_SEQUENCE_LENGTH = 128
CHUNK_TOKENS = 110
CHUNK_OVERLAP_TOKENS = 18
ENCODE_BATCH_SIZE = 4
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_EMBEDDING_INPUTS = 16

_session = None
_tokenizer = None
_pad_token_id = 1


def _load_model():
    global _session, _tokenizer, _pad_token_id
    if _session is not None:
        return _session, _tokenizer
    if not MODEL_PATH.is_dir():
        raise RuntimeError(f"Local embedding model directory is missing: {MODEL_PATH}")
    revision_marker = MODEL_PATH / ".model_revision"
    if not revision_marker.is_file() or revision_marker.read_text().strip() != MODEL_REVISION:
        raise RuntimeError("Local embedding model snapshot revision does not match configuration")
    graph_path = MODEL_PATH / "onnx/model_quint8_avx2.onnx"
    if not graph_path.is_file():
        raise RuntimeError(f"Quantized ONNX graph is missing: {graph_path}")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    _session = ort.InferenceSession(
        str(graph_path),
        sess_options=options,
        providers=["CPUExecutionProvider"],
    )
    _tokenizer = Tokenizer.from_file(str(MODEL_PATH / "tokenizer.json"))
    # This model snapshot enables a 128-token tokenizer truncation rule. Keep
    # that model limit for each embedding, but disable it while splitting whole
    # pages so text after the first 128 tokens is not silently discarded.
    _tokenizer.no_truncation()
    config = json.loads((MODEL_PATH / "config.json").read_text())
    _pad_token_id = int(config.get("pad_token_id", 1))
    output = next(
        (item for item in _session.get_outputs() if item.name == "last_hidden_state"),
        None,
    )
    if output is None or output.shape[-1] != EMBEDDING_DIMENSIONS:
        raise RuntimeError("Loaded ONNX graph returned an unexpected dimension")
    logger.info(
        "Loaded local embedding model id=%s dimensions=%s backend=onnx-int8 threads=1",
        MODEL_ID,
        EMBEDDING_DIMENSIONS,
    )
    return _session, _tokenizer


def _token_chunks(text: str) -> list[str]:
    normalized = "\n".join(line.rstrip() for line in str(text).splitlines()).strip()
    if not normalized:
        return []
    _, tokenizer = _load_model()
    token_ids = tokenizer.encode(normalized, add_special_tokens=False).ids
    if not token_ids:
        return []
    chunks = []
    start = 0
    while start < len(token_ids):
        end = min(start + CHUNK_TOKENS, len(token_ids))
        chunk = tokenizer.decode(
            token_ids[start:end],
            skip_special_tokens=True,
        ).strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(token_ids):
            break
        start = max(start + 1, end - CHUNK_OVERLAP_TOKENS)
    return chunks


def _encode(texts: list[str]) -> np.ndarray:
    if len(texts) > ENCODE_BATCH_SIZE:
        return np.concatenate(
            [
                _encode(texts[offset : offset + ENCODE_BATCH_SIZE])
                for offset in range(0, len(texts), ENCODE_BATCH_SIZE)
            ],
            axis=0,
        )
    session, tokenizer = _load_model()
    encodings = [tokenizer.encode(text) for text in texts]
    max_length = min(MAX_SEQUENCE_LENGTH, max(len(item.ids) for item in encodings))
    input_ids = np.full((len(texts), max_length), _pad_token_id, dtype=np.int64)
    attention_mask = np.zeros((len(texts), max_length), dtype=np.int64)
    token_type_ids = np.zeros((len(texts), max_length), dtype=np.int64)
    for row, encoding in enumerate(encodings):
        length = min(len(encoding.ids), max_length)
        input_ids[row, :length] = encoding.ids[:length]
        attention_mask[row, :length] = encoding.attention_mask[:length]
        token_type_ids[row, :length] = encoding.type_ids[:length]

    available_inputs = {item.name for item in session.get_inputs()}
    feeds = {
        "input_ids": input_ids,
        "attention_mask": attention_mask,
        "token_type_ids": token_type_ids,
    }
    hidden = session.run(
        ["last_hidden_state"],
        {name: feeds[name] for name in available_inputs},
    )[0]
    mask = attention_mask.astype(np.float32)[..., None]
    vectors = (hidden * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1e-9, None)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return (vectors / np.clip(norms, 1e-12, None)).astype(np.float32)


class EmbeddingHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        logger.info("%s - %s", self.client_address[0], fmt % args)

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path != "/health":
            self._send_json(404, {"error": "not_found"})
            return
        try:
            _load_model()
            self._send_json(200, {
                "status": "ok",
                "model": MODEL_ID,
                "revision": MODEL_REVISION,
                "dimensions": EMBEDDING_DIMENSIONS,
                "max_sequence_length": MAX_SEQUENCE_LENGTH,
            })
        except Exception as exc:
            logger.exception("Local embedding health check failed (%s)", type(exc).__name__)
            self._send_json(503, {"error": "model_unavailable"})

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "invalid_content_length"})
            return
        if length <= 0 or length > MAX_REQUEST_BYTES:
            self._send_json(413, {"error": "request_size_limit"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._send_json(400, {"error": "invalid_json"})
            return

        if self.path == "/chunks":
            text = payload.get("text") if isinstance(payload, dict) else None
            if not isinstance(text, str):
                self._send_json(400, {"error": "text_required"})
                return
            try:
                self._send_json(200, {"chunks": _token_chunks(text)})
            except Exception as exc:
                logger.exception("Local chunking failed (%s)", type(exc).__name__)
                self._send_json(503, {"error": "chunking_failed"})
            return

        if self.path == "/embeddings":
            texts = payload.get("input") if isinstance(payload, dict) else None
            if (
                not isinstance(texts, list)
                or not texts
                or len(texts) > MAX_EMBEDDING_INPUTS
                or any(not isinstance(text, str) or len(text) > 8000 for text in texts)
            ):
                self._send_json(400, {"error": "invalid_embedding_input"})
                return
            try:
                vectors = _encode(texts)
                self._send_json(200, {
                    "object": "list",
                    "model": MODEL_ID,
                    "data": [
                        {
                            "object": "embedding",
                            "index": index,
                            "embedding": vector.astype("float32").tolist(),
                        }
                        for index, vector in enumerate(vectors)
                    ],
                })
            except Exception as exc:
                logger.exception("Local embedding failed (%s)", type(exc).__name__)
                self._send_json(503, {"error": "embedding_failed"})
            return

        self._send_json(404, {"error": "not_found"})


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    host = os.environ.get("SOCIAL_MEDIA_CHATBOT_EMBEDDING_HOST", "127.0.0.1")
    port = int(os.environ.get("SOCIAL_MEDIA_CHATBOT_EMBEDDING_PORT", "8092"))
    _load_model()
    server = HTTPServer((host, port), EmbeddingHandler)
    logger.info("Local embedding service listening on %s:%s", host, port)
    server.serve_forever(poll_interval=0.5)


if __name__ == "__main__":
    main()
