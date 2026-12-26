---
title: The modification reference of a payout holds the payout reference
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [modification_reference, journal_type]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
For Settled, Refunded and Chargeback entries, Modification Reference is the reference of that change to the payment. For a MerchantPayout entry it is a text with the account code, the batch number and the payout reference.

To match a payout with the bank statement, read the payout reference from this text.
