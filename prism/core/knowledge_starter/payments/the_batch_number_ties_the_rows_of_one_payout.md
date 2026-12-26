---
title: The batch number ties the rows of one payout
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [batch_number]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
Batch Number is a whole number: the sequence number of the settlement. Each entry carries the number of its settlement batch, and the text of a payout entry names the batch too. The file of a closed batch is named settlement_detail_report_batch_ with the batch number.

Use the batch number, with the merchant account, to group the entries that belong to one payout.
