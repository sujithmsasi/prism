# Skill: business glossary and data dictionary

The rules for business terms, critical data elements (CDEs) and the sheet that goes to the data catalogue, such as Collibra. People follow them when they write a term, and so does an AI agent that drafts one. All names and values in the examples are made up.

PRISM has a Glossary page (D195). It holds the rules of each column and the terms, the agent drafts what is missing, and it writes the Excel sheet. It has no approval step. The data catalogue holds the approved terms, and a term in PRISM is a draft for it.

## Glossary and dictionary
| | Business glossary | Data dictionary |
|---|---|---|
| Is about | What a business word means | Where the data sits |
| Holds | Terms, definitions, owners | Tables, columns, types, how tables join |
| Is for | Business users, data owners, stewards, data governance | Engineers, architects, analysts |
| Example | What "Settlement Date" means | The table and column that hold it |

One business idea has one term and one approved definition. Many columns can point to the same term.

## What a term has
| Part | Needed? |
|---|---|
| Name, definition | Always |
| Owner or steward | Always |
| Data classification | Always |
| CDE mark, yes or no | Always |
| Taxonomy, which is its place in the glossary (domain, subject area, category) | Always |
| Calculation rules | For some terms, see below |
| Example, synonyms, links | When they help |

A draft can say `To Be Confirmed` for a part that is not known. A term is complete when no needed part says that.

**Calculation rules are a must** when the term is any of these:
- a CDE
- used in an enterprise master table
- used in a data mart

Calculation rules say the formula, the source columns, the filters, what is left out, and any business condition. When the value is only copied, say so and name the source column.

## Names of terms
| # | Rule | Not this | This |
|---|---|---|---|
| 1 | Use a clear name that a business user understands | `stl_dt` | Settlement Date |
| 2 | Do not use acronyms. Keep a well-known one as a synonym | PSP Reference | Payment Service Provider Reference |
| 3 | Start each main word with a capital letter. "and" and "or" can stay small. No camelCase | settlement batch Amount | Settlement Batch Amount |
| 4 | Look for the same or a similar term first. Use it again, or add the new name as a synonym | Merchant No, Merchant # | Merchant Number |
| 5 | Do not use symbols or extra spaces. Write the word | Fee % | Fee Percentage |
| 6 | Keep it short. Put the detail in the definition | Yes/No flag if a payment was ever charged back | Chargeback Indicator |
| 7 | End with a standard last word, from the list below | Refund Flag | Refund Indicator |
| 8 | Do not shorten words, even common ones. Keep the short form as a synonym | Capture Eff Date | Capture Effective Date |
| 9 | Say which one, when a word can mean different things in different domains | Account Type | Merchant Account Type |

### Standard last words
| Kind of value | Last word | Example |
|---|---|---|
| Identifier, num | Number | Merchant Number |
| Yes or no, flag | Indicator | Refund Indicator |
| Desc | Description | Payment Method Description |
| Pct | Percentage | Fee Percentage |
| Amt | Amount | Settlement Amount |
| Dt | Date | Settlement Date |

## Critical data elements (CDEs)
A CDE is the smallest piece of data that matters most to the business. Wrong values in it do real harm. The business units usually name the CDEs, with help from data and analytics. An **enterprise CDE** matters to more than one business unit.

### The test
A column used in an enterprise key report is a CDE. Any other column is a CDE when one of these is true:
1. A wrong value in a report can bring a fine or another action by a regulator, or put operations at risk. The same holds for data needed for an ISO standard.
2. Executive leaders decide from it, or measure performance with it.
3. It has personal or sensitive information, such as a social security number or a driving licence number.
4. Daily work needs it, and a wrong value may cause delays. People who know the subject judge this, and the business process owner approves it.

Once a year the CDEs are looked at again: set the criteria, put the data elements in order of importance, and write down the order.

PRISM can check point 3 by itself. It also sees signs for the others: keys, amounts in totals, how many models use a column, and business tests. A person decides.

### The three tiers
| Tier | Used by | Owner |
|---|---|---|
| Tier 1 | All business units, or it is sensitive data | The chief data officer (CDO) |
| Tier 2 | More than one business unit, but not all | The group managers of those units. One CDE can have more than one owner |
| Tier 3 | One business unit | The domain. The business steward usually decides |

- These tiers are for data elements. Bronze, Silver and Gold are tiers of tables. They are not the same.
- Made-up examples of Tier 1 that all units use: customer number, membership number, product code, region.
- Tier 1 for sensitive data: bank account and card numbers, medical information, gender identity, biometric data (DNA, fingerprint, signature), passport number, passwords and PINs, and social security, tax, driving licence and national provider numbers.
- PRISM suggests Tier 1 only for sensitive data. It cannot see which units use a column, so it leaves the other levels open.

### Care of a CDE
- These changes need approval first, as people use the data: name, definition, owner or steward, CDE mark, calculation rules and classification.
- The CDO, or the people the CDO names, review a change to an enterprise CDE.
- Each month the data governance manager reports the changed terms to domain owners, report owners and the people who prepare reports.
- The data catalogue is the only source for approved terms, and the approval happens there.

## Rules that a column passes on
| The column in the model | What it gets |
|---|---|
| Has the same value, also with a new name or type | Everything: description, classification, CDE mark, level and term |
| Is worked out from other columns | The highest classification of its inputs. It needs its own description, term and calculation |

- Set the rules once, on the datalake column, when the data is first loaded.
- The classification of a datalake column is the label in its spec. It also decides what the AI sees.
- What a person writes is never replaced. PRISM asks for a new look when the column is made in a new way later.

