# The repository glossary and data dictionary

Every warehouse repository keeps one glossary, `docs/glossary.json`, and one Gold-layer data dictionary, `docs/data-dictionary.json`. The glossary explains what the warehouse contains and what its names mean: layers, sources, business terms, codes, measures, every L2 and L3 object, and the names that mislead. The data dictionary describes every L3P and L3R output model, column by column. Both describe **what the SQL does now**, not what it was meant to do.

Both are JSON, validated by JSON Schemas, with a stable `id` on every record. That keeps them readable by programs: an MCP server can serve them as resources, an agent can fetch one record instead of the whole file, CI can validate them, and the bus matrix, catalogues and Markdown pages can be generated from them. People read them through `scripts/docs_tool.py render`, or in any editor, which validates them through their `$schema`.

They are only useful if they are current. **A change isn't done until the glossary and the data dictionary match it**, and that includes every commit. The templates are in `assets/templates/docs/`.

## Contents

1. Files and schemas
2. Glossary structure
3. Data dictionary structure
4. Ids and references
5. Read before you work
6. Update with every change
7. Before every commit
8. Writing entries
9. Serving them to agents (MCP)
10. Full reviews
11. Manifest

## 1. Files and schemas

| File | Holds | Schema |
| --- | --- | --- |
| `docs/glossary.json` | The repository glossary | `docs/schemas/glossary.schema.json` |
| `docs/data-dictionary.json` | Every L3P/L3R output model and column | `docs/schemas/data-dictionary.schema.json` |
| `docs/manifest.md` | Every model and its direct lineage | (Markdown table) |

Each JSON file starts with `"$schema"`, `"kind"` (`glossary` or `data_dictionary`) and `"format_version": 1`. Copy `docs/schemas/` with the templates, so editors and CI validate against the same schema that the repository pins. The schemas reject unknown keys: a typo fails validation instead of silently disappearing.

