from __future__ import annotations

import json
import tempfile
from pathlib import Path


class FavoritesStoreError(Exception):
    pass


class FavoritesStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> frozenset[str]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return frozenset()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise FavoritesStoreError("No se pudieron leer los favoritos.") from error
        if not isinstance(payload, list) or any(
            not isinstance(track_id, str) or not track_id for track_id in payload
        ):
            raise FavoritesStoreError("El archivo de favoritos tiene un formato inválido.")
        return frozenset(payload)

    def save(self, track_ids: frozenset[str]) -> None:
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
                json.dump(sorted(track_ids), temporary, ensure_ascii=False, indent=2)
                temporary.write("\n")
            temporary_path.replace(self.path)
        except OSError as error:
            raise FavoritesStoreError("No se pudieron guardar los favoritos.") from error
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
