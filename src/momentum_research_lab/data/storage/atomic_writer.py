"""Atomic filesystem writes, immutable-object conflict detection and single-writer lock."""

from __future__ import annotations

import hashlib
import os
import tempfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.infrastructure.hashing import sha256_file


class AtomicWriteError(RuntimeError):
    """An atomic filesystem write or validation failed."""


class ImmutableWriteConflict(AtomicWriteError):
    """An immutable target already exists with different content."""


class ConcurrentWriterError(AtomicWriteError):
    """Another writer currently owns the storage catalog lock."""


@dataclass(frozen=True, slots=True)
class AtomicWriteResult:
    relative_path: str
    sha256: str
    byte_size: int
    created: bool


class AtomicFileWriter:
    """Write within one configured root and publish only fully written files."""

    def __init__(self, layout: StorageLayout) -> None:
        self.layout = layout

    def write_bytes(
        self,
        relative_path: str | Path,
        content: bytes,
        *,
        allow_replace: bool = False,
    ) -> AtomicWriteResult:
        if not isinstance(content, bytes):
            raise TypeError("content must be bytes")
        return self.write_stream(
            relative_path,
            (content,),
            allow_replace=allow_replace,
        )

    def write_stream(
        self,
        relative_path: str | Path,
        chunks: Iterable[bytes],
        *,
        allow_replace: bool = False,
        max_bytes: int | None = None,
    ) -> AtomicWriteResult:
        destination = self._destination(relative_path)
        if max_bytes is not None and max_bytes < 0:
            raise ValueError("max_bytes must be nonnegative")
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: str | None = None
        digest = hashlib.sha256()
        byte_size = 0
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=destination.parent,
                prefix=".mrl-write-",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary_path = stream.name
                for chunk in chunks:
                    if not isinstance(chunk, bytes):
                        raise TypeError("all stream chunks must be bytes")
                    byte_size += len(chunk)
                    if max_bytes is not None and byte_size > max_bytes:
                        raise AtomicWriteError("stream exceeded configured byte limit")
                    digest.update(chunk)
                    stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            return self._publish(
                destination,
                Path(temporary_path),
                digest.hexdigest(),
                byte_size,
                allow_replace=allow_replace,
                relative_path=relative_path,
            )
        except OSError as exc:
            raise AtomicWriteError(f"atomic write failed for {relative_path}") from exc
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)

    def write_generated(
        self,
        relative_path: str | Path,
        generator: Callable[[Path], None],
        *,
        validator: Callable[[Path], None],
        allow_replace: bool = False,
    ) -> AtomicWriteResult:
        destination = self._destination(relative_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: str | None = None
        try:
            descriptor, temporary_name = tempfile.mkstemp(
                dir=destination.parent,
                prefix=".mrl-generated-",
                suffix=destination.suffix or ".tmp",
            )
            os.close(descriptor)
            temporary_path = temporary_name
            temporary = Path(temporary_name)
            generator(temporary)
            validator(temporary)
            digest = sha256_file(temporary)
            byte_size = temporary.stat().st_size
            return self._publish(
                destination,
                temporary,
                digest,
                byte_size,
                allow_replace=allow_replace,
                relative_path=relative_path,
            )
        except AtomicWriteError:
            raise
        except Exception as exc:
            raise AtomicWriteError(f"generated write failed for {relative_path}") from exc
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)

    def _destination(self, relative_path: str | Path) -> Path:
        path = Path(relative_path)
        if path.is_absolute():
            raise AtomicWriteError("storage destinations must be relative to data_root")
        return self.layout.resolve(path)

    @staticmethod
    def _publish(
        destination: Path,
        temporary: Path,
        digest: str,
        byte_size: int,
        *,
        allow_replace: bool,
        relative_path: str | Path,
    ) -> AtomicWriteResult:
        if destination.is_symlink():
            raise AtomicWriteError("refusing to write through a destination symlink")
        if destination.exists():
            existing_digest = sha256_file(destination)
            if existing_digest == digest:
                return AtomicWriteResult(str(relative_path), digest, byte_size, False)
            if not allow_replace:
                raise ImmutableWriteConflict(
                    "immutable storage target already exists with different content: "
                    f"{relative_path}"
                )
        os.replace(temporary, destination)
        if os.name != "nt":
            descriptor = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        return AtomicWriteResult(str(relative_path), digest, byte_size, True)


class SingleWriterLock:
    """Portable exclusive-create lock; stale locks require explicit operator recovery."""

    def __init__(self, lock_path: str | Path) -> None:
        self.lock_path = Path(lock_path).resolve()
        self._owned = False

    def __enter__(self) -> SingleWriterLock:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(
                self.lock_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError as exc:
            raise ConcurrentWriterError(
                f"single-writer lock already exists: {self.lock_path}"
            ) from exc
        try:
            os.write(descriptor, f"pid={os.getpid()} acquired_ns={time.time_ns()}\n".encode())
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        self._owned = True
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if self._owned:
            self.lock_path.unlink(missing_ok=True)
            self._owned = False
