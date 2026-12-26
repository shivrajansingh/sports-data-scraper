"""Small, dependency-free JSONL document store with upsert semantics.

Each collection is stored as one JSON object per line in `<root>/<collection>.jsonl`,
keyed by the document's `id` (or `event_id` + `kind` when no `id` is present).
Writes go to a temporary file in the same directory and are moved into place atomically.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from pathlib import Path

from .errors import ScraperError

COLLECTION_NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
DEFAULT_KEY_FIELDS = ("id", "event_id")


def _document_key(collection: str, doc: dict) -> str:
    for field in DEFAULT_KEY_FIELDS:
        value = doc.get(field)
        if value is not None and str(value).strip():
            if collection == "event_details" and field == "event_id":
                return f"{value}::{doc.get('kind', '')}"
            return str(value)
    raise ScraperError(f"document in '{collection}' has no usable key field")


class JsonlStore:
    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = Path(root)
        self._collections: dict[str, dict[str, dict]] = {}
        self._dirty: set[str] = set()

    def _path(self, collection: str) -> Path:
        if not COLLECTION_NAME.match(collection):
            raise ScraperError(f"invalid collection name: {collection!r}")
        return self.root / f"{collection}.jsonl"

    def load(self, collection: str) -> dict[str, dict]:
        if collection in self._collections:
            return self._collections[collection]
        docs: dict[str, dict] = {}
        path = self._path(collection)
        if path.exists():
            with path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        doc = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(doc, dict):
                        try:
                            docs[_document_key(collection, doc)] = doc
                        except ScraperError:
                            continue
        self._collections[collection] = docs
        return docs

    def upsert(self, collection: str, document: dict) -> bool:
        """Insert or replace a document. Returns True when the collection changed."""
        key = _document_key(collection, document)
        docs = self.load(collection)
        if docs.get(key) == document:
            return False
        docs[key] = document
        self._dirty.add(collection)
        return True

    def documents(self, collection: str) -> list[dict]:
        return list(self.load(collection).values())

    def count(self, collection: str) -> int:
        return len(self.load(collection))

    def flush(self) -> list[Path]:
        written: list[Path] = []
        for collection in sorted(self._dirty):
            docs = self._collections[collection]
            path = self._path(collection)
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=f".{collection}.", suffix=".tmp", dir=str(path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    for key in sorted(docs):
                        handle.write(json.dumps(docs[key], ensure_ascii=False, sort_keys=True))
                        handle.write("\n")
                os.replace(tmp_name, path)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)
                raise
            written.append(path)
        self._dirty.clear()
        return written