## The catalogue sheet
One row for each column of a master or mart table. The headings stay in this order. Their exact text is a setting, so it can match the sheet in use.

| | Heading | What to write | Who or what fills it |
|---|---|---|---|
| A | S.No | 1, 2, 3 | PRISM |
| B | Source | The platform that holds the table | Setting |
| C | Master Layer | The kind of master or mart | Person, once for each table |
| D | Schema Name | The schema of the table | PRISM |
| E | Table Name | The table | PRISM |
| F | Column Name | The column | PRISM |
| G | Column Description | What this column holds, with example values when they help | Agent drafts |
| H | Business Term | The term name. Needed only for a CDE | Agent drafts |
| I | Business Term Description | The definition of the term | Agent drafts |
| J | CDE (Critical Data Element) | TRUE or FALSE | Agent suggests, data governance decides |
| K | Criticality Level | Tier 1, Tier 2 or Tier 3. None when it is not a CDE | Data governance decides |
| L | Column Calculation (if applicable) | The calculation rules | PRISM, from lineage |
| M | Data Owner | A role or a person | Person |
| N | Technical Stewards (Data Engineering) | A role or a person | Person |
| O | Business Stewards | A role or a person | Person |
| P | Assigned Data Science Lead | A role or a person | Person |

- The column description is about this column. The term description is about the business idea. Do not copy one into the other.
- Example values must be made up, or codes that are not secret. Never write a real card, account or customer value.
- The sheet has no place for synonyms, classification, links or taxonomy. PRISM keeps them with the term.

### Example rows
| Column Name | Column Description | Business Term | Business Term Description | CDE | Level | Column Calculation |
|---|---|---|---|---|---|---|
| `total_signed_amount` | Total of all payments less refunds for one merchant | Merchant Net Payment Amount | The money a merchant took in payments, after refunds are taken away | TRUE | To Be Confirmed | Sum of `amount`. A refund counts as minus |
| `last_transaction_ts` | Time of the newest payment of the merchant | | | FALSE | None | Latest `transaction_ts` |

## Who does what
1. Data governance sends the sheet to the domain owner.
2. The domain owner fills in the terms, definitions and owners. PRISM drafts them, and the domain owner corrects them.
3. Data governance uploads the sheet to the catalogue.
4. Data governance decides which terms are CDEs, and makes sure each term has one definition.
5. The domain owner reviews the terms, synonyms and taxonomy.
6. Data governance and the domain owner complete the CDEs together, by the organisation's standard for them.
7. Data governance builds the data quality rules and dashboards.
8. The domain owner watches the data quality and gets problems fixed.
9. Both certify the table when its terms, owners and data quality are in order.

PRISM helps with step 2 on its Glossary page, and its data tests can help with step 7. It never uploads to the catalogue and never certifies a table.

## Rules for the agent
1. Check the name against all nine rules. Say which rule it breaks, in one short line.
2. Give one corrected name, not a list.
3. Look for a term with the same meaning. Use it again when there is one.
4. Write a short definition in business words. Do not repeat the name as the definition.
5. Say if calculation rules are a must, and why.
6. **Never make up** an owner, a classification, a taxonomy, a source column, a calculation or a criticality level. Write `To Be Confirmed`.
7. Mark a CDE as a suggestion and give the reason. A person decides.
8. Return the term in the form below.

## Form for one term
```markdown
# Business Term: <name>

## Definition
<one or two sentences in business words>

## Descriptive Example
<how the term is used>

## Synonyms
- <other name>

## Owner or Steward
- Owner: To Be Confirmed
- Steward: To Be Confirmed

## References or Links
- <name and link>

## Data Classification
To Be Confirmed

## Critical Data Element
<Yes or No, with the reason. Suggestion only>

## Calculation Rules
<formula, source columns, filters, what is left out>

## Taxonomy
<domain, subject area, category>
```

### A filled example
```markdown
# Business Term: Chargeback Fee Amount

## Definition
The money the payment provider charges a merchant when a customer disputes a payment.

## Descriptive Example
A customer disputes a payment of 500. The provider charges a fee of 20. The Chargeback Fee Amount is 20.

## Synonyms
- Dispute Fee

## Owner or Steward
- Owner: To Be Confirmed
- Steward: To Be Confirmed

## References or Links
- Chargeback standard: To Be Confirmed

## Data Classification
To Be Confirmed

## Critical Data Element
Yes. It is used in the merchant payout. Suggestion only

## Calculation Rules
Copied from `chargeback_fee`. Rows with no dispute are left out.

## Taxonomy
Finance and Accounting > Merchant Settlement > Chargebacks
```

## Checklist before a term is sent
- [ ] The name is clear, short and exact enough for its domain
- [ ] No acronym, short form, symbol or camelCase in the name
- [ ] Main words start with a capital letter, and the last word is a standard one
- [ ] The definition is complete, and extra detail is there and not in the name
- [ ] Existing terms were checked, and other names are kept as synonyms
- [ ] Owner or steward, classification and taxonomy are filled, or say `To Be Confirmed`
- [ ] Links are there when they help
- [ ] The CDE choice was looked at
- [ ] Calculation rules are there for a CDE and for every column of an enterprise master or a mart

## Still to be confirmed
- The needed parts. This guide uses the stricter list. A lighter list needs only a name and a definition
- Who approves a change to a Tier 2 CDE. The business units own it, but the CDO reviews every CDE that more than one unit uses
- If more than one owner of a Tier 2 CDE must all agree
- The allowed values of Master Layer
- The full list of classification levels. The known ones are in the data classification guide (`skills/data-classification`)
- If a column that is not a CDE should also get a business term
- If a transactions master needs a glossary. The data governance guide has this as question Q4
