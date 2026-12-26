---
title: Fee and payout rows may have no payment reference
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [psp_reference, journal_type]
source:
  title: "PRISM skill adyen-settlement. Adyen's page does not say this"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
Rows of type Fee and MerchantPayout do not belong to one payment. In PRISM's made-up sample files their Psp Reference is blank. Do not drop these rows, or the batch total will not match the payout. Do not make Psp Reference a required column.

To confirm: check this on a real file before you approve this note.
