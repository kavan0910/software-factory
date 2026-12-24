"""Reading and writing records. A record is one JSON (or YAML) document; the same rules apply whoever wrote it."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from .models import KINDS, Record

MAX_BYTES = 2_000_000
_SCHEMA = re.compile(r"factory\.([a-z]+)/(\d{1,4})")


class RecordError(ValueError):
    """Not a record this version can read; the message says why, for the person who wrote it."""


def load(doc: Any, kind: str | None = None) -> Record:
    """The record in `doc`. `kind` says which one is expected; anything else is refused."""
    if not isinstance(doc, dict):
        raise RecordError("a record is a mapping of names to values")
    said = doc.get("schema")
    m = _SCHEMA.fullmatch(said) if isinstance(said, str) else None
    if not m:
        raise RecordError('a record says its format, such as `"schema": "factory.change/1"`')
    name, version = m[1], int(m[2])
    if name not in KINDS:
        raise RecordError(f"there is no record called {name!r}; there are: {', '.join(KINDS)}")
    if kind and name != kind:
        raise RecordError(f"expected a {kind} record, and this is a {name} record")
    model = KINDS[name]
    if version != model.version_:
        raise RecordError(f"this reads version {model.version_} of the {name} record, not version {version}")
    try:
        return model.model_validate(doc)
    except ValidationError as e:
        why = "; ".join(f"{'.'.join(map(str, p['loc'])) or 'record'}: {p['msg']}" for p in e.errors()[:5])
        raise RecordError(f"not a valid {name} record: {why}") from None


def dump(record: Record) -> dict:
    """The record as plain values, ready for JSON. It is checked again, so a field set later can't break the format."""
    out = record.model_dump(mode="json", by_alias=True)
    load(out, record.kind_)
    return out


def read(path: str | Path, kind: str | None = None) -> Record:
    path = Path(path)
    if path.stat().st_size > MAX_BYTES:
        raise RecordError(f"{path.name} is too large to be a record")
    try:
        text = path.read_text(encoding="utf-8")
        doc = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (ValueError, RecursionError, yaml.YAMLError) as e:
        raise RecordError(f"{path.name} can't be read: {type(e).__name__}") from None
    return load(doc, kind)


def write(path: str | Path, record: Record) -> Path:
    """All or nothing: a reader never sees half a record."""
    path = Path(path)
    text = json.dumps(dump(record), indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path
