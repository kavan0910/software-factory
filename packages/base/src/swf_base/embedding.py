"""The optional local model behind "search by meaning", shared by the knowledge base (rag.py) and the lessons
(lessons.py): BAAI/bge-small-en-v1.5 run by fastembed on this computer's processor. No account, no spend.

* Installed with `uv sync --extra semantic`. Without it, everything still works on the hash embedders, and asking for
  this one says what to install.
* The model (about 70 MB) is downloaded once: when something is first indexed, or when a factory whose lessons use it
  starts. A question never goes to the network: `download=False` only reads the files already here.
* One copy per process, loaded when first used: a ticket makes several agent calls, and loading takes about a second.
* The files are kept in ~/.cache/fastembed (or FASTEMBED_CACHE_PATH). fastembed's own default is the system's
  temporary folder, which a restart empties.
* Always on the processor: a graphics backend gives slightly different numbers for the same text, and stored vectors
  are compared with new ones for months.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

MODEL = "BAAI/bge-small-en-v1.5"
DIM = 384
BATCH = 32  # passages at a time: the default of 256 takes several GB of memory

_lock = threading.Lock()
_model = None


class EmbedderUnavailable(ValueError):
    """The model can't be used here; the message says what to do about it."""


def load(download: bool = True):
    """The model, ready to use, or EmbedderUnavailable with what to do about it."""
    global _model
    with _lock:
        if _model is not None:
            return _model
        try:
            from fastembed import TextEmbedding
        except ImportError as e:
            raise EmbedderUnavailable(
                "search by meaning needs the fastembed package: run `uv sync --extra semantic`, or set the embedder"
                " back to `hash` in factory.yaml"
            ) from e
        cache = os.environ.get("FASTEMBED_CACHE_PATH") or str(Path.home() / ".cache" / "fastembed")
        for local in (True, False) if download else (True,):
            try:
                _model = TextEmbedding(
                    MODEL, cache_dir=cache, providers=["CPUExecutionProvider"], local_files_only=local
                )
                return _model
            except Exception as e:  # noqa: BLE001 - fastembed raises many types when a file is missing
                why = type(e).__name__
        raise EmbedderUnavailable(
            f"the model {MODEL} could not be loaded ({why}). "
            + (
                "It is downloaded once, from Hugging Face: check this computer's connection"
                if download
                else "It is not on this computer yet: run `factory kb reindex` once, which downloads it"
            )
        )


def embed(texts: list[str], *, download: bool = True) -> list[list[float]]:
    """One unit-length vector per text."""
    if not texts:
        return []
    return [v.tolist() for v in load(download).embed(texts, batch_size=BATCH)]
