---
title: Debit and credit are in separate columns
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [gross_debit, gross_credit, net_debit, net_credit]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
The report has a debit column and a credit column, for the gross amount and for the net amount. The column says the direction of the amount.

To get one signed amount, take credit minus debit, and read an empty cell as zero.
