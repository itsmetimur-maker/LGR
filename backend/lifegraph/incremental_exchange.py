"""One serialized full exchange over the encrypted append-only sync file."""
from __future__ import annotations

import datetime as dt
import uuid
from pathlib import Path
from typing import Any

from . import incremental_engine as engine
from . import incremental_receiver as receiver
from .config import Config
from .incremental_lock import locked_sync


class ExchangeError(ValueError):
    """The full exchange stopped before all stages completed."""


@locked_sync
def exchange(
    cfg: Config,
    log_path: Path,
    password: str,
    *,
    staging_dir: Path | None = None,
) -> dict[str, Any]:
    """Publish local changes, receive remote changes, commit and acknowledge.

    The OS lock is held for the complete sequence. Individual stage functions
    are called through their undecorated implementations to avoid nested locks.
    """
    log_path = Path(log_path)
    if not log_path.is_file():
        raise ExchangeError(
            "Общий файл синхронизации не найден. Сначала создайте его на основном компьютере."
        )
    if staging_dir is None:
        staging_dir = cfg.data_dir / "sync-staging"
    staging_dir = Path(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    stage = staging_dir / ("receive-" + uuid.uuid4().hex + ".db")

    try:
        registration = receiver.register_device.__wrapped__(cfg, log_path, password)
        published = engine.publish_pending.__wrapped__(cfg, log_path, password)
        plan = receiver.prepare_receive.__wrapped__(cfg, log_path, password, stage)
        committed = receiver.commit_receive.__wrapped__(cfg, plan, log_path, password)
        acknowledged = receiver.acknowledge_receive.__wrapped__(cfg, log_path, password)
        return {
            "device_id": registration["device_id"],
            "registered_now": not registration.get("already_registered", False),
            "published_transactions": published["appended"],
            "recovered_published_transactions": published["recovered_existing"],
            "received_transactions": plan.applied_transactions,
            "committed": not committed.get("already_committed", False),
            "acknowledged": acknowledged["appended"],
            "vector": acknowledged["vector"],
            "file_hash": acknowledged["file_hash"],
            "file_size": log_path.stat().st_size,
            "completed_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
    except (engine.ExchangeError, receiver.ReceiveError) as exc:
        raise ExchangeError(str(exc)) from exc
    finally:
        stage.unlink(missing_ok=True)
