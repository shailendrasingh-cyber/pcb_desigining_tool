"""Snapshot-based undo/redo."""
from __future__ import annotations

from .models import Project


class UndoStack:
    def __init__(self, limit: int = 200) -> None:
        self._undo: list[str] = []
        self._redo: list[str] = []
        self.limit = limit

    def checkpoint(self, project: Project) -> None:
        self.push_json(project.model_dump_json())

    def push_json(self, snapshot: str) -> None:
        self._undo.append(snapshot)
        del self._undo[: -self.limit]
        self._redo.clear()

    def undo(self, current: Project) -> Project | None:
        if not self._undo:
            return None
        self._redo.append(current.model_dump_json())
        return Project.model_validate_json(self._undo.pop())

    def redo(self, current: Project) -> Project | None:
        if not self._redo:
            return None
        self._undo.append(current.model_dump_json())
        return Project.model_validate_json(self._redo.pop())
