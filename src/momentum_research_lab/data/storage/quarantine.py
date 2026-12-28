"""Immutable persistence for quality-engine quarantine records."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, cast

from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class QuarantineStore:
    """Persist quarantine batches as content-addressed canonical JSON documents."""

    def __init__(self, layout: StorageLayout, *, writer: AtomicFileWriter | None = None) -> None:
        self.layout = layout
        self.writer = writer or AtomicFileWriter(layout)

    def put_batch(self, records: Sequence[Mapping[str, Any]], *, batch_id: str) -> tuple[str, str]:
        if not batch_id.strip():
            raise ValueError("quarantine batch_id must be nonempty")
        payload = canonical_json_bytes(
            {"schema_version": 1, "batch_id": batch_id, "records": list(records)}
        )
        digest = sha256_bytes(payload)
        path = f"quarantine/{batch_id}-{digest}.json"
        result = self.writer.write_bytes(path, payload)
        return result.relative_path, result.sha256

    def read_batch(self, relative_path: str, expected_sha256: str) -> dict[str, Any]:
        path = self.layout.resolve(relative_path)
        payload = path.read_bytes()
        if sha256_bytes(payload) != expected_sha256:
            raise ValueError("quarantine batch checksum mismatch")
        decoded = json.loads(payload)
        if not isinstance(decoded, dict):
            raise ValueError("quarantine batch must be a JSON object")
        data = cast(dict[str, Any], decoded)
        if data.get("schema_version") != 1:
            raise ValueError("unsupported quarantine batch schema version")
        return data
