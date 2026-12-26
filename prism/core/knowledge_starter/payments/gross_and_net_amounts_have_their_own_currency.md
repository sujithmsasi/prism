---
title: Gross and net amounts have their own currency
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [gross_currency, net_currency]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
The gross amount is the amount of the payment request, in the gross currency (GC). The net amount is what goes to or comes from the batch that is paid out, in the net currency (NC). The two currencies can differ.

Never add a gross amount to a net amount, and never add amounts of two currencies.
