---
title: One row is one entry, not one payment
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [journal_type, psp_reference]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
Each line of the report is one journal entry. One payment can have many entries: the settlement, a refund, a chargeback. Fees, deposit corrections, invoice deductions and payouts are entries too.

So do not count rows to count payments, and do not expect one row for each payment reference.
