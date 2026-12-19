from __future__ import annotations

import json
import tempfile
from pathlib import Path


class DownloadsStoreError(Exception):
    pass


class DownloadsStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, Path]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise DownloadsStoreError("No se pudieron leer las descargas.") from error
        if not isinstance(payload, dict) or any(
            not isinstance(track_id, str)
            or not track_id
            or not isinstance(path, str)
            or not path
            for track_id, path in payload.items()
        ):
            raise DownloadsStoreError(
                "El archivo de descargas tiene un formato inválido."
            )
        return {track_id: Path(path) for track_id, path in payload.items()}

    def save(self, downloads: dict[str, Path]) -> None:
        temporary_path: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                json.dump(
                    {
                        track_id: str(path)
                        for track_id, path in sorted(downloads.items())
                    },
                    temporary,
                    ensure_ascii=False,
                    indent=2,
                )
                temporary.write("\n")
            temporary_path.replace(self.path)
        except OSError as error:
            raise DownloadsStoreError("No se pudieron guardar las descargas.") from error
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
