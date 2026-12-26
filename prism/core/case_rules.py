"""The load rules an object spec uses, as short ids (D229). A shared test case has the rules of its spec, so the cases
that say something about an object are the ones whose rules the object uses too."""

from __future__ import annotations

from prism.core.spec import ObjectSpec

# Each rule in plain words, for a note that a person reads (D230)
WORDS = {
    "source:file_csv": "CSV files",
    "source:file_json": "JSON files",
    "source:cdc": "change files",
    "source:jdbc": "a database extract",
    "source:kafka": "Kafka messages",
    "source:salesforce": "Salesforce",
    "source:rest_api": "a REST API",
    "load:incremental_file": "files with new and changed rows",
    "load:full_file": "full files",
    "datalake:scd2": "a datalake with history",
    "datalake:append": "a datalake that keeps every landed row",
    "cdc:full_load_files": "full-load files beside the change files",
    "cdc:no_header_row": "change files without a header row",
    "cdc:parquet": "change files in Parquet",
    "effective_date:arrival": "versions dated by the time of the load",
    "effective_date:business_date": "versions dated by the business date",
    "effective_date:column": "versions dated by a column",
    "effective_date:file_name": "versions dated by the file name",
    "base:scd1": "a base copy",
    "base:scd2": "a base with history",
    "base:keep_duplicates": "a base that keeps rows that are there twice",
    "time_zone:column": "times with a time zone column",
    "columns:staging_only": "columns that stay in staging only",
    "schema_change:allow_new_columns": "new columns that are let in",
    "child_tables": "lists that become their own tables",
}


def rules_of(spec: ObjectSpec) -> list[str]:
    """The rule ids of a spec, sorted. Only settings that change the rows a load writes have an id.

    A setting where one choice rules out the other always has an id, also for its default: the source, the load mode,
    the history of the datalake and where a version gets its date. A setting that adds something has an id only when it
    is on, such as base. The tool that wrote a change file has no id: the spec names its columns and codes, not the tool."""
    source = spec.source
    rules = {f"source:{source.connector}", f"load:{spec.load_mode}", f"datalake:{spec.datalake.history}",
             f"effective_date:{spec.datalake.effective_date or 'arrival'}"}
    if source.connector == "cdc":
        if source.full_load_pattern:
            rules.add("cdc:full_load_files")
        if source.csv_header is False:
            rules.add("cdc:no_header_row")
        if source.reads_parquet:
            rules.add("cdc:parquet")
    if spec.base.enabled:
        rules.add(f"base:{spec.base.history}")
        if spec.base.dedupe == "none":
            rules.add("base:keep_duplicates")
    if any(c.time_zone_from for c in spec.columns):
        rules.add("time_zone:column")
    if any(c.staging_only for c in spec.columns):
        rules.add("columns:staging_only")
    if spec.schema_change == "allow_new_columns":
        rules.add("schema_change:allow_new_columns")
    if spec.child_tables:
        rules.add("child_tables")
    return sorted(rules)


def words(rule: str) -> str:
    """A rule id in plain words. An id without words comes back as it is."""
    return WORDS.get(rule, rule)
