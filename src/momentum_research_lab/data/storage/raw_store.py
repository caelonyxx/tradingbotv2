"""Content-addressed immutable storage for exact source bytes."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter
from momentum_research_lab.data.storage.manifests import RawObjectReference
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.domain.identifiers import SourceId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.hashing import sha256_bytes, sha256_file


class RawStore:
    """Persist exact source bytes under a source-scoped content-addressed path."""

    def __init__(
        self,
        layout: StorageLayout,
        *,
        writer: AtomicFileWriter | None = None,
        chunk_size: int = 1024 * 1024,
    ) -> None:
        if chunk_size < 1:
            raise ValueError("chunk_size must be positive")
        self.layout = layout
        self.writer = writer or AtomicFileWriter(layout)
        self.chunk_size = chunk_size

    def put_bytes(
        self,
        content: bytes,
        *,
        source_id: SourceId,
        acquired_at_ns: TimestampNs,
        retrieval_method: str,
        checksum_status: str,
        source_url: str | None = None,
        metadata: tuple[tuple[str, str], ...] = (),
    ) -> RawObjectReference:
        digest = sha256_bytes(content)
        relative_path = self._object_path(source_id, digest)
        result = self.writer.write_bytes(relative_path, content)
        return RawObjectReference(
            source_id=source_id,
            content_sha256=digest,
            relative_path=result.relative_path,
            byte_size=result.byte_size,
            acquired_at_ns=acquired_at_ns,
            retrieval_method=retrieval_method,
            checksum_status=checksum_status,
            source_url=source_url,
            metadata=metadata,
        )

    def put_file(
        self,
        source_path: str | Path,
        *,
        source_id: SourceId,
        acquired_at_ns: TimestampNs,
        retrieval_method: str,
        checksum_status: str,
        source_url: str | None = None,
        metadata: tuple[tuple[str, str], ...] = (),
        max_bytes: int | None = None,
    ) -> RawObjectReference:
        path = Path(source_path)
        if path.is_symlink() or not path.is_file():
            raise ValueError("raw source must be a regular non-symlink file")
        byte_size = path.stat().st_size
        if max_bytes is not None and byte_size > max_bytes:
            raise ValueError("raw source file exceeds configured byte limit")
        expected_digest = sha256_file(path)
        relative_path = self._object_path(source_id, expected_digest)

        def chunks() -> Iterator[bytes]:
            with path.open("rb") as stream:
                while chunk := stream.read(self.chunk_size):
                    yield chunk

        result = self.writer.write_stream(
            relative_path,
            chunks(),
            max_bytes=max_bytes,
        )
        if result.sha256 != expected_digest or result.byte_size != byte_size:
            destination = self.layout.resolve(relative_path)
            destination.unlink(missing_ok=True)
            raise ValueError("raw source changed while it was being copied")
        return RawObjectReference(
            source_id=source_id,
            content_sha256=expected_digest,
            relative_path=result.relative_path,
            byte_size=byte_size,
            acquired_at_ns=acquired_at_ns,
            retrieval_method=retrieval_method,
            checksum_status=checksum_status,
            source_url=source_url,
            metadata=metadata,
        )

    def read_bytes(self, reference: RawObjectReference) -> bytes:
        path = self.layout.resolve(reference.relative_path)
        content = path.read_bytes()
        if len(content) != reference.byte_size:
            raise ValueError("raw object byte size does not match its manifest")
        if sha256_bytes(content) != reference.content_sha256:
            raise ValueError("raw object SHA-256 does not match its manifest")
        return content

    @staticmethod
    def _object_path(source_id: SourceId, digest: str) -> str:
        source_token = sha256_bytes(str(source_id).encode("utf-8"))[:16]
        return f"raw/source-{source_token}/{digest[:2]}/{digest}.bin"
