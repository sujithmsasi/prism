# Skill: data governance by layer and tier

What each table needs before it goes live. It covers design approvals, sign-offs, checks and alerts. People follow it when they plan a table, and so does an AI agent that helps them. All names in the examples are made up.

**Not built yet:** PRISM has no tier on a table and no approval levels like these. It does not stop a release when a point below is missing. The approvers of a PRISM request are set in PRISM on their own.

**Some points are open.** The source pages do not agree everywhere. Those points carry a mark like (Q1), and the questions are at the end. Do not choose an answer. Ask, or write `To Be Confirmed`.

## Areas and layers
| Area | Layers | What it is |
|---|---|---|
| Source | Source systems | Where the data comes from |
| Data domain | Data lake, base, master | A logical group of data, such as Customer or Finance and Accounting |
| Business domain | Data marts, operational data | Marts, tables and processes that a business area owns |

- Data moves from source to data lake, base and master. Marts in a business domain read from the masters.
- A mart belongs to a business domain, not to a data domain.
- Staging comes before the data lake and has no tier.
- PRISM writes the data lake as `datalake`.

## Kinds of master
| Kind | What it holds | Made-up example |
|---|---|---|
| Transactions master | Detailed records, one row for each event, product or change | Merchant payment master, one row for each payment |
| Component master | One subject, put together for a use | Merchant refund master, one row for each merchant and month |
| Enterprise master | The trusted view for the whole organisation | Enterprise merchant master, one row for each merchant |

- Component and enterprise masters both read from the transactions master.
- A component master is Silver. One that business users read directly can be marked Gold.
- For each master, always write what one row stands for.

## Tiers
| | Bronze | Silver | Gold |
|---|---|---|---|
| Name | Raw | Operational | Certified |
| Tables | Data lake and base | Transactions and component masters | Enterprise masters, and component masters marked Gold |
| In short | Raw data from the source systems | Data that is cleaned, enriched and checked | Trusted data that matches the business definitions |
| Used for insight on | Exploring data | Products and processes | The whole enterprise |
| Reliability for reports | 75% to 90% | 95% | 100% |
| Cost | Low | Medium | High |
| Number on the tier picture (Q1) | 03 | 02 | 01 |

**Bronze**
- Data stays in its first format. Few changes are made, or none. The aim is to keep the data and its lineage safe.
- Use it for a full history, for getting lost data back, for finding faults and for exploring.

**Silver**
- Data is cleaned, enriched, checked and made standard. For example, types are converted, missing values are handled and duplicates are removed.
- Tables are easy to use and are made for a known use. They follow business rules and quality standards.
- Use it as a reliable source for later tables, for daily reports, and as input to totals and machine learning.

**Gold**
- Data is in models that business users can follow. It is fast, easy to use and fit for the whole enterprise.
- Quality and governance steps are applied strictly.
- Use it for key performance indicators (KPIs), business metrics, advanced analytics, machine learning, executive dashboards and big decisions.

## What each tier needs
| | Bronze | Silver | Gold |
|---|---|---|---|
| Highest design approval | Domain data owner | Group manager | Vice president |
| Release sign-off | No (Q2) | Yes | Yes |
| Business sign-off | No | No (Q3) | Yes |
| Business glossary published | No | Yes (Q4) | Yes |
| Data governance on critical data elements (CDEs) | No | No (Q1) | Yes |
| Data quality checks | Yes | Yes | Yes |

## Owner of a domain
- Each data domain and each business domain has a **domain data owner**.
- When nobody is named, the data engineering manager is the owner.
- The owner delivers the layers, and follows the standards and the security policies.
- The owner also keeps the data quality good and handles requests for access.

## Rules for every change
1. The data model is approved before the build starts.
2. An exception to a standard is approved by the data engineering and data science group managers **before** the build starts.
3. A change to a live data model is told early to the people it affects. They may need help or more time, with a reason.
4. The analytics managers or leads who support the domain check the data and sign off before the production release.
5. Some changes need extra steps. It depends on the stage, the kind of change and the domain.

## What a master needs before release
| | Transactions master | Component master | Enterprise master |
|---|---|---|---|
| KPI definitions in the data catalogue | Not needed | Yes (Q5) | Yes |
| KPIs and metrics approved | Not needed | Yes (Q5) | Yes |
| Key columns signed off by | Data engineering manager, technical user | Data engineering and data science manager, business stakeholder | Data science manager, business executive |
| Table design approved by (Q6) | Domain owner, data architecture lead, data engineering group manager | Domain owner, data architecture lead, data engineering and data science group managers | Data architecture lead, data engineering and data science group managers, vice president or chief data officer |
| Business glossary in the data catalogue (Q4) | Not needed | Yes | Yes |
| Data dictionary in the data catalogue | Yes | Yes | Yes |
| Data quality controls | Yes, Silver | Yes, Silver or Gold | Yes, Gold |
| One-page data sheet for business users | Not needed | Silver: no. Gold: yes | Yes |
| Final release approved by (Q7) | Data engineering group manager | Data engineering and data science group managers | Data engineering and data science group managers, vice president or chief data officer |

For base tables and marts, the data architect or technical lead of the domain approves the data model (Q6, Q8).

