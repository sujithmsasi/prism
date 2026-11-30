"""Synthetic source systems for the navigation demo (D43): generic names, generated metadata, no real systems.

Writes object specs under specs/finance_accounting/<system>/ so the domain shows several source systems of
different shapes, each named for the business system and ingested by its own method: erp_core (database
extract over JDBC), bank_gateway (full-load files) and finance_ledger (CDC change feed).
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

# schema -> table -> (description, primary key, extra columns)
JDBC_TABLES: dict[str, dict[str, tuple[str, list[str], list[tuple[str, str, bool, str | None]]]]] = {
    "gl": {
        "gl_account": ("Chart of accounts", ["account_id"], [
            ("account_id", "bigint", True, None), ("account_code", "string", True, None),
            ("account_name", "string", True, None), ("account_type", "string", True, "Asset, liability, equity, income or expense"),
            ("parent_account_id", "bigint", False, None), ("is_active", "boolean", True, None)]),
        "gl_period": ("Accounting periods and their close status", ["period_id"], [
            ("period_id", "int", True, None), ("fiscal_year", "int", True, None), ("period_number", "int", True, None),
            ("start_date", "date", True, None), ("end_date", "date", True, None), ("status", "string", True, "open, closing or closed")]),
        "gl_journal_header": ("Journal entries, one row per entry", ["journal_id"], [
            ("journal_id", "bigint", True, None), ("legal_entity_id", "int", True, None), ("period_id", "int", True, None),
            ("journal_source", "string", True, None), ("posting_date", "date", True, None), ("description", "string", False, None),
            ("status", "string", True, None)]),
        "gl_journal_line": ("Journal entry lines", ["journal_id", "line_number"], [
            ("journal_id", "bigint", True, None), ("line_number", "int", True, None), ("account_id", "bigint", True, None),
            ("cost_center_id", "int", False, None), ("currency_code", "string", True, None),
            ("debit_amount", AMOUNT, False, None), ("credit_amount", AMOUNT, False, None), ("line_description", "string", False, None)]),
        "gl_balance": ("Period balances per account", ["account_id", "period_id", "legal_entity_id"], [
            ("account_id", "bigint", True, None), ("period_id", "int", True, None), ("legal_entity_id", "int", True, None),
            ("opening_balance", AMOUNT, True, None), ("period_debit", AMOUNT, True, None), ("period_credit", AMOUNT, True, None),
            ("closing_balance", AMOUNT, True, None)]),
        "cost_center": ("Cost centers", ["cost_center_id"], [
            ("cost_center_id", "int", True, None), ("cost_center_code", "string", True, None),
            ("cost_center_name", "string", True, None), ("manager_role", "string", False, None)]),
        "intercompany_txn": ("Intercompany transactions between legal entities", ["txn_id"], [
            ("txn_id", "bigint", True, None), ("from_entity_id", "int", True, None), ("to_entity_id", "int", True, None),
            ("currency_code", "string", True, None), ("amount", AMOUNT, True, None), ("txn_date", "date", True, None)]),
        "budget_line": ("Budget per account, cost center and period", ["budget_id", "line_number"], [
            ("budget_id", "int", True, None), ("line_number", "int", True, None), ("account_id", "bigint", True, None),
            ("cost_center_id", "int", False, None), ("period_id", "int", True, None), ("amount", AMOUNT, True, None)]),
    },
    "ap": {
        "vendor": ("Suppliers", ["vendor_id"], [
            ("vendor_id", "bigint", True, None), ("vendor_name", "string", True, None), ("country_code", "string", True, None),
            ("payment_term_id", "int", False, None), ("is_blocked", "boolean", True, None)]),
        "vendor_invoice": ("Supplier invoices", ["invoice_id"], [
            ("invoice_id", "bigint", True, None), ("vendor_id", "bigint", True, None), ("invoice_number", "string", True, None),
            ("invoice_date", "date", True, None), ("due_date", "date", True, None), ("currency_code", "string", True, None),
            ("gross_amount", AMOUNT, True, None), ("tax_amount", AMOUNT, False, None), ("status", "string", True, None)]),
        "vendor_invoice_line": ("Supplier invoice lines", ["invoice_id", "line_number"], [
            ("invoice_id", "bigint", True, None), ("line_number", "int", True, None), ("account_id", "bigint", True, None),
            ("tax_code", "string", False, None), ("net_amount", AMOUNT, True, None)]),
        "vendor_payment": ("Payments to suppliers", ["payment_id"], [
            ("payment_id", "bigint", True, None), ("vendor_id", "bigint", True, None), ("bank_account_id", "int", True, None),
            ("payment_date", "date", True, None), ("currency_code", "string", True, None), ("amount", AMOUNT, True, None),
            ("payment_method", "string", True, None)]),
        "purchase_order": ("Purchase orders", ["po_id"], [
            ("po_id", "bigint", True, None), ("vendor_id", "bigint", True, None), ("order_date", "date", True, None),
            ("currency_code", "string", True, None), ("total_amount", AMOUNT, True, None), ("status", "string", True, None)]),
        "expense_claim": ("Employee expense claims", ["claim_id"], [
            ("claim_id", "bigint", True, None), ("employee_ref", "string", True, "Pseudonymous employee reference"),
            ("claim_date", "date", True, None), ("currency_code", "string", True, None), ("amount", AMOUNT, True, None),
            ("status", "string", True, None)]),
    },
    "ar": {
        "customer": ("Customers", ["customer_id"], [
            ("customer_id", "bigint", True, None), ("customer_name", "string", True, None), ("country_code", "string", True, None),
            ("credit_limit", AMOUNT, False, None), ("segment", "string", False, None)]),
        "customer_invoice": ("Invoices to customers", ["invoice_id"], [
            ("invoice_id", "bigint", True, None), ("customer_id", "bigint", True, None), ("invoice_number", "string", True, None),
            ("invoice_date", "date", True, None), ("due_date", "date", True, None), ("currency_code", "string", True, None),
            ("gross_amount", AMOUNT, True, None), ("status", "string", True, None)]),
        "customer_receipt": ("Cash received from customers", ["receipt_id"], [
            ("receipt_id", "bigint", True, None), ("customer_id", "bigint", True, None), ("bank_account_id", "int", True, None),
            ("receipt_date", "date", True, None), ("currency_code", "string", True, None), ("amount", AMOUNT, True, None)]),
        "credit_note": ("Credit notes", ["credit_note_id"], [
            ("credit_note_id", "bigint", True, None), ("invoice_id", "bigint", False, None), ("customer_id", "bigint", True, None),
            ("issue_date", "date", True, None), ("amount", AMOUNT, True, None)]),
        "dunning_level": ("Dunning stage per open invoice", ["invoice_id"], [
            ("invoice_id", "bigint", True, None), ("level", "int", True, None), ("last_notice_date", "date", False, None)]),
    },
    "ref": {
        "legal_entity": ("Legal entities", ["legal_entity_id"], [
            ("legal_entity_id", "int", True, None), ("entity_code", "string", True, None), ("entity_name", "string", True, None),
            ("country_code", "string", True, None), ("functional_currency", "string", True, None)]),
        "currency": ("ISO currencies", ["currency_code"], [
            ("currency_code", "string", True, None), ("currency_name", "string", True, None), ("minor_units", "int", True, None)]),
        "fx_rate": ("Daily exchange rates", ["rate_date", "from_currency", "to_currency"], [
            ("rate_date", "date", True, None), ("from_currency", "string", True, None), ("to_currency", "string", True, None),
            ("rate", RATE, True, None), ("rate_type", "string", True, None)]),
        "tax_code": ("Tax codes and rates", ["tax_code"], [
            ("tax_code", "string", True, None), ("description", "string", False, None), ("rate_percent", "decimal(9,4)", True, None),
            ("country_code", "string", True, None)]),
        "payment_term": ("Payment terms", ["payment_term_id"], [
            ("payment_term_id", "int", True, None), ("term_code", "string", True, None), ("days_due", "int", True, None)]),
        "bank_account": ("Company bank accounts", ["bank_account_id"], [
            ("bank_account_id", "int", True, None), ("legal_entity_id", "int", True, None), ("currency_code", "string", True, None),
            ("account_label", "string", True, None), ("is_active", "boolean", True, None)]),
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
    reference = schema == "ref"
    return {
        "domain": DOMAIN, "object": table, "description": f"{description} (synthetic metadata).", "owner": OWNER,
        "source": {"system": "erp_core", "connector": "jdbc", "source_schema": schema,
                   "source_table": table, "extract": "full" if reference else "incremental",
                   "watermark_column": None if reference else "updated_at"},
        "group": schema, "tags": ["reference"] if reference else [],
        "freshness_tier": "end_of_day", "load_mode": "full_file" if reference else "incremental_file",
        "columns": cols, "key": key,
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


def _cdc_spec() -> dict[str, Any]:
    columns = [
        ("change_seq", "CHANGE_SEQ", "bigint", True), ("op", "OP", "string", True),
        ("change_ts", "CHANGE_TS", "timestamp", True), ("ledger_id", "LEDGER_ID", "bigint", True),
        ("account_code", "ACCOUNT_CODE", "string", True), ("currency_code", "CURRENCY_CODE", "string", True),
        ("balance", "BALANCE", AMOUNT, True), ("as_of_date", "AS_OF_DATE", "date", True),
    ]
    return {
        "domain": DOMAIN, "object": "ledger_balance_changes",
        "description": "Change records for ledger balances from a CDC tool: inserts, updates and deletes "
                       "(synthetic metadata).",
        "owner": OWNER,
        "source": {"system": "finance_ledger", "connector": "cdc", "location": f"landing/{DOMAIN}/finance_ledger/ledger_balance/",
                   "file_pattern": "ledger_balance_*.csv", "op_column": "op",
                   "op_values": {"insert": "I", "update": "U", "delete": "D"}, "sequence_column": "change_seq"},
        "group": "ledger", "tags": ["cdc"],
        "freshness_tier": "intraday", "load_mode": "incremental_file",
        "columns": [{"name": n, "source": h, "type": t, "required": r} for n, h, t, r in columns],
        "key": ["ledger_id"],
        "tests": {"generated": ["key_not_null", "required_not_null", "types_parse"]},
    }


def build() -> dict[Path, str]:
    """Canonical YAML per spec file, validated by the same Pydantic models as every spec."""
    out: dict[Path, str] = {}

    def add(system: str, data: dict[str, Any]) -> None:
        out[SPECS / system / f"{data['object']}.yaml"] = dump_object_spec(ObjectSpec.model_validate(data))

    for schema, tables in JDBC_TABLES.items():
        for table, (description, key, columns) in tables.items():
            add("erp_core", _jdbc_spec(schema, table, description, key, columns))
    for name, (description, key, columns) in EFT_FILES.items():
        add("bank_gateway", _eft_spec(name, description, key, columns))
    add("finance_ledger", _cdc_spec())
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
