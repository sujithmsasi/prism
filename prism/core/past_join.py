"""The end of a fill (D217): the versions built from the datalake, and what only the table knows.

The table can have rows from before the first day, keys that the datalake does not give, and starts that are more exact than the
last build of a month. A row of the table says: from this time I had these values. The versions built from the datalake come first,
and such a row only fills the times that they leave open, or corrects the start of the next version.

One SQL does this on both engines, over the views `filled` and `table_now`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from prism.core import model_history, surrogate_keys
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec
from prism.core.row_hash import MODEL_COLUMNS


@dataclass(frozen=True)
class PastJoin:
    settings: Settings
    spec: ModelSpec
    first: datetime  # the time of the first build
    now: datetime  # and of the last one
    tracked: tuple[str, ...]  # the columns whose change starts a version
    corrects: bool  # the table was written by older logic, and the model corrects its rows
    differs: bool  # it was written by older logic, and each row of the new logic is a new version
    number: str | None  # the column with the version numbers in the table

    def local(self, rows: Any, old: Any) -> tuple[Any, list[str]]:
        """The rows of the table to write, and the columns that only its old versions have."""
        from prism.core import modelling  # it imports the engines

        con = modelling._connect()  # noqa: SLF001
        try:
            con.register("filled", rows), con.register("table_now", old)
            sql = _Sql(self, _types(con, "filled"), _types(con, "table_now"), lambda n: '"' + n.replace('"', '""') + '"', "VARCHAR",
                       lambda t: f"TIMESTAMPTZ '{t.isoformat()}'")
            extra = sql.extra(lambda text: con.execute(text).fetchall()[0])
            out = modelling._utc(modelling._as_table(con.sql(sql.rows(extra)).to_arrow_table()))  # noqa: SLF001
        finally:
            con.close()
        schema = rows.schema
        for c in extra:
            schema = schema.append(old.schema.field(c))
        out = surrogate_keys.filled(self.settings, self.spec, out.select(schema.names).cast(schema))
        model_history.check_order(self.settings, out)
        return out.select(schema.names), extra

    def in_spark(self, rows: Any, old: Any) -> tuple[Any, list[str]]:
        rows.createOrReplaceTempView("filled"), old.createOrReplaceTempView("table_now")
        spark = rows.sparkSession
        sql = _Sql(self, dict(rows.dtypes), dict(old.dtypes), lambda n: "`" + n.replace("`", "``") + "`", "STRING",
                   lambda t: f"TIMESTAMP '{t.isoformat()}'")
        extra = sql.extra(lambda text: spark.sql(text).collect()[0])
        out = surrogate_keys.filled_in_spark(self.settings, self.spec, spark.sql(sql.rows(extra)))
        return out.select(*rows.columns, *extra), extra


def _types(con: Any, view: str) -> dict[str, str]:
    return {r[0]: r[1] for r in con.execute(f"DESCRIBE {view}").fetchall()}


@dataclass
class _Sql:
    join: PastJoin
    new: dict[str, str]  # the columns of the filled rows, with their types
    old: dict[str, str]  # and of the table
    q: Callable[[str], str]
    text: str
    at: Callable[[datetime], str]

    @property
    def numbers(self) -> set[str | None]:
        """The surrogate key and the numbers of the versions, which are made again."""
        key = self.join.spec.surrogate_key
        return {key, surrogate_keys.version_column(key) if key else None, self.join.number}

    def _same(self, a: str, b: str) -> str:
        """The two rows have the same values. A column that the table does not have yet says nothing."""
        if self.join.differs:
            return "FALSE"
        out = []
        for c in (c for c in self.join.tracked if c in self.old and c in self.new):
            x, y, kinds = f"{a}.{self.q(c)}", f"{b}.{self.q(c)}", {self.new[c].lower(), self.old[c].lower()}
            if len(kinds) > 1 or kinds <= {"string", "varchar"} or any(k.startswith("map") for k in kinds):
                out.append(f"coalesce(CAST({x} AS {self.text}), '') = coalesce(CAST({y} AS {self.text}), '')")
            else:
                out.append(f"{x} IS NOT DISTINCT FROM {y}")
        return " AND ".join(out) or "TRUE"

    def _what(self) -> str:
        """For each key of the table: `stay` (the filled versions say it all), `move` (the next filled version started at the time that
        the table says), `cut` (a row that was gone on the first day) or `add` (a row until the next version, or until now)."""
        start, end, _ = map(self.q, model_history.names(self.join.settings))
        since = start if model_history.names(self.join.settings)[0] in self.old else "updated_ts"
        cut = f"__s < {self.at(self.join.first)} AND (nxt IS NULL OR nxt > {self.at(self.join.first)})" if self.join.spec.load.delete_missing else "FALSE"
        return f"""
WITH e AS (SELECT * FROM (SELECT *, {since} AS __s, row_number() OVER (PARTITION BY key_hash ORDER BY updated_ts DESC) AS __n
           FROM table_now) t WHERE __n = 1),
