# Skill: data classification

How sensitive each kind of data is. People use it to label columns and files, and so does an AI agent that suggests a label. A person confirms every label.

## Levels
| Level | Meaning |
|---|---|
| Sensitive Regulated Data (SRD) | The highest level |
| Confidential | The middle level |
| Internal | The lowest level in the table below |
| A fourth level (Q1) | Data that should do no harm to the organisation if it gets out. Its name is not known |

## Level of each kind of data
| # | Kind of data | Level |
|---|---|---|
| 1 | Bank account number, or other financial account number | SRD |
| 2 | Credit or debit card number | SRD |
| 3 | Health: biometric identifiers, such as a fingerprint | SRD |
| 4 | Health: diagnosis and treatment | SRD |
| 5 | Passport number | SRD |
| 6 | Passwords, passphrases, PINs, security codes, access codes | SRD |
| 7 | Social security number, social insurance number | SRD |
| 8 | State identity card number, such as a driving licence or state ID | SRD |
| 9 | Date of birth, age | Confidential |
| 10 | Geolocation, which is where a person or thing is | Confidential |
| 11 | Financial: credit score | Confidential |
| 12 | Financial: salary or income | Confidential |
| 13 | Financial: net worth | Confidential |
| 14 | Financial: debt to income ratio | Confidential |
| 15 | Financial: account balances | Confidential |
| 16 | Health benefit insurance account number | Confidential |
| 17 | Insurance policy number | Confidential |
| 18 | Insurance: appraisal information | Internal |
| 19 | Contact: mobile number | Internal |
| 20 | Contact: email address | Internal |
| 21 | Contact: emergency contact | Internal |
| 22 | Contact: home postal address | Internal |
| 23 | Contact: home phone number | Internal |
| 24 | Contact: name | Internal |
| 25 | Contact: work address | Internal |
| 26 | Contact: work phone number | Internal |
| 27 | Vehicle identifiers and serial numbers | Internal |
| 28 | Vehicle licence plate number | Internal |
| 29 | Veteran status | Internal |
| 30 | Personal number record (PNR) (Q2) | Internal |
| 31 | Loyalty number, such as a frequent flyer number | Internal |
| 32 | Member number | Internal |
| 33 | Known traveller number, trusted traveller programme number | Internal |

## Rules
1. **The highest level wins.** A file with data of different levels takes the highest one. One SRD column makes the whole file SRD.
2. Use the same rule for a table, an extract or a report made from many columns (Q3).
3. When a kind of data is not in the table, do not guess. Write `To Be Confirmed` and ask the domain data owner.
4. Internal does not mean free to share. Names, emails, phone numbers and addresses are personal data.
5. A label never makes a real value fit for an example, a test or a document. Use made-up values.

## What PRISM does today
PRISM has its own four levels: public, internal, confidential and restricted. They decide what the AI model sees (D154, Settings > Sensitive data). The table above is **not in PRISM yet**.

| PRISM level | What the AI model gets |
|---|---|
| public, internal | The real value |
| confidential | Only the shape: `AB-12` is sent as `XX-99` |
| restricted | `[hidden]` |

PRISM finds a sensitive column from its label, its name or its values. A column that it does not find counts as internal, so the AI model gets the real value.

### Where the two differ
| Kind of data | In the table | In PRISM today |
|---|---|---|
| Name, email, phone and address columns | Internal | Confidential, so masked. PRISM is stricter |
| Numbers 27 to 33 of the table, such as member number and vehicle plate | Internal | Confidential, so masked. PRISM is stricter |
| Health insurance account number | Confidential | Confidential, or restricted when the name has `account_number` |
| Gender identity, tax number, national provider identifier, DNA, a person's signature | SRD, from the Tier 1 list (Q6) | Restricted, so hidden |
| Appraisal information | Internal | Not found by name, so the AI model gets the real value |
| Columns with only a general name, such as `name`, `balance`, `treatment`, `gender` or `signature` | Internal, Confidential, SRD | Not found by name, as ordinary columns use these words too |

PRISM finds the other kinds of data in the table by their usual column names (D194).

### Before the table goes into PRISM
- **Do not copy the levels as they are.** PRISM sends internal values to the AI model as they are. With a plain copy, names, emails, phones and addresses would no longer be masked.
- The level of a column and what the AI model may see are two choices. Internal personal data can be Internal and still be masked.
- The level of a whole domain in PRISM can only be one of PRISM's own four words. That needs a code change.
- PRISM cannot know every column name. Set the label by hand on a sensitive column that it does not find.

## Rules for the agent
1. Suggest a label only from the table, and say the number of the row.
2. Never lower a label that a person has set.
3. When two rows fit, take the higher level.
4. Never show a real value to explain a label.

## Still to be confirmed
- **Q1.** The levels and their meaning. The text above the table was cut off. Only the end of the last sentence is known. A glossary form uses other words: Public, Internal, Confidential and Restricted. So the fourth level may be Public, and SRD may be the same as Restricted
- **Q2.** PNR is written as "personal number record". In travel it often means "passenger name record", which is a booking
- **Q3.** If the highest level rule is also meant for tables and reports. The source names only files
- **Q4.** What each level needs. For example, who may see it, how it is encrypted, shared and kept
- **Q5.** If data with an SRD or Confidential label may go to an AI model at all, even when masked
- **Q6.** If the kinds that only the Tier 1 list of critical data elements names are also SRD in the table: gender identity, tax number, national provider identifier, DNA and signature. That list calls its group "sensitive restricted data or sensitive personal data"
- **Q7.** What SRD stands for. The table says Sensitive Regulated Data and the Tier 1 list says Sensitive Restricted Data. PRISM treats them as the same level
