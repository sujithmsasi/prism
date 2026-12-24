"""Engine interface. Core calls an engine; the spec does not change between engines."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from prism.core.spec import ObjectSpec

FOLLOWED = "prism.datalake-save"  # on a 1:1 base table: the save of the datalake that it has all rows of (D215)


@dataclass
class MergeResult:
    inserted: int
    updated: int
    skipped: int
    deleted: int = 0  # current versions closed because the key was deleted or left a full snapshot
    others: bool = False  # the datalake also took rows of an earlier batch, which had failed


class Engine(Protocol):
    name: str
    staging_snapshot: int | None  # the save of the last write_staging, for an engine that keeps every batch

    def write_staging(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> int: ...
    def staged_rows(self, spec: ObjectSpec, batch: dict[str, Any]) -> list[dict[str, Any]]: ...  # a waiting batch (D212)
    def live_parts(self, spec: ObjectSpec, batches: list[dict[str, Any]]) -> tuple[Any, Any, bool]: ...  # for a live mart (D212)
    def append_datalake(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> None: ...
    def merge_datalake(self, spec: ObjectSpec, rows: list[dict[str, Any]], now) -> MergeResult: ...
    def count_datalake_batch(self, spec: ObjectSpec, batch_id: str) -> int: ...
    def merge_base(self, spec: ObjectSpec, rows: list[dict[str, Any]], now) -> MergeResult: ...
    def datalake_save(self, spec: ObjectSpec) -> int | None: ...
    # base takes what it misses from the datalake (D214, D215)
    def match_base(self, spec: ObjectSpec, now, before: int | None = None, *, closes: bool = False) -> int: ...
    def read_table(self, spec: ObjectSpec, layer: str, limit: int | None = None) -> list[dict[str, Any]]: ...
    def rename_tables(self, old_table: str, new_table: str) -> list[str]: ...
    def is_current(self, row: dict[str, Any]) -> bool: ...
