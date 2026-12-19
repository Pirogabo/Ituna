from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ituna.application.sync import (
    PlaylistSyncState,
    SyncOperation,
)


class SyncStateStoreError(Exception):
    pass


class SyncStateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load_associations(self) -> tuple[PlaylistSyncState, ...]:
        payload = self._load_payload()
        associations = payload.get("associations", ())
        if not isinstance(associations, list):
            return ()
        states: list[PlaylistSyncState] = []
        for item in associations:
            if not isinstance(item, dict):
                continue
            try:
                states.append(
                    PlaylistSyncState(
                        item["device_id"],
                        item["playlist_id"],
                        item.get("status", "selected"),
                    )
                )
            except (KeyError, TypeError):
                continue
        return tuple(states)

    def save_associations(self, states: tuple[PlaylistSyncState, ...]) -> None:
        payload = self._load_payload()
        payload["associations"] = [
            {
                "device_id": state.device_id,
                "playlist_id": state.playlist_id,
                "status": state.status,
            }
            for state in states
        ]
        self._save_payload(payload)

    def load_history(self) -> tuple[dict[str, object], ...]:
        payload = self._load_payload()
        history = payload.get("history", ())
        return tuple(history) if isinstance(history, list) else ()

    def record_operations(
        self,
        plan_id: str,
        target_id: str,
        operations: tuple[SyncOperation, ...],
    ) -> None:
        payload = self._load_payload()
        history = payload.get("history", ())
        if not isinstance(history, list):
            history = []
        history.append(
            {
                "plan_id": plan_id,
                "target_id": target_id,
                "operations": [
                    {
                        "id": operation.id,
                        "operation_type": operation.operation_type.value,
                        "playlist_id": operation.playlist_id,
                        "track_id": operation.track_id,
                        "status": operation.status.value,
                        "message": operation.message,
                    }
                    for operation in operations
                ],
            }
        )
        payload["history"] = history[-100:]
        self._save_payload(payload)

    def _load_payload(self) -> dict[str, object]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise SyncStateStoreError("No se pudo leer el estado de sincronización.") from error
        if not isinstance(payload, dict):
            raise SyncStateStoreError("El estado de sincronización tiene un formato inválido.")
        return payload

    def _save_payload(self, payload: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(payload, temporary, ensure_ascii=False, indent=2)
                temporary.write("\n")
            temporary_path.replace(self.path)
        except OSError as error:
            raise SyncStateStoreError("No se pudo guardar el estado de sincronización.") from error
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
