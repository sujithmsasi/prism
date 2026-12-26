"""Synthetic source systems for the navigation demo (D43): generic names, generated metadata, no real systems.

Writes object specs under specs/finance_accounting/<system>/ so the domain shows several source systems of
different shapes, each named for the business system and ingested by its own method: aps (payments database,
full JDBC extract every day), bank_gateway (full-load files), fin (Qlik Replicate CDC change feed) and treasury
(AWS DMS full load and change files).
The specs are generated: change this file and re-run it, never edit the YAML by hand.

    python -m data.synthetic.catalog_seed            # rewrite the specs
    python -m data.synthetic.catalog_seed --check    # exit 1 if the committed specs differ
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec

DOMAIN = "finance_accounting"
OWNER = "domain owner"
SPECS = Path(__file__).resolve().parents[2] / "specs" / DOMAIN

AMOUNT = "decimal(18,2)"
RATE = "decimal(18,8)"

# Reusable column templates: (name, type, required, description)
AUDIT = [("created_at", "timestamp", False, "Row creation time in the source system"),
         ("updated_at", "timestamp", True, "Last change time in the source system; incremental watermark")]

# APS: a payments database read over JDBC, every table a full extract once a day (D60).
# schema -> table -> (description, primary key, extra columns)
APS_SCHEMA = "aps"
JDBC_TABLES: dict[str, dict[str, tuple[str, list[str], list[tuple[str, str, bool, str | None]]]]] = {
    APS_SCHEMA: {
        "onetimetransaction": ("One-time card transactions, one row per transaction", ["transaction_id"], [
            ("transaction_id", "bigint", True, None), ("pan_id", "bigint", True, "Card, see paninfo"),
            ("merchant_account", "string", True, None), ("psp_reference", "string", True, "Payment provider reference"),
            ("transaction_type", "string", True, "sale or refund"), ("transaction_ts", "timestamp", True, None),
            ("currency_code", "string", True, None), ("amount", AMOUNT, True, None), ("status", "string", True, None)]),
        "paninfo": ("Card details per tokenised card number (no real card numbers)", ["pan_id"], [
            ("pan_id", "bigint", True, None), ("pan_token", "string", True, "Token that stands for the card number"),
            ("card_scheme", "string", True, None), ("issuer_country", "string", True, None),
            ("expiry_month", "int", True, None), ("expiry_year", "int", True, None), ("is_active", "boolean", True, None)]),
    },
}

# Full-load files: name -> (description, key, columns as (name, header, type, required))
EFT_FILES: dict[str, tuple[str, list[str], list[tuple[str, str, str, bool]]]] = {
    "eft_payment_instruction": ("Outgoing payment instructions sent to the bank", ["instruction_id"], [
        ("instruction_id", "Instruction Id", "string", True), ("debtor_account", "Debtor Account", "string", True),
        ("creditor_name", "Creditor Name", "string", True), ("creditor_iban", "Creditor IBAN", "string", True),
        ("currency", "Currency", "string", True), ("amount", "Amount", AMOUNT, True),
        ("requested_date", "Requested Execution Date", "date", True)]),
    "eft_payment_status": ("Status of each instruction as reported by the bank", ["instruction_id"], [
        ("instruction_id", "Instruction Id", "string", True), ("status_code", "Status Code", "string", True),
        ("status_reason", "Status Reason", "string", False), ("status_ts", "Status Timestamp", "timestamp", True)]),
    "eft_return": ("Returned payments", ["return_id"], [
        ("return_id", "Return Id", "string", True), ("instruction_id", "Original Instruction Id", "string", True),
        ("return_reason", "Return Reason", "string", True), ("amount", "Returned Amount", AMOUNT, True),
        ("return_date", "Return Date", "date", True)]),
    "eft_bank_ack": ("Bank acknowledgements per submitted batch", ["batch_ref"], [
        ("batch_ref", "Batch Reference", "string", True), ("ack_status", "Acknowledgement Status", "string", True),
        ("received_ts", "Received Timestamp", "timestamp", True), ("instruction_count", "Instruction Count", "int", True)]),
    "eft_beneficiary": ("Payee master data held at the bank", ["beneficiary_id"], [
        ("beneficiary_id", "Beneficiary Id", "string", True), ("name", "Name", "string", True),
        ("iban", "IBAN", "string", True), ("bic", "BIC", "string", False), ("country", "Country", "string", True)]),
    "eft_batch_summary": ("Totals per payment batch", ["batch_ref"], [
        ("batch_ref", "Batch Reference", "string", True), ("currency", "Currency", "string", True),
        ("total_amount", "Total Amount", AMOUNT, True), ("instruction_count", "Instruction Count", "int", True)]),
    "eft_rejection": ("Instructions rejected before execution", ["instruction_id"], [
        ("instruction_id", "Instruction Id", "string", True), ("reject_code", "Reject Code", "string", True),
        ("reject_text", "Reject Text", "string", False), ("rejected_ts", "Rejected Timestamp", "timestamp", True)]),
    "eft_remittance": ("Remittance advice lines", ["instruction_id", "line_number"], [
        ("instruction_id", "Instruction Id", "string", True), ("line_number", "Line Number", "int", True),
        ("document_ref", "Document Reference", "string", True), ("amount", "Amount", AMOUNT, True)]),
}


def _jdbc_spec(schema: str, table: str, description: str, key: list[str],
               columns: list[tuple[str, str, bool, str | None]]) -> dict[str, Any]:
    cols = [{"name": n, "source": n, "type": t, "required": r, "description": d} for n, t, r, d in columns]
    cols += [{"name": n, "source": n, "type": t, "required": r, "description": d} for n, t, r, d in AUDIT]
    return {
        "domain": DOMAIN, "object": table, "description": f"{description} (synthetic metadata).", "owner": OWNER,
        "source": {"system": "aps", "connector": "jdbc", "source_schema": schema, "source_table": table,
                   "extract": "full", "description": "Full extract every day; keys missing from the extract are "
                                                     "closed in the datalake."},
        "group": schema, "tags": ["full_load"],
        "freshness_tier": "end_of_day", "load_mode": "full_file",
        "columns": cols, "key": key,
        "datalake": {"history": "scd2", "effective_date": "business_date"},
        "tests": {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse", "row_counts"]},
    }


def _eft_spec(name: str, description: str, key: list[str], columns: list[tuple[str, str, str, bool]]) -> dict[str, Any]:
    short = name.removeprefix("eft_")
    return {
        "domain": DOMAIN, "object": name, "description": f"{description} (synthetic metadata).", "owner": OWNER,
        "source": {"system": "bank_gateway", "connector": "file_csv",
                   "location": f"landing/{DOMAIN}/bank_gateway/{short}/", "file_pattern": f"{short}_*.csv",
                   "description": "Each file is a full snapshot (load_mode full_file)."},
        "group": "inbound" if short in {"payment_status", "return", "bank_ack", "rejection"} else "outbound",
        "tags": ["full_load"],
        "freshness_tier": "end_of_day", "load_mode": "full_file",
        "columns": [{"name": n, "source": h, "type": t, "required": r} for n, h, t, r in columns],
        "key": key,
        "tests": {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse", "row_counts"]},
    }


# FIN: a Qlik Replicate change feed (D61). Header columns as Qlik writes them to its change files.
QLIK_HEADERS = [
    ("header__change_seq", "header__change_seq", "string", True,
     "Qlik change sequence: commit time and a 19-digit change number, increases monotonically"),
    ("header__change_oper", "header__change_oper", "string", True, "I, U, D or B (before-image)"),
    ("header__timestamp", "header__timestamp", "timestamp", True, "Original change time in UTC"),
    ("header__change_mask", "header__change_mask", "string", False, "Bit mask of the changed columns (hex)"),
    ("header__stream_position", "header__stream_position", "string", False, "Position in the source log"),
    ("header__operation", "header__operation", "string", True, "INSERT, UPDATE, DELETE or BEFOREIMAGE"),
    ("header__transaction_id", "header__transaction_id", "string", False, "Source transaction id"),
]
PAYMENT_IN_TRANSIT = [
    ("payment_id", "payment_id", "bigint", True, None),
    ("payment_reference", "payment_reference", "string", True, None),
    ("legal_entity_code", "legal_entity_code", "string", True, None),
    ("bank_account_id", "bank_account_id", "int", True, None),
    ("currency_code", "currency_code", "string", True, None),
    ("amount", "amount", AMOUNT, True, None),
    ("transit_status", "transit_status", "string", True, "initiated, in_transit, settled or returned"),
    ("value_date", "value_date", "date", True, None),
    ("expected_settlement_date", "expected_settlement_date", "date", False, None),
]


def _cdc_spec() -> dict[str, Any]:
    return {
        "domain": DOMAIN, "object": "payment_in_transit",
        "description": "Payments sent but not yet settled, from the finance platform's Qlik Replicate change feed: "
                       "inserts, updates and deletes (synthetic metadata).",
        "owner": OWNER,
        "source": {"system": "fin", "connector": "cdc", "location": f"landing/{DOMAIN}/fin/payment_in_transit/",
                   "file_pattern": "payment_in_transit__ct_*.csv", "op_column": "header__operation",
                   "op_values": {"insert": "INSERT", "update": "UPDATE", "delete": "DELETE",
                                 "before_image": "BEFOREIMAGE"},
                   "sequence_column": "header__change_seq", "timestamp_column": "header__timestamp",
                   "header_prefix": "header__",
                   "description": "Qlik Replicate change table files (__ct); changes apply in header__change_seq order."},
        "group": "treasury", "tags": ["cdc"],
        "freshness_tier": "intraday", "load_mode": "incremental_file",
        "columns": [{"name": n, "source": h, "type": t, "required": r, "description": d}
                    for n, h, t, r, d in QLIK_HEADERS + PAYMENT_IN_TRANSIT],
        "key": ["payment_id"],
        "datalake": {"history": "scd2", "effective_date": "column", "effective_date_column": "header__timestamp"},
        "tests": {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse"]},
    }


# treasury: the treasury platform's bank transfers, replicated by an AWS DMS task to S3 (D98). The file layout
# follows data/synthetic/dms_cdc.py: no header row, Op first (missing from full-load rows), the endpoint's
# timestamp column, the table's columns, then transact_seq from $AR_H_CHANGE_SEQ. Order matters: PRISM reads a
# file without a header by the spec's column order.
DMS_HEADERS = [
    ("op", "Op", "string", True, "I insert, U update, D delete; PRISM fills I for full-load rows, which have none"),
    ("dms_commit_ts", "dms_commit_ts", "timestamp", True,
     "Commit time in the source (UTC); for full-load rows, the time DMS read the row"),
]
BANK_TRANSFER = [
    ("transfer_id", "transfer_id", "bigint", True, None),
    ("transfer_reference", "transfer_reference", "string", True, None),
    ("debit_account_id", "debit_account_id", "int", True, None),
    ("credit_account_id", "credit_account_id", "int", True, None),
    ("currency_code", "currency_code", "string", True, None),
    ("amount", "amount", AMOUNT, True, None),
    ("transfer_status", "transfer_status", "string", True, "requested, approved, executed or rejected"),
    ("requested_date", "requested_date", "date", True, None),
    ("executed_at", "executed_at", "timestamp", False, "When the bank executed the transfer (UTC)"),
    ("transact_seq", "transact_seq", "string", False,
     "$AR_H_CHANGE_SEQ added by a DMS transformation rule: orders changes; empty for full-load rows"),
]


def _dms_spec() -> dict[str, Any]:
    return {
        "domain": DOMAIN, "object": "bank_transfer",
        "description": "Bank transfers from the treasury platform, replicated by AWS DMS: a full load, then change "
                       "files with inserts, updates and deletes (synthetic metadata).",
        "owner": OWNER,
        "source": {"system": "treasury", "connector": "cdc", "location": f"landing/{DOMAIN}/treasury/bank_transfer/",
                   "file_pattern": "*.csv", "op_column": "op", "sequence_column": "transact_seq",
                   "timestamp_column": "dms_commit_ts", "file_format": "csv", "csv_header": False,
                   "full_load_pattern": "LOAD*",
                   "description": "AWS DMS files on S3: LOAD files first, then change files in transact_seq order. "
                                  "No header row, so columns are read in the order listed here."},
        "group": "treasury", "tags": ["cdc"],
        "freshness_tier": "intraday", "load_mode": "incremental_file",
        "columns": [{"name": n, "source": h, "type": t, "required": r, "description": d}
                    for n, h, t, r, d in DMS_HEADERS + BANK_TRANSFER],
        "key": ["transfer_id"],
        "datalake": {"history": "scd2", "effective_date": "column", "effective_date_column": "dms_commit_ts"},
        "tests": {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse"]},
    }


def build() -> dict[Path, str]:
    """Canonical YAML per spec file, validated by the same Pydantic models as every spec."""
    out: dict[Path, str] = {}

    def add(system: str, data: dict[str, Any]) -> None:
        data.setdefault("base", {"enabled": True})  # seeded objects keep their 1:1 base table (D71, D74)
        out[SPECS / system / f"{data['object']}.yaml"] = dump_object_spec(ObjectSpec.model_validate(data))

    for schema, tables in JDBC_TABLES.items():
        for table, (description, key, columns) in tables.items():
            add("aps", _jdbc_spec(schema, table, description, key, columns))
    for name, (description, key, columns) in EFT_FILES.items():
        add("bank_gateway", _eft_spec(name, description, key, columns))
    add("fin", _cdc_spec())
    add("treasury", _dms_spec())
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if the committed specs differ")
    args = parser.parse_args(argv)
    files = build()
    stale = [p for p, text in files.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if args.check:
        for p in stale:
            print(f"out of date: {p.relative_to(SPECS.parents[1])}")
        return 1 if stale else 0
    for p, text in files.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(files)} specs under {SPECS.relative_to(SPECS.parents[1])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
