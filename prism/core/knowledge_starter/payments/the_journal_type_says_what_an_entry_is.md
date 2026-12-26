---
title: The journal type says what an entry is
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [journal_type]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
The column Type holds the journal type of the entry. Settled is a credit for a payment that was sent for settlement. Refunded, Chargeback, Fee and MerchantPayout are debits.

A model that adds up amounts must treat each type in its own way. Other types can be in a file, so list the types of a real file before you write the rules.