`scripts/docs_tool.py` (Python standard library only) works on both files:

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/docs_tool.py" check  <repo>            # schema, ids, references, coverage of definitions/
python3 "${CLAUDE_SKILL_DIR}/scripts/docs_tool.py" get    <repo> <id>       # one record as JSON
python3 "${CLAUDE_SKILL_DIR}/scripts/docs_tool.py" render <repo> --doc glossary         # Markdown for people
python3 "${CLAUDE_SKILL_DIR}/scripts/docs_tool.py" render <repo> --doc data-dictionary
```

`check` fails (exit 1) when a file doesn't parse or doesn't match its schema, when an id is duplicated, when a dictionary column points to a term or code list the glossary lacks, when an L2/L3 model in `definitions/` is missing from the glossary's `objects` (or an L3 model from the dictionary), when an entry names a model that no longer exists, or when a type or materialization disagrees with the model's config. Leftover template placeholders (`<...>`) are warnings, and errors with `--strict`. `--json` gives a machine-readable result.

Never write a Markdown copy of either file into the repository: a second copy drifts. Render it when someone needs a page.

## 2. Glossary structure

| Key | Holds |
| --- | --- |
| `target`, `last_full_review` | The BigQuery project and location; the date and branch of the last full review |
| `layers` | The layer table |
| `schemas` | Every L2 schema with its business unit (or `shared`), every L3 schema with its reader (`program` or `people`) and target system or audience |
| `sources` | Every source: L1 schema, what the system is, its main data, load cadence |
| `naming` | Table prefixes, column suffixes and prefixes, naming rules, the key strategy and formula, sentinel values, and any local `deviations` from the conventions |
| `terms` | One record per business term: the term, its language, the English word used in column names, the business unit, definition, synonyms, where it's used |
| `code_lists` | Every code list the SQL decodes or relies on (status codes, type codes, option sets): source field, decoded column, the models that decode it, the fallback, every value |
| `hardcoded_ids` | Hardcoded ids worth knowing, normally the constants in `includes/constants.js` |
| `calendar` | `flags` (calendar flags and how they're computed), `rules` (fiscal calendars, period pickers), `cutoffs` (data-release cut-offs) |
| `measures` | Every measure column: meaning, source field, unit, sign, and the models it appears in |
| `objects` | One record per L2, L3P and L3R model: layer, type (view/table/incremental/operations), grain, description; for L3P, the `fixed_fields` the target imposes |
| `pitfalls` | Every place where the SQL does something other than its name suggests |

Every key is required, even when its list is empty, so people and agents always know where to look. A repository can't add top-level keys (the schema forbids them). Propose a schema change instead, and bump `format_version` when it isn't backwards compatible.

## 3. Data dictionary structure

`models` holds one record per L3P and L3R model:

| Key | Holds |
| --- | --- |
| `id`, `layer`, `schema`, `name`, `materialization` | Identity, matching the model's config |
| `purpose`, `grain`, `scope` | What it's for, exactly what one row is, and the rows filtered in or out at this layer |
| `reader` | `kind` (`program` or `people`) and the target system or audience |
| `primary_key` | The columns of its `uniqueKey` assertion |
| `columns` | One record per output column, in output order |

A column has `name`, `type` (the BigQuery type) and `description`, and as applicable: `nullable` (`false` only when an assertion or the SQL guarantees it), `synonyms`, `terms` (glossary term ids), `code_list` (glossary code-list id), `allowed_values` (the complete set), `examples` (verified, non-sensitive), `constraints` (for example the model's `rowConditions`), `fixed_name` (L3P names a target imposes) and `source` (the `schema.model.column` it comes from).

Keep it aligned with the models' Dataform descriptions and column metadata. When a model sets `columns: {...}` in its config, the dictionary text and the config text say the same thing.

## 4. Ids and references

| Record | Id |
| --- | --- |
| Glossary `objects`, dictionary `models` | `{schema}.{name}`, e.g. `l2_sales.fct_invoice` |
| Dictionary column | `{schema}.{name}.{column}` (derived, not stored), e.g. `l3r_sales.fct_invoice.gross_amt` |
| `measures` | `{business_unit}.{column}`, e.g. `sales.gross_amt` |
| `schemas` | The dataset name, e.g. `l3p_webapp` |
| `sources` | The source's short name, as in `l1_{id}`, e.g. `erp` |
| `terms` | The English word in snake_case, e.g. `customer` |
| `code_lists`, `hardcoded_ids`, calendar records, `pitfalls`, sentinels | A snake_case name, e.g. `invoice_document_type`, `excluded_customer_nums`, `cy_fl` |

References inside the files use the same ids: `used_in`, `decoded_in`, `models` and `source_field` take `schema.model` or `schema.model.column`, and dictionary columns name glossary `terms` and `code_list` by id. Ids are stable: renaming a model renames its id in the same change, and every reference to it.

## 5. Read before you work

Before naming, modeling or reviewing, read the keys the task touches. `docs_tool.py get <id>` or `jq` fetch one record when the file is large:

- Naming a column: `terms` holds the English word for each source term. Reuse it; don't invent a synonym.
- Decoding a code or a status: `code_lists`. If the code list isn't there and the data doesn't settle it, ask.
- Adding a measure: `measures`, for the same measure computed elsewhere and its sign and unit conventions.
- Placing a model: `schemas` and `objects`, for the business unit that owns the process and for models that already exist.
- Changing an L3 model: its dictionary record, for the columns a program or a report relies on.
- Reviewing: `pitfalls`, for traps that already exist.

```bash
jq '.terms[] | select(.term == "Kunde")' docs/glossary.json
jq '.code_lists[] | select(.id == "invoice_document_type").values' docs/glossary.json
jq -r '.models[] | .id as $m | .columns[] | "\($m).\(.name)\t\(.type)"' docs/data-dictionary.json
```

When the documents and the SQL disagree, the SQL is the truth: fix the documents in the same change. If you can't tell which one is wrong, ask.

## 6. Update with every change

Update the documents in the same change as the code, not in a later clean-up:

| Change | Glossary | Data dictionary |
| --- | --- | --- |
| A source or declaration is added, renamed or removed | `sources` | |
| An L2 schema or business unit, or an L3 schema, target or audience, is added or changed | `schemas`, `objects` | `reader` of its models |
| A model is added, renamed, removed, or changes type, grain or purpose | `objects` | L3: its record in `models` |
| An L3 column is added, renamed, removed, or changes type, meaning or constraints | | its `columns` record |
| A column is added or renamed using a business term that isn't in `terms` yet | `terms` | the column's `terms` |
| A measure is added, or its meaning, unit or sign changes | `measures` | L3 columns that expose it |
| A code mapping (`case` on codes), a status rule or an enumeration is added or changed | `code_lists` | `code_list` / `allowed_values` of L3 columns |
| A hardcoded id is added to `includes/constants.js` | `hardcoded_ids` | |
| A calendar flag, fiscal rule or release cut-off is added or changed | `calendar` | `scope` of affected L3 models |
| A naming convention or a sentinel kind changes | `naming` | |
| You find a misleading name or surprising behaviour | `pitfalls` | |
| A pitfall gets fixed | Remove it from `pitfalls` | |
| An L3P field name imposed by a target changes | `objects[].fixed_fields` (and the "do not rename" list in CLAUDE.md) | `fixed_name` columns |
| Something is removed | Delete its records and every reference to them. A stale entry is worse than a missing one | Same |

Pure refactors, formatting, comments and test-only changes usually need no update. Decide that deliberately; don't assume it.

## 7. Before every commit

Run this for every commit that touches `definitions/` or `includes/`:

1. List the changed files: `git diff --cached --name-only` (or `git diff HEAD --name-only` for `git commit -a`).
2. Read the diff of each changed model and walk through the table in section 6. Look in particular for new or renamed columns, new `case` mappings, new filters and exclusions, changed grains, and new or removed models.
3. Update `docs/glossary.json` and `docs/data-dictionary.json`, and stage them with the change.
4. Run `docs_tool.py check <repo>` and fix every error.
5. If nothing in the change belongs in the glossary, say so explicitly. With the plugin's commit hook (below), add the trailer `Glossary: unchanged` to the commit message.
6. In the commit message or the PR description, name the keys that changed (`glossary: terms, code_lists; data-dictionary: l3r_sales.fct_invoice`).

The plugin ships a commit hook that enforces the glossary part of this when Claude commits. It blocks a `git commit` that changes files under `definitions/` or `includes/` without staging `docs/glossary.json` (or a legacy `docs/glossary.md`). The commit goes through once the glossary is staged, or once the message carries the `Glossary: unchanged` trailer. The hook does nothing in repositories without a glossary, and it doesn't validate the JSON: `check` and CI do. Commits made outside Claude aren't covered; for those, the review checklist and CI ask for the documents.

## 8. Writing entries

- One term, code, measure or object per record. Use the exact column, model or code names, so people and tools can search for them.
- Business terms: give the source-language term, its ISO 639-1 language, the English word used in column names, the business unit, and `used_in` (the models that carry it).
- Codes: give every value with its meaning, and the models that decode it. When the SQL maps unknown values to a fallback (`else 'Not Assigned'`), put it in `fallback`. Keep numeric codes numeric (`0`, not `"0"`) when the source stores them as numbers.
- Measures: give the meaning, the source field, the unit, and the sign (are credit notes negative?). If a column's suffix contradicts its content (an `_amt` column holding a count), the column also goes in `pitfalls`.
- Objects: give the type, the grain in a few words, and a one-line description. Use the grain from the model's header comment.
- Dictionary columns: take the type from the SQL (a cast, a literal, a function's return type) or from BigQuery (`INFORMATION_SCHEMA.COLUMNS`); never guess it. Set `nullable: false` only when an assertion or the SQL guarantees it.
- Pitfalls: say `where`, what the name `suggests`, what the SQL `actually` does, and date it (`as_of`).
- Write for a newcomer: short sentences and no unexplained abbreviations. Business-unit jargon goes in `terms`, not in descriptions.
- Never copy secrets, personal data or real customer values into either file. Codes and ids of test records are fine.
- Keep the files formatted the way the template is (two-space indentation, one short record per line where it fits), so diffs stay reviewable.

## 9. Serving them to agents (MCP)

The files need no conversion to be served over the Model Context Protocol:

- **As resources.** Any MCP server that exposes repository files (a filesystem server, or the Git host's server) serves `docs/glossary.json` and `docs/data-dictionary.json` as `application/json` resources. A dedicated server can map the ids onto a resource template such as `warehouse://glossary/{list}/{id}` and `warehouse://dictionary/{schema}.{model}`, so an agent reads one record instead of the whole file.
- **As tools.** A lookup tool is a thin wrapper around `docs_tool.py get <repo> <id>`, which returns the matching records with their file and list. `check --json` gives a tool-friendly validation result.
- **For descriptions.** The schemas describe every key. Pass them to a server or a model as the shape of the data, rather than describing the format again in a prompt.

Keep the files the single source: a server reads them, and it doesn't keep its own copy.

## 10. Full reviews

Per-change updates drift over time. Every few months, or after a large refactor, compare both files with `definitions/`:

- `docs_tool.py check` passes: every model is listed, nothing stale is, and types match;
- the code lists in `code_lists` match the `case` expressions in the SQL;
- the dictionary columns match the models' output columns (`select *` views inherit the columns of the model they read);
- the pitfalls in `pitfalls` still exist.

Record the date and branch in `last_full_review`.

## 11. Manifest

`docs/manifest.md` is the inventory and direct-lineage index for every Dataform model. Record each model's layer, schema, name, materialization, grain, purpose and direct upstream `ref()` dependencies, plus the L3P target or L3R audience where applicable.

Create any of the three documents from its template in `assets/templates/docs/` if it is missing, and populate it from the actual models. Before every commit, compare the staged diff with all three. Update and stage a document in the same change when its contents are affected; leave it unchanged when the change does not affect it. Never guess metadata or include sensitive real-world example values.