## Order of approvals in the delivery flow
| Level | Bronze | Silver | Gold |
|---|---|---|---|
| 1 | Data engineering manager, as domain owner | Data architecture lead | Data architecture lead |
| 2 | | Data engineering manager | Data engineering manager |
| 3 | | Transactions: data engineering group manager. Component: data engineering and data science group managers | Data engineering and data science group managers |
| 4 | | | Vice president or chief data officer |
| Also needed | Data dictionary, data quality checks | Data dictionary, data quality checks | Data dictionary, business glossary, data quality checks, data governance checks |
| Sign-off | Data engineering | Data science | Business |

This order is from the delivery flow page. It is not the same as the approver list above (Q6).

## Data quality controls by tier
| Part | Bronze | Silver | Gold |
|---|---|---|---|
| Data governance | Data dictionary, lineage | Bronze, and control of code changes | Silver, and KPI governance and the business glossary (Q4) |
| Data integrity | Reference data checks | Bronze, and core business IDs | Silver, and complementary data (Q9) |
| Data profiling | Row counts, empty values, lowest and highest values | Bronze, and data format | Silver, and code level checks (Q9) |
| Data quality | Completeness, timeliness | Bronze, and accuracy, uniqueness and key metrics | Silver, and KPI values |
| Alerts when a job fails or is late | Data engineering management, DE/DOC (Q9) | Data and analytics management, DE/DOC, the mailing list of data users | Silver, and business management and executives, and data and analytics executives |

- **Core business IDs** are the main numbers of the business, such as the customer number or employee number.
- **Reference data checks** test that a code has a known value. For example, `CR` means credit.
- A job is late when it misses its agreed time (SLA).

### The four parts
| Part | What it covers |
|---|---|
| Data governance | KPI definitions, the steps to change them, lineage and the catalogue |
| Data integrity | Links between tables (primary and foreign keys), and codes against their reference values |
| Data profiling | Checks on the table as a whole, such as counts and the newest date. Source compared with target |
| Data quality | Checks on the values after the load, and checks that stop bad data before the load |

Watching the jobs, sending alerts and passing a problem up sit across all four parts.

## Words for data quality
| Word | The value is good when | Example of a problem |
|---|---|---|
| Completeness | It is filled when it is needed | The first name of a customer is missing |
| Validity | It is a valid value | The country code is XX |
| Consistency | It agrees with related data and business rules | A refund date is before the payment date |
| Uniqueness | It is there only once | A customer number is in the table twice |
| Accuracy, against another source | It matches a trusted source | An address does not match the post office list |
| Accuracy, against real life | It matches the real thing, event or transaction (Q10) | An address does not match the form the customer filled |
| Precision | It has enough detail | A price is stored in rupees without paise |
| Accessibility | People can get it when they need it | Contact details are in the source but not in the customer table |
| Timeliness | It is there on time | A master is loaded weekly, but it is needed daily |
| Clarity | Its meaning is clear | A status column holds free text, so nobody can count by it |
| Sufficiency | It makes sense without guessing | "Pending" is used for work in progress, and people take it as inactive |

## Rules for the agent
1. Find the kind of table first, then its tier. Ask when the kind is not clear.
2. List what is needed for that kind, and say what is still missing.
3. Name roles only. Never name a person as approver, owner or steward.
4. Never say that a table is approved, signed off or certified. People do that.
5. Suggest the checks of the tier. Say which ones PRISM can run, and which ones a person must do.
6. When the answer depends on an open question below, say so.

## Still to be confirmed
- **Q1.** If CDEs in a Silver table need governance. The tier page asks for it only for Gold, but a sample glossary sheet has Tier 1 CDEs in a component master. The numbers 01, 02 and 03 are tiers of tables. The tiers of a critical data element (CDE) are another thing, see `skills/business-glossary`
- **Q2.** If Bronze needs a sign-off. One page says no. The delivery flow asks for a data engineering sign-off. The general process asks for a sign-off before every production release
- **Q3.** If Silver needs the business. The tier page says no business sign-off, but a component master needs a business stakeholder for its key columns
- **Q4.** If Silver needs the glossary. The tier page says yes for all of Silver. The release page says yes for a component master and not for a transactions master. The quality page and the delivery flow list it only for Gold
- **Q5.** If KPI rules apply to a Silver component master. The release page says yes. The quality page lists KPI governance only for Gold
- **Q6.** Who approves a design. Four points differ:
  - Base: the data architect or technical lead on one page, the domain data owner or data engineering manager on others
  - Transactions master: both group managers on one page, only the data engineering group manager on two others
  - Both Silver masters: the domain owner on the release page, the data engineering manager in the delivery flow
  - Enterprise master: the delivery flow adds the data engineering manager. The release page does not, and it does not name the domain owner
- **Q7.** Who approves a component master marked Gold. The delivery flow asks for the vice president for all of Gold. The release page stops at the group managers
- **Q8.** Which tier a mart has, and what it needs
- **Q9.** What complementary data, code level checks and DE/DOC mean. DE is data engineering. DE/DOC is there twice for Silver and for Gold, so one may stand for another team
- **Q10.** The meaning of accuracy against real life. The source text says "does not reflect", which looks like a typing mistake
- **Q11.** How reliability is measured, and what happens when a table is below its number
