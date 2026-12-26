---
title: The creation date is in the time zone of the account
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [creation_date, time_zone]
source:
  title: "Adyen documentation: Settlement details report"
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: 2026-12-26
---
Creation Date is the time the payment was made, written as a local time. The column TimeZone says which time zone it is, and it follows the setting of the account.

Read the time with its TimeZone column before you store it as UTC. A time read as UTC by mistake is wrong by hours, and no check fails.
