# Skill: Adyen Settlement details report

Use when a spec's `source.system` is `adyen` and the file matches `settlement_detail_report_batch_*`.
Reference: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report

## Facts about the report
- One row per journal entry; one transaction can have several entries.
- Standard columns, in default order: Company Account, Merchant Account, Psp Reference, Merchant Reference, Payment Method, Creation Date, TimeZone, Type, Modification Reference, Gross Currency, Gross Debit (GC), Gross Credit (GC), Exchange Rate, Net Currency, Net Debit (NC), Net Credit (NC), Commission (NC), Markup (NC), Scheme Fees (NC), Interchange (NC), Payment Method Variant, Modification Merchant Reference, Batch Number. Reserved columns may follow.
- Accounts can add columns, so always compare the delivered header with the spec.
- Journal types include Settled, Refunded, Chargeback, Fee, MerchantPayout, SecondChargeback, ChargebackReversed, RefundedReversed, DepositCorrection, InvoiceDeduction, MatchedStatement, ManualCorrected and MiscCosts.
- Fee and MerchantPayout rows have no Psp Reference; for MerchantPayout, the payout reference is in Modification Reference.

## Drafting guidance
- Amounts: `decimal(18,2)`. Exchange Rate: `decimal(18,8)`. Batch Number: `int`.
- Suggested key: merchant_account, batch_number, journal_type, psp_reference, modification_reference. Confirm uniqueness on the sample.
- History: `scd1` with exact-duplicate skipping; entries do not change after a batch closes.
- Suggest the business test `batch_balances_to_payout` and mark it as "to confirm": per batch, net credits minus net debits of all non-payout entries should equal the MerchantPayout net debit.
