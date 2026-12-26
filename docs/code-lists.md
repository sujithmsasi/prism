# Code lists

Decision: D218. Code: `prism/core/code_lists.py`, `prism/core/xlsx.py`, `web/src/pages/CodeListsPage.tsx` and
`web/src/components/CodeColumns.tsx`.

Each source system has its own codes. One sends `R` for a refund, another sends `09`. A code list says once, for the whole
domain, what these codes mean. Then all models use the same words.

## Make a list
1. Open **Code lists** in the side menu. Write a name, such as Transaction type, and press **Make the list**.
2. Write each standard value and its meaning. Add a source system, and write its codes with a comma between them.
3. Press **Save draft**. PRISM shows what changes, and which models use the list.
4. Press **Publish**. Models use only the published list.

```yaml
domain: finance_accounting
list: transaction_type
description: The kinds of a payment transaction
values:
  - value: refund
    meaning: Money goes back to the customer
    codes:
      aps: [R, RF]
      fin: ['09']
```

## Read it from an Excel file
Choose the file on the page of the list. The rows go into the form, in the place of the rows that were there. Nothing is saved
until you press **Save draft**. PRISM reads the first sheet, with one row for each code:

| Standard value | Meaning | Source system | Source code |
|---|---|---|---|
| refund | Money goes back to the customer | aps | R |
| refund | | aps | RF |
| refund | | fin | 09 |

- The meaning is needed only one time for each value.
- In Excel, set the code column to **Text**. If not, Excel makes 1 out of 01, and a number out of a date.
- **Download as Excel** gives a list in this form. So it is also a good start for a new one.

## Use it in a model
In the step **Review and publish**, choose a list at **Columns from code lists**. Then choose the column with the source code,
the source system, and a name for the new column. It gets the standard value, or its meaning in words.

```yaml
codes:
  - {column: kind, list: transaction_type, system: aps, from_column: txn_type}
```

The column can also be a part of the key, or of a link to another model. In a key, two unknown codes are both blank. So two rows
can get the same key, and then the run stops.

## What a run does
- PRISM joins the rows to the list. It never writes a long `CASE`, because that is slow.
- A run reads each list one time. A list that is published during a run counts from the next run.
- Codes are compared as texts, without the spaces around them. `R` and `r` are two different codes.
- **A code that is not in the list** gives a blank value. The run passes with a warning, for example: "3 rows have a code that
  is not in the list transaction_type for aps, so kind is blank there: X (2), Y (1)".
- A blank source code gives a blank value and no warning.

## Change a list
A new version of a list is a change in the logic of each model that uses it. Run these models after the publish.
- A table that builds all rows gets the new values with the next run.
- A table with history corrects its latest versions, or starts new versions. This is its setting **When the logic changes**.
- A table that builds only changed rows needs **Check changed rows** again. Until then it builds all rows.
- Rows that a run does not build keep their old value. This is so for a merge that reads only new rows.

## Limits
- A list can have up to 2,000 codes. Load a larger one as a table, and join to it in the model.
- One column uses the codes of one source system.
- A model with such a column in its key cannot build only its changed rows.
- A live mart does not warn about unknown codes in the models behind it. Their own runs do.
- Deleting a list is refused while a model uses it. A list that is a file in the repository is removed with a pull request.
- In AWS, publish waits for a LUMEN release that names `spec_field:model_history`, as for history and links.
- A job in AWS has the values of the list in its SQL. When the list changes, publish each model that uses it to the domain
  repository again. The page of the model says so.