a AS (SELECT e.key_hash, e.__s, max(CASE WHEN f.{start} <= e.__s AND e.__s < f.{end} THEN f.{start} END) AS cover,
             min(CASE WHEN f.{start} > e.__s THEN f.{start} END) AS nxt
      FROM e LEFT JOIN filled f ON f.key_hash = e.key_hash GROUP BY e.key_hash, e.__s),
b AS (SELECT a.key_hash, a.__s, a.cover, a.nxt, n.key_hash IS NOT NULL AND {self._same('e', 'n')} AS same_next,
             c.key_hash IS NOT NULL AND {self._same('e', 'c')} AS same_cover
      FROM a JOIN e ON e.key_hash = a.key_hash
      LEFT JOIN filled n ON n.key_hash = a.key_hash AND n.{start} = a.nxt
      LEFT JOIN filled c ON c.key_hash = a.key_hash AND c.{start} = a.cover),
d AS (SELECT key_hash, __s, cover, nxt, CASE
        WHEN cover IS NOT NULL THEN CASE WHEN same_next AND NOT same_cover AND cover < __s THEN 'move' ELSE 'stay' END
        WHEN {cut} THEN 'cut'
        WHEN nxt IS NOT NULL AND (same_next OR {'TRUE' if self.join.corrects else 'FALSE'}) THEN 'move'
        ELSE 'add' END AS what FROM b)"""

    def extra(self, one: Callable[[str], Any]) -> list[str]:
        """The columns that the model does not give any more, and that an added row has a value in. A value that does not fit the
        type of today is refused, as in a run."""
        mine = {*model_history.names(self.join.settings), *MODEL_COLUMNS, *self.numbers}
        gone = [c for c in self.old if c not in self.new and c not in mine]
        other = [c for c in self.old if c in self.new and self.old[c].lower() != self.new[c].lower() and c not in mine]
        if not gone and not other:
            return []
        ask = [f"count(e.{self.q(c)})" for c in gone] + [
            f"sum(CASE WHEN TRY_CAST(TRY_CAST(e.{self.q(c)} AS {self.new[c]}) AS {self.old[c]}) IS DISTINCT FROM e.{self.q(c)} THEN 1 ELSE 0 END)"
            for c in other]
        found = list(one(f"{self._what()} SELECT {', '.join(ask)} FROM d JOIN e ON e.key_hash = d.key_hash WHERE d.what IN ('cut', 'add')"))
        for c, n in zip(other, found[len(gone):]):
            if n:
                raise model_history.HistoryError(f"The table has a row that only it knows, and its {c} ({self.old[c]}) does not fit {self.new[c]}")
        return [c for c, n in zip(gone, found) if n]

    def rows(self, extra: Iterable[str]) -> str:
        names = model_history.names(self.join.settings)
        start, end, flag = map(self.q, names)
        flags, now = self.join.settings.scd2_flags, self.at(self.join.now)
        open_ = f"{self.at(self.join.settings.scd2_open_end)}"
        until = f"CASE WHEN d.what = 'cut' THEN {self.at(self.join.first)} ELSE coalesce(d.nxt, " \
                f"{f'greatest({now}, d.__s + INTERVAL 1 MILLISECOND)' if self.join.spec.load.delete_missing else open_}) END"
        filled = {names[0]: f"CASE WHEN d.what = 'move' AND f.{start} = d.nxt THEN d.__s ELSE f.{start} END",
                  names[1]: f"CASE WHEN d.what = 'move' AND f.{start} = d.cover AND f.{end} > d.__s THEN d.__s ELSE f.{end} END",
                  "created_ts": "least(f.created_ts, coalesce(e.created_ts, f.created_ts))"}
        added = {names[0]: "d.__s", names[1]: until,
                 names[2]: f"CASE WHEN {until} = {open_} THEN '{flags['current']}' ELSE '{flags['expired']}' END",
                 "updated_ts": f"CASE WHEN {until} = {open_} THEN e.updated_ts ELSE {now} END"}
        one = [f"{filled.get(c, f'f.{self.q(c)}')} AS {self.q(c)}" for c in self.new]
        one += [f"CAST(NULL AS {self.old[c]}) AS {self.q(c)}" for c in extra]
        two = [f"CAST({added.get(c, f'e.{self.q(c)}' if c in self.old and c not in self.numbers else 'NULL')} AS {t}) AS {self.q(c)}" for c, t in self.new.items()]
        two += [f"e.{self.q(c)}" for c in extra]
        return f"""{self._what()}
SELECT {', '.join(one)}
FROM filled f LEFT JOIN d ON d.key_hash = f.key_hash LEFT JOIN e ON e.key_hash = f.key_hash
UNION ALL
SELECT {', '.join(two)}
FROM d JOIN e ON e.key_hash = d.key_hash WHERE d.what IN ('cut', 'add')"""
