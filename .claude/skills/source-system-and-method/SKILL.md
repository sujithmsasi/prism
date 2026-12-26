---
name: source-system-and-method
description: Use when naming, adding or reviewing a source system or an object's source block. A source system is the business system; JDBC, files, CDC, Kafka and Salesforce are ingestion methods.
---
# Source system = business system; the method is separate

Decisions: D57, D104. Code: `prism/core/system_methods.py`, `prism/core/source_types.py`.

## Rule
- A **source system** is the business system the data comes from: `aps`, `fin`, `adyen`, `bank_gateway`.
- An **ingestion method** is how it is read: `file_csv`, `jdbc`, `cdc` (with `cdc_tool`: Qlik or AWS DMS), `kafka`, `salesforce`.
- A system lists its `methods`; each object names the method it uses. One system can deliver data several ways.
- Navigation groups domain > source system > object, never by method.

## Do
- Ask for the system name and the method as two separate fields.
- Add a second method to an existing system instead of creating a second system.
- Keep connection URLs out of specs: a method holds `connection_ref` (an env var such as `PRISM_APS_URL`).

## Do not
- Name a system after a method or a transport. Names made only of method words (`jdbc_extract`, `cdc_feed`) are
  refused by `method_only_name` in `prism/core/spec.py`; a name like `eft_files` passes that check but still breaks
  the rule.
- Put the method in the table name in place of the system.
- Give one system two CDC tools at once (not supported yet, see D104 "Revisit if").

## Review questions
- Does every new system name describe a business system?
- Does every new object say which of its system's methods it uses?
