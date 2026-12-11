# TOON quick reference (the subset agent-ready uses)

TOON (Token-Oriented Object Notation) is a compact, indentation-based encoding of the JSON data model. Uniform arrays of objects become tables: the keys are declared once in a header and each row holds only values. For tables like these it typically uses 30–60% fewer tokens than JSON.

## Tabular array

```
name[COUNT]{field1,field2,field3}:
  v1,v2,v3
  v1,v2,v3
```

- `COUNT` must equal the number of rows.
- Each row is indented with 2 spaces and its values are separated by commas.
- A single object can be written as a 1-row table, e.g. `meta{version,commit}:` followed by one row.

## Quoting a value with `"..."`

Quote a value only when it:
- contains `,` `:` `"` `\` `[` `]` `{` `}` or a newline
- has leading or trailing spaces, or starts with `-`
- is empty
- would otherwise read as a literal: `true`, `false`, `null` or a number

Inside quotes, escape `\"`, `\\` and `\n`.

## agent-ready conventions

- Lists inside a single cell use `|` (for symbols) or `;` (for files and examples). Neither is a delimiter in a comma table, so they never need quoting.
- `file:L-L` refs contain `:`, so the cell is quoted automatically when the script writes it. Hand-written cells must quote it too, e.g. `"src/a.ts:10-40"`. The parser accepts both quoted and unquoted forms; quoting is safest.
- Lines starting with `#` are comments.

## Example (JSON vs TOON)

JSON, about 70 tokens:
```json
{"topics":[{"id":"auth","summary":"Session login","entry":"src/auth.ts:12-88"},
           {"id":"jobs","summary":"Nightly cleanup","entry":"workers/clean.py:5-60"}]}
```
TOON, about 35 tokens:
```
topics[2]{id,summary,entry}:
  auth,Session login,"src/auth.ts:12-88"
  jobs,Nightly cleanup,"workers/clean.py:5-60"
```
