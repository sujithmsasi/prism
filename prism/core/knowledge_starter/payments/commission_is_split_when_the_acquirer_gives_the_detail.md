---
title: Commission is split when the acquirer gives the detail
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [commission, markup, scheme_fees, interchange]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
Commission is what the acquirer keeps: the gross amount minus the net amount. When the acquirer gives the detail, the commission is split over Markup, Scheme Fees and Interchange. The Commission column is then empty. When it does not, Commission holds the total and the three other columns are empty.

For the total cost of a row, add all four columns and read an empty cell as zero.
