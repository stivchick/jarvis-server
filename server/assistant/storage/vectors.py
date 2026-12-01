"""Индекс поиска по смыслу. Текста файлов здесь нет: только место отрывка в файле и его вектор."""

from array import array
from collections.abc import Iterator
from dataclasses import dataclass

from assistant.storage.db import Database

NOTHING = -1  # номер строки файла, в котором искать нечего: второй раз он не читается


@dataclass(frozen=True)
class Chunk:
    path: str
    mtime: float
    start: int
    stop: int
    vector: array


class VectorStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def known(self, model: str) -> dict[str, float]:
        """Проиндексированные файлы и время их изменения."""
        with self._db.connect() as db:
            rows = db.execute("SELECT DISTINCT path, mtime FROM file_chunks WHERE model = ?", (model,)).fetchall()
        return {row["path"]: row["mtime"] for row in rows}

    def replace(self, path: str, mtime: float, model: str, chunks: list[tuple[int, int, list[float]]]) -> None:
        rows = [(path, mtime, model, n, start, stop, array("f", vector).tobytes())
                for n, (start, stop, vector) in enumerate(chunks)] or [(path, mtime, model, NOTHING, 0, 0, b"")]
        with self._db.connect() as db:
            db.execute("DELETE FROM file_chunks WHERE path = ?", (path,))
            db.executemany("INSERT INTO file_chunks (path, mtime, model, number, start, stop, vector) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    def remove(self, paths: list[str]) -> None:
        with self._db.connect() as db:
            db.executemany("DELETE FROM file_chunks WHERE path = ?", [(path,) for path in paths])

    def forget_other_models(self, model: str) -> None:
        with self._db.connect() as db:
            db.execute("DELETE FROM file_chunks WHERE model != ?", (model,))

    def count(self) -> int:
        with self._db.connect() as db:
            return db.execute("SELECT COUNT(*) FROM file_chunks WHERE number >= 0").fetchone()[0]

    def chunks(self, model: str) -> Iterator[Chunk]:
        with self._db.connect() as db:
            for row in db.execute("SELECT * FROM file_chunks WHERE model = ? AND number >= 0", (model,)):
                vector = array("f")
                vector.frombytes(row["vector"])
                yield Chunk(row["path"], row["mtime"], row["start"], row["stop"], vector)
