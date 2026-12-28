"""Atomic immutable checkpoint storage and validation."""

from __future__ import annotations

import hashlib
from pathlib import Path

from momentum_research_lab.data.storage.atomic_writer import AtomicFileWriter
from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.domain.identifiers import EventId, ExperimentId, RunId
from momentum_research_lab.engine.errors import CheckpointError
from momentum_research_lab.engine.events.registry import EventRegistry
from momentum_research_lab.engine.replay.checkpoint import CheckpointBundle, CheckpointManifest
from momentum_research_lab.engine.replay.integrity import sha256_bytes, verify_sha256
from momentum_research_lab.engine.replay.journal import EventJournal
from momentum_research_lab.engine.replay.journal_records import JournalStatus
from momentum_research_lab.engine.replay.state_snapshot import StateSnapshot
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class CheckpointStore:
    """Publish snapshot, manifest, then a commit marker; only marked bundles are valid."""

    def __init__(self, data_root: str | Path, registry: EventRegistry) -> None:
        self.layout = StorageLayout(Path(data_root))
        self.writer = AtomicFileWriter(self.layout)
        self.registry = registry
        self.root = self.layout.data_root / "checkpoints"

    def create(
        self,
        snapshot: StateSnapshot,
        *,
        run_id: RunId,
        experiment_id: ExperimentId | None,
        last_committed_journal_sequence: int,
        last_committed_event_id: EventId | None,
        config_sha256: str,
        dataset_revision_ids: tuple[str, ...],
        code_revision: str,
        component_schema_versions: tuple[tuple[str, int], ...],
        creation_metadata: tuple[tuple[str, str], ...] = (),
        journal: EventJournal | None = None,
    ) -> CheckpointBundle:
        if snapshot.scheduler.clock.last_event_id != last_committed_event_id:
            raise CheckpointError("checkpoint event identity does not match scheduler clock")
        current_time = snapshot.scheduler.clock.current_time_ns
        simulation_time = current_time
        if last_committed_journal_sequence == 0:
            if last_committed_event_id is not None:
                raise CheckpointError("initial checkpoint cannot have a committed event ID")
        elif journal is None:
            raise CheckpointError("a verified journal is required for non-initial checkpoints")
        if journal is not None:
            records = journal.read_records()
            if last_committed_journal_sequence > len(records):
                raise CheckpointError(
                    "checkpoint references a journal sequence that does not exist"
                )
            if last_committed_journal_sequence:
                record = records[last_committed_journal_sequence - 1]
                if (
                    record.status is not JournalStatus.COMMITTED
                    or record.event.event_id != last_committed_event_id
                ):
                    raise CheckpointError(
                        "checkpoint boundary must reference a committed journal record"
                    )
        snapshot_bytes = snapshot.to_bytes()
        try:
            round_trip = StateSnapshot.from_bytes(snapshot_bytes, self.registry)
        except Exception as exc:
            raise CheckpointError(
                "checkpoint state is not supported by the typed decoder"
            ) from exc
        if round_trip != snapshot:
            raise CheckpointError("checkpoint state changed during typed serialization")
        snapshot_hash = sha256_bytes(snapshot_bytes)
        identity_material = canonical_json_bytes(
            {
                "snapshot_sha256": snapshot_hash,
                "config_sha256": config_sha256,
                "dataset_revision_ids": dataset_revision_ids,
                "code_revision": code_revision,
                "run_id": str(run_id),
                "experiment_id": None if experiment_id is None else str(experiment_id),
                "component_schema_versions": component_schema_versions,
                "creation_metadata": creation_metadata,
            }
        )
        identity_hash = hashlib.sha256(identity_material).hexdigest()
        checkpoint_id = f"ckpt-{last_committed_journal_sequence:020d}-{identity_hash[:16]}"
        relative_snapshot = f"checkpoints/{checkpoint_id}/snapshot.json"
        manifest = CheckpointManifest(
            schema_version=1,
            checkpoint_id=checkpoint_id,
            run_id=run_id,
            experiment_id=experiment_id,
            simulation_time_ns=simulation_time,
            last_committed_journal_sequence=last_committed_journal_sequence,
            last_committed_event_id=last_committed_event_id,
            snapshot_path=relative_snapshot,
            snapshot_sha256=snapshot_hash,
            snapshot_byte_size=len(snapshot_bytes),
            config_sha256=config_sha256,
            dataset_revision_ids=dataset_revision_ids,
            code_revision=code_revision,
            component_schema_versions=component_schema_versions,
            creation_metadata=creation_metadata,
        )
        manifest_bytes = manifest.to_bytes()
        manifest_hash = sha256_bytes(manifest_bytes)
        try:
            self.writer.write_bytes(relative_snapshot, snapshot_bytes)
            self.writer.write_bytes(
                f"checkpoints/{checkpoint_id}/manifest.json", manifest_bytes
            )
            self.writer.write_bytes(
                f"checkpoints/{checkpoint_id}/COMMITTED", (manifest_hash + "\n").encode("ascii")
            )
        except Exception as exc:
            raise CheckpointError("atomic checkpoint publication failed") from exc
        return CheckpointBundle(manifest, snapshot, manifest_hash)

    def checkpoint_ids(self) -> tuple[str, ...]:
        if not self.root.exists():
            return ()
        return tuple(
            sorted(
                path.parent.name
                for path in self.root.glob("*/COMMITTED")
                if path.is_file()
            )
        )

    def load(self, checkpoint_id: str) -> CheckpointBundle:
        if (
            not checkpoint_id
            or "/" in checkpoint_id
            or "\\" in checkpoint_id
            or ".." in checkpoint_id
        ):
            raise CheckpointError("invalid checkpoint ID")
        directory = self.root / checkpoint_id
        try:
            marker = (directory / "COMMITTED").read_text(encoding="ascii").strip()
            manifest_bytes = (directory / "manifest.json").read_bytes()
            manifest_hash = sha256_bytes(manifest_bytes)
            if not verify_sha256(manifest_bytes, marker) or marker != manifest_hash:
                raise CheckpointError("checkpoint commit marker does not match manifest checksum")
            manifest = CheckpointManifest.from_bytes(manifest_bytes)
            if manifest.snapshot_path != f"checkpoints/{checkpoint_id}/snapshot.json":
                raise CheckpointError("checkpoint manifest points outside its immutable bundle")
            if manifest.checkpoint_id != checkpoint_id:
                raise CheckpointError("checkpoint directory and manifest IDs do not match")
            snapshot_path = self.layout.resolve(manifest.snapshot_path)
            snapshot_bytes = snapshot_path.read_bytes()
            if len(snapshot_bytes) != manifest.snapshot_byte_size:
                raise CheckpointError("checkpoint snapshot byte size mismatch")
            if not verify_sha256(snapshot_bytes, manifest.snapshot_sha256):
                raise CheckpointError("checkpoint snapshot checksum mismatch")
            snapshot = StateSnapshot.from_bytes(snapshot_bytes, self.registry)
            if snapshot.scheduler.clock.current_time_ns != manifest.simulation_time_ns:
                raise CheckpointError("checkpoint simulation time does not match snapshot")
            if snapshot.scheduler.clock.last_event_id != manifest.last_committed_event_id:
                raise CheckpointError("checkpoint last event does not match snapshot")
            return CheckpointBundle(manifest, snapshot, manifest_hash)
        except CheckpointError:
            raise
        except Exception as exc:
            raise CheckpointError(
                "checkpoint bundle is missing, corrupt, or unsupported",
                context={"checkpoint_id": checkpoint_id, "error": str(exc)},
            ) from exc
