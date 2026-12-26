"""The versions of a base or master table, written with Spark (D214). The rows are the ones that model_history.Local gives.

The table is split by the mark of the latest version, so a MERGE with a few keys does not read the old versions. One MERGE
closes, corrects and adds. The table is written again as a whole only when it starts to keep versions, or when its columns
are not the same any more.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from prism.core import change_list, surrogate_keys
from prism.core.model_history import NOT_IN_ORDER, PROPERTY, VERSION_NUMBER, Counts, HistoryError, Keep, names, renamed
from prism.core.row_hash import MODEL_COLUMNS
from prism.core.run_log import log

OP, NEW_HASH, OLD_HASH, KEY, END, START, FIRST = (f"__prism_{x}" for x in ("op", "new", "old", "key", "end", "start", "first"))
TICK = "INTERVAL 1 MILLISECOND"


def every_version(settings: Any, df: Any) -> Any:
    """A table with the history columns that a model reads: under their names of today, and added when it has none yet."""
    from pyspark.sql import functions as F

    for old, new in renamed(settings, df.columns).items():
        df = df.withColumnRenamed(old, new)
    start, end, flag = names(settings)
    if flag in df.columns:
        return df
    return df.withColumns({start: F.col("updated_ts"), end: _open_end(settings), flag: F.lit(settings.scd2_flags["current"])})


def lake_at(settings: Any, df: Any, at: Any) -> Any:
    """model_history.lake_at with Spark."""
    from pyspark.sql import functions as F

    start, end, flag = names(settings)
    now, open_ = F.lit(at).cast("timestamp"), F.coalesce(F.col(end) > F.lit(at).cast("timestamp"), F.lit(True))
    return df.where(F.col(start) <= now).withColumns({
        end: F.when(open_, _open_end(settings)).otherwise(F.col(end)),
        flag: F.when(open_, settings.scd2_flags["current"]).otherwise(settings.scd2_flags["expired"])})


def is_latest(settings: Any) -> Any:
    from pyspark.sql import functions as F

    flag = F.col(names(settings)[2])
    return (flag == F.lit(settings.scd2_flags["current"])) | flag.isNull()


def _open_end(settings: Any) -> Any:
    from pyspark.sql import functions as F

    return F.lit(settings.scd2_open_end).cast("timestamp")


class Write:
    """One run of a model that keeps history, over its table."""

    def __init__(self, engine: Any, layer: str, name: str, new: Any, key: list[str], keep: Keep, wanted: int):
        """`new`: the rows of the run, one for each key, with their hashes and the time of the run."""
        from prism.engine.spark_iceberg import _types

        self.engine, self.layer, self.name, self.new, self.key, self.keep = engine, layer, name, new, key, keep
        self.wanted, self.settings = wanted, keep.settings
        self.ident = f"{engine.cat}.{layer}.{name}"
        self.start, self.end, self.flag = names(self.settings)
        self.business = [c for c in new.columns if c not in MODEL_COLUMNS]
        self.before, self.number, self.table, self.extra, self.same_columns = None, None, None, [], False
        stored = engine.spark.table(self.ident) if engine._exists(self.ident) else None
        if stored is None or "key_hash" not in stored.columns:
            return
        self.before = engine._property(self.ident, PROPERTY)
        self.number = engine._property(self.ident, VERSION_NUMBER) or None
        if self.number and self.number != keep.number:
            stored = stored.drop(self.number)
        if self.before is None:  # its rows become the latest versions, from when they were last written
            stored = self._first_versions(stored)
        self.table = every_version(self.settings, stored)
        have = _types(self.table)
        self.extra = [c for c in have if c not in (*new.columns, *names(self.settings), self.keep.number)]
        self.same_columns = self.before is not None and self.number == keep.number and self.table.columns == stored.columns and all(
            have.get(c) == t for c, t in _types(new).items())

    def _first_versions(self, stored: Any) -> Any:
        from pyspark.sql import functions as F

        from prism.engine.spark_iceberg import _one_row

        if "record_hash" not in stored.columns:  # written before the model had a load block
            stored = self.engine._with_record_hash(stored, self.new, self.key)
        return stored if self.engine._one_row_per_key(self.ident) else _one_row(stored, F.col("updated_ts").desc())

    def run(self, delete_missing: bool, rebuild: Any = None, ops: Any = None) -> tuple[dict[str, int], Counts]:
        """What the run did to the rows, and to the versions."""
        from pyspark.sql import functions as F

        from prism.engine.spark_iceberg import FEW_KEYS

        total = self.new.count()

        def carry(rows_after: int, n: int = 0, listed: Callable[[], Any] = lambda: None) -> dict[str, str]:
            return {} if rebuild is None else {
                change_list.READ_UP_TO: rebuild.place(rows_after),
                **self.engine._list_model_changes(self.layer, self.name, rebuild.load, n, self.same_columns, listed)}

        if self.table is None:
            with self.engine._carrying(carry(total)):
                self._replace(self._versions(self.new.withColumn(OP, F.lit("I"))), ",".join(self.key))
            return {"inserted": total, "updated": 0, "unchanged": 0, "deleted": 0}, Counts(total)

        few = rebuild is not None and not rebuild.all_rows
        in_table = {bool(r["latest"]): r["count"] for r in
                    self.table.groupBy(is_latest(self.settings).alias("latest")).count().collect()}
        touched = self._touched(rebuild.old if few else self._latest(), delete_missing).persist()
        changes = None
        try:
            counted = {r[OP]: r["count"] for r in touched.groupBy(OP).count().collect()}
            n = sum(counted.values())
            if touched.select("key_hash").distinct().count() != n:
                raise HistoryError(NOT_IN_ORDER)
            new, changed, corrected, gone = (counted.get(x, 0) for x in "IUCD")
            counts = Counts(in_table.get(True, 0) + new - gone, in_table.get(False, 0) + changed + gone, corrected,
                            self.keep.correct_all(self.before))
            if n:
                changes = self._changes(F.broadcast(touched) if n <= FEW_KEYS else touched, new and in_table.get(False))
                changes = changes.persist() if n <= FEW_KEYS else changes
            if rebuild is not None and self.same_columns:
                rebuild.compared(changes.where(f"{OP} <> 'X' OR {START} IS NULL").select(*self.key) if n else None, ops)

            def listed() -> Any:
                kind = F.when(F.col(OP) == "C", "U").otherwise(F.col(OP))
                return touched.select("key_hash", kind.alias("change_type"))

            if not self.same_columns:
                log(f"{self.ident} {'has other columns than before' if self.before else 'starts to keep old versions'}, so the "
                    "whole table is written again")
                with self.engine._carrying(carry(counts.latest, n, listed)):
                    self._replace(self._whole(changes, counts.old))
            elif n:
                with self.engine._carrying(carry(counts.latest, n, listed)):
                    self._merge(changes, touched.where(f"{OP} <> 'I'").select("key_hash"), changed + corrected + gone)
            else:
                log(f"No row of {self.ident} changed, so nothing is written")
                has_list = change_list.same_place(self.engine._last_save(self.ident))
                if rebuild is not None and (rebuild.moved(counts.latest) or not has_list):
                    self.engine.save_model_place(self.layer, self.name, carry(counts.latest))
            for name, now in self.keep.says(self.extra).items() if self.same_columns else ():
                if now != (self.engine._property(self.ident, name) or ""):
                    self.engine._set_property(self.ident, name, now)
            return {"inserted": new, "updated": changed + corrected, "unchanged": total - new - changed - corrected,
                    "deleted": gone}, counts
        finally:
            touched.unpersist()
            if changes is not None:
                changes.unpersist()

    def _latest(self) -> Any:
        return self.table.where(is_latest(self.settings))

    def _touched(self, old: Any, delete_missing: bool) -> Any:
        """Each key with a change, and what happens to it: I a first version, U a new version, C the latest version gets the
        new values, D the latest version ends. Only the hashes are compared."""
        from pyspark.sql import functions as F

        found = old.select("key_hash", F.col("record_hash").alias(OLD_HASH), F.lit(True).alias("__prism_there"))
        op = F.when(F.col(NEW_HASH).isNull(), "D").when(F.col("__prism_there").isNull(), "I") \
            .when(F.col(OLD_HASH).eqNullSafe(F.col(NEW_HASH)), "S").otherwise("C" if self.keep.correct_all(self.before) else "U")
        touched = self.new.select("key_hash", F.col("record_hash").alias(NEW_HASH)) \
            .join(found, "key_hash", "full" if delete_missing else "left").select("key_hash", op.alias(OP)).where(f"{OP} <> 'S'")
        if self.keep.correct_all(self.before) or not self.keep.looks_closer(self.before, self.number):
            return touched
        changed = touched.where(f"{OP} = 'U'").select("key_hash").persist()
        sides = [self._tracked(rows.join(changed, "key_hash", "left_semi"), name)
                 for rows, name in ((self.new, NEW_HASH), (self._latest(), OLD_HASH))]
        same = sides[0].join(sides[1], "key_hash").where(f"{NEW_HASH} <=> {OLD_HASH}").select("key_hash", F.lit(True).alias("__prism_same"))
        return touched.join(same, "key_hash", "left").select(
            "key_hash", F.when(F.col("__prism_same"), "C").otherwise(F.col(OP)).alias(OP))

    def _tracked(self, rows: Any, name: str) -> Any:
        """A hash of the columns whose change starts a version. A column that the rows do not have counts as blank."""
        from pyspark.sql import functions as F

        tracked = self.keep.tracked(self.business)
        rows = rows.select(F.col("key_hash").alias(KEY), *[c if c in rows.columns else F.lit(None).cast("string").alias(c)
                                                          for c in tracked])
        return self.engine.with_hashes(rows, [], tracked).select(F.col(KEY).alias("key_hash"), F.col("record_hash").alias(name))

    def _versions(self, rows: Any) -> Any:
        """New rows as the latest versions. `rows` can say when the version before started (START) and ended (END), and when
        the key was first written (FIRST)."""
        from pyspark.sql import functions as F

        def known(column: str) -> Any:
            return F.col(column) if column in rows.columns else F.lit(None).cast("timestamp")

        now, before, ended = F.col("updated_ts"), known(START), known(END)
        at = F.greatest(now, before + F.expr(TICK), ended)  # it passes over a blank
        if self.keep.starts:
            own = F.col(self.keep.starts).cast("timestamp")
            fits = (own <= now) & F.coalesce(own > before, F.lit(True)) & F.coalesce(own >= ended, F.lit(True))
            at = F.when(fits, own).otherwise(at)
        at = F.when(F.col(OP) == "C", before).otherwise(at)  # a corrected row is still the same version
        made = rows.select(*self.business, *[F.lit(None).cast(self.table.schema[c].dataType).alias(c) for c in self.extra],
                           "key_hash", "record_hash", F.coalesce(known(FIRST), "created_ts").alias("created_ts"), "updated_ts",
                           at.alias(self.start), _open_end(self.settings).alias(self.end),
                           F.lit(self.settings.scd2_flags["current"]).alias(self.flag), OP)
        if not self.keep.number:
            return made
        before_hash = len(self.business) + len(self.extra)
        return made.select(*made.columns[:before_hash], self._number(), *made.columns[before_hash:])

    def _number(self) -> Any:
        from pyspark.sql import functions as F

        return F.expr(surrogate_keys.spark_version_number("key_hash", f"`{self.start}`")).alias(self.keep.number)

    def _numbered(self, rows: Any) -> Any:
        """With the numbers of the old versions that were written before the model had a surrogate key."""
        from pyspark.sql import functions as F

        if not self.keep.key:
            return rows
        key = "key_hash" if self.keep.key_is_text else surrogate_keys.spark_of_hash("key_hash")
        return rows.withColumns({self.keep.key: F.expr(key), self.keep.number: self._number()})

    def _changes(self, touched: Any, look_back: Any) -> Any:
        """The rows of the MERGE. I: a version to add. X: a latest version (KEY) that ends at END. C: a latest version (KEY) that
        gets these values. A changed key has a row to add and a row that ends the version before it (START: when it starts).
        `look_back`: a new key can have old versions, so its version must not start before their end."""
        from pyspark.sql import functions as F

        latest = self._latest().join(touched.where(f"{OP} <> 'I'"), "key_hash")
        prev = latest.where(f"{OP} <> 'D'").select("key_hash", F.col(self.start).alias(START), F.col("created_ts").alias(FIRST))
        rows = self.new.join(touched.where(f"{OP} <> 'D'"), "key_hash").join(prev, "key_hash", "left")
        if look_back:
            old, first = self.table.where(~is_latest(self.settings)), touched.where(f"{OP} = 'I'")
            if self.same_columns and self.engine._hashes_are_of(self.ident, self.key):  # new keys are often the highest ones
                for within in self.engine._key_ranges(self.new.join(first, "key_hash"), self.key):
                    old = old.alias("t").where(within)
            ended = old.join(first, "key_hash").groupBy("key_hash").agg(F.max(self.end).alias(END))
            rows = rows.join(ended, "key_hash", "left")
        made = self._versions(rows)
        columns = [c for c in made.columns if c != OP]
        no_time, no_key = F.lit(None).cast("timestamp"), F.lit(None).cast("string")
        now = F.lit(self.keep.now).cast("timestamp")

        def part(df: Any, where: str, op: str, key: Any, end: Any, start: Any = no_time) -> Any:
            return df.where(where).select(*columns, F.lit(op).alias(OP), key.alias(KEY), end.alias(END), start.alias(START))

        same_key = F.col("key_hash")
        gone = self.engine._fit_rows(latest.where(f"{OP} = 'D'").drop(OP), made.drop(OP)).withColumn(OP, F.lit("D"))
        return part(made, f"{OP} <> 'C'", "I", no_key, no_time) \
            .unionByName(part(made, f"{OP} = 'C'", "C", same_key, no_time)) \
            .unionByName(part(made, f"{OP} = 'U'", "X", same_key, F.col(self.start), F.col(self.start))) \
            .unionByName(part(gone, f"{OP} = 'D'", "X", same_key, F.greatest(now, F.col(self.start) + F.expr(TICK))))

    def _merge(self, changes: Any, keys: Any, n: int) -> None:
        """One save. The condition names the latest versions and, for a few keys, their hashes, so Spark reads only the files
        that can have them."""
        from prism.engine.spark_iceberg import KEYS_IN_A_LIST, MERGE_KEYS, _q

        columns = [c for c in changes.columns if c not in (OP, KEY, END, START)]
        if not n:
            log(f"Adding the versions of new keys to {self.ident}")
            changes.select(*columns).writeTo(self.ident).append()
            return
        view = f"prism_versions_{self.name}"
        current = self.settings.scd2_flags["current"].replace("'", "''")
        expired = self.settings.scd2_flags["expired"].replace("'", "''")
        on = [f"t.{_q(self.flag)} = '{current}'", f"t.key_hash = s.{KEY}"]
        if n <= MERGE_KEYS:
            hashes = sorted(r[0] for r in keys.collect())
            lists = [hashes[i:i + KEYS_IN_A_LIST] for i in range(0, n, KEYS_IN_A_LIST)]
            on.append("(" + " OR ".join(f"t.key_hash IN ({', '.join(repr(h) for h in some)})" for some in lists) + ")")
        if self.engine._hashes_are_of(self.ident, self.key):
            on += self.engine._key_ranges(changes.where(f"{KEY} IS NOT NULL"), self.key)
        log(f"MERGE of the versions of {n} changed rows into {self.ident}" + (", with their keys in its condition" if n <= MERGE_KEYS else ""))
        stay = ("key_hash", "created_ts", self.start, self.end, self.flag)
        values = ", ".join(f"t.{_q(c)} = s.{_q(c)}" for c in columns if c not in stay)
        changes.createOrReplaceTempView(view)
        try:
            self.engine.spark.sql(f"""
                MERGE INTO {self.ident} t USING {view} s ON {' AND '.join(on)}
                WHEN MATCHED AND s.{OP} = 'C' THEN UPDATE SET {values}
                WHEN MATCHED THEN UPDATE SET t.{_q(self.end)} = s.{END}, t.{_q(self.flag)} = '{expired}', t.updated_ts = s.updated_ts
                WHEN NOT MATCHED AND s.{OP} = 'I' THEN INSERT ({', '.join(_q(c) for c in columns)})
                    VALUES ({', '.join('s.' + _q(c) for c in columns)})
            """)
        finally:
            self.engine.spark.catalog.dropTempView(view)
        log(f"Saved {self.ident} (snapshot {self.engine._current_snapshot(self.ident)})")

    def _whole(self, changes: Any, old: int) -> Any:
        """The whole table after the run. A column that the model no longer gives stays while an old version is there."""
        from pyspark.sql import functions as F

        from prism.engine.spark_iceberg import RowsDoNotFit, _union

        rows = self.table
        parts = []
        if changes is not None:
            ends = changes.where(f"{KEY} IS NOT NULL").select(F.col(KEY).alias("key_hash"), OP, END, F.col("updated_ts").alias(FIRST))
            rows = rows.join(ends, "key_hash", "left").withColumn(OP, F.when(is_latest(self.settings), F.col(OP)))
            ended = F.col(OP) == "X"
            rows = rows.where(f"{OP} IS NULL OR {OP} <> 'C'").select(*[
                F.when(ended, F.col(END)).otherwise(F.col(c)).alias(c) if c == self.end else
                F.when(ended, F.lit(self.settings.scd2_flags["expired"])).otherwise(F.col(c)).alias(c) if c == self.flag else
                F.when(ended, F.lit(self.keep.now).cast("timestamp")).otherwise(F.col(c)).alias(c) if c == "updated_ts" else c
                for c in self.table.columns])
            parts = [changes.where(f"{OP} <> 'X'")]
        shape = self._versions(self.new.withColumn(OP, F.lit("I"))).drop(OP)
        if not old:
            shape = shape.drop(*self.extra)
            self.extra = []
        rows = rows.drop(*filter(None, (self.keep.key, self.keep.number)))  # the key can have the other type
        try:
            rows = self.engine._fit_rows(rows, shape, "Give the column a new name", exact=True)
        except RowsDoNotFit as exc:
            raise HistoryError(str(exc)) from exc
        return self._numbered(_union([rows, *(p.select(*shape.columns) for p in parts)]))

    def _replace(self, rows: Any, hashed_key: str = "") -> None:
        self.engine._replace(self.layer, self.name, rows.drop(OP), one_row_per_key=False, hashed_key=hashed_key, wanted=self.wanted,
                             split_by=self.flag, says=self.keep.says(self.extra))

