"""
embeddings.py
Step 2 of RAG: turn text into vectors (lists of 384 numbers).

WHAT IS AN EMBEDDING?
---------------------
A small AI model reads a text and answers with 384 numbers that describe its
MEANING. Texts with a similar meaning get similar numbers, even when they use
different words ("I forgot my password" / "I can't remember my login").

THE MODEL
---------
BAAI/bge-small-en-v1.5 (free, MIT licence, about 65 MB). It runs on the CPU of
this laptop with onnxruntime. No text is sent to the internet for this step.
The model is downloaded ONE time into backend/models/ and then works offline.

    python embeddings.py        downloads the model and shows a small example

DESIGN PATTERN: SINGLETON
The model is loaded once (get_embedder) and shared by every thread.
"""

import functools
import hashlib
import os
import tempfile
import threading
import urllib.request
from pathlib import Path

import config

MODEL_NAME = "bge-small-en-v1.5"
DIMENSIONS = 384
MAX_TOKENS = 512     # the model cannot read more than this in one text
BATCH_SIZE = 8       # texts processed together
CPU_THREADS = min(4, os.cpu_count() or 1)

MODEL_FOLDER = Path(__file__).resolve().parent / "models" / MODEL_NAME
if config.ON_VERCEL and not MODEL_FOLDER.is_dir() and not os.access(MODEL_FOLDER.parent.parent, os.W_OK):
    # The project folder is read-only online. The model is normally put there while
    # deploying (see pyproject.toml). If it is missing, use the temporary folder.
    MODEL_FOLDER = Path(tempfile.gettempdir()) / MODEL_NAME
# One exact version of the model, so the vectors never change by surprise
MODEL_URL = ("https://huggingface.co/Qdrant/bge-small-en-v1.5-onnx-Q/resolve/"
             "aa8f8b060edb00e03bfdd08813a2949946c8ba55/")
MODEL_FILES = {   # file name -> its SHA-256 fingerprint (detects a broken download)
    "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
}

_lock = threading.Lock()


def model_is_downloaded() -> bool:
    return all((MODEL_FOLDER / name).is_file() for name in MODEL_FILES)


def download_model():
    """Download the missing model files (only needed the first time)."""
    MODEL_FOLDER.mkdir(parents=True, exist_ok=True)
    for name, fingerprint in MODEL_FILES.items():
        target = MODEL_FOLDER / name
        if target.is_file():
            continue
        print(f"[embeddings] Downloading {name} (one time only, can take a few minutes)...")
        part = target.with_suffix(target.suffix + ".part")   # renamed only when it is complete
        digest = hashlib.sha256()
        with urllib.request.urlopen(MODEL_URL + name, timeout=60) as reply, open(part, "wb") as file:
            while block := reply.read(1 << 18):
                digest.update(block)
                file.write(block)
        if digest.hexdigest() != fingerprint:
            part.unlink()
            raise RuntimeError(f"The download of {name} was damaged. Please try again.")
        part.replace(target)
        print(f"[embeddings] Saved {name}.")


class Embedder:
    """Holds the loaded model. Safe to use from several threads."""

    def __init__(self):
        # Imported here so the website still starts if these packages are missing
        import numpy
        import onnxruntime
        from tokenizers import Tokenizer

        self.np = numpy
        self.tokenizer = Tokenizer.from_file(str(MODEL_FOLDER / "tokenizer.json"))
        self.tokenizer.enable_truncation(MAX_TOKENS)
        self.tokenizer.enable_padding()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = CPU_THREADS
        self.session = onnxruntime.InferenceSession(
            str(MODEL_FOLDER / "model_optimized.onnx"), options, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def embed(self, texts: list):
        """Return one row of 384 numbers per text. Every row has length 1, so
        the similarity of two texts is simply their dot product."""
        np = self.np
        vectors = np.zeros((len(texts), DIMENSIONS), dtype=np.float32)
        # Similar lengths together: less empty padding, so less work
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        for start in range(0, len(order), BATCH_SIZE):
            rows = order[start:start + BATCH_SIZE]
            encoded = self.tokenizer.encode_batch([texts[i] for i in rows])
            feed = {
                "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in encoded], dtype=np.int64),
            }
            output = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            first = output[:, 0]     # the first token holds the meaning of the whole text
            vectors[rows] = first / np.linalg.norm(first, axis=1, keepdims=True)
        return vectors


@functools.lru_cache(maxsize=1)
def _load() -> Embedder:
    return Embedder()


def get_embedder() -> Embedder:
    """The shared model. Raises an error if it is not downloaded or installed."""
    if not model_is_downloaded():
        raise RuntimeError("the embedding model is not downloaded yet")
    with _lock:      # two threads must not load it twice
        return _load()


@functools.lru_cache(maxsize=512)
def embed_query(text: str):
    """Vector of one short text. The last 512 are remembered (repeat = instant)."""
    vector = get_embedder().embed([text])[0]
    vector.setflags(write=False)     # shared between threads: read only
    return vector


if __name__ == "__main__":
    download_model()
    a, b, c = get_embedder().embed(["I forgot my password", "I can't remember my login", "Who won the match?"])
    print(f"similar meaning: {a @ b:.2f}    different meaning: {a @ c:.2f}")
