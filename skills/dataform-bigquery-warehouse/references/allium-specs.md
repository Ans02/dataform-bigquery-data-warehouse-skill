# Behavioural specs with Allium

[Allium](https://github.com/juxt/allium) is a specification language for what a system means and promises, written without saying how it is built. In a warehouse it holds what SQL can't say clearly: what an entity is, which states and values it can take, which rules the data must obey, and what each L3P target is promised. The SQLX models implement the spec, and their assertions and unit tests check it.

Allium is optional. Use it where business rules are contested, numerous or expensive to get wrong. Don't use it for what this skill's conventions already settle: naming, keys, sentinels, layers, materialization and model shape. Allium deliberately doesn't describe database schemas or storage, and neither should the specs here.

## Setup

- **Skills:** the Allium skills (`allium`, `elicit`, `distill`, `tend`, `propagate`, `weed`, `witness`) come from JUXT. In Claude Code, install them with `/plugin marketplace add juxt/claude-plugins` and `/plugin install allium`; in other agents, run `npx skills add juxt/allium`. Use them for the language itself. This file only says how Allium fits a Dataform warehouse.
- **CLI (optional):** `brew tap juxt/allium && brew install allium`, or `cargo install allium-cli`. `allium check specs/` validates the specs, and `allium plan` lists the test obligations. Without the CLI, check specs against the `allium` skill's language reference. The PyPI package `allium-cli` is an unrelated blockchain tool.
- **Not installed?** Don't write `.allium` files from memory. Offer to install the skills, or record the rule in the model header and the glossary as usual.

## Where specs live

```text
specs/
├─ masterdata.allium     conformed entities of l2_masterdata (customer, site, calendar, …)
├─ sales.allium          one module per l2_<business_unit> schema
├─ finance.allium        imports masterdata: use "./masterdata.allium" as masterdata
└─ targets/
   └─ webapp.allium      one module per l3p_<target>: the target's surface
```

- One module per L2 business-unit schema, plus `masterdata.allium` for the shared entities. A module imports conformed entities instead of declaring them again, which mirrors dependency rule 6.
- Each L3P target gets a module with its surface: the contract that `l3p_<target>` implements. L3R doesn't need a spec, because a report's shape changes with the report.
- Declarations and L1 have no specs. They describe the source as it is; the meaning starts in L2.
- Each module's header lists the models that implement it (`-- Implemented by: Invoice  definitions/l2/sales/fct_invoice.sqlx`). Each implementing model's header names its spec (`-- Spec: specs/sales.allium, entity Invoice`).

## Naming

Field names in a spec equal the L2 column names (`document_dt`, `net_amt`, `credit_note_fl`), so `weed` can compare spec and SQL line by line. A relationship drops the `_sk`: `customer: Customer?` is the column `customer_sk`. The `_sk` key is the entity's identity, not a field. Entity names are the singular business term from the glossary, in PascalCase (`Invoice`, `Customer`), and every term a spec introduces gets a glossary entry. The glossary's `terms` stay the place for translations and synonyms.

Display-only columns, such as `customer_long_ds` (number and name together), may stay out of the spec. List them in the module's header comment so `weed` doesn't report them.

## Mapping Allium to Dataform

| Allium | In the warehouse | Checked by |
| --- | --- | --- |
| `external entity` | An entity owned by a source system or another module (master data in a unit's spec, the target system in a surface) | Its own module |
| `entity` | One L2 `dim_` or `fct_` model; its grain is one instance | `uniqueKey` on the grain |
| Field `T` / `T?` | A column; a non-optional field means NOT NULL | `nonNull` for required fields |
| Relationship `customer: Customer?` | A foreign key `customer_sk`. Absent means the `na` sentinel, never a dropped row | Unassigned-share assertion; `nonNull` on the `_sk` |
| Relationship `customer: Customer` (required) | The lookup must always succeed | Assertion: zero facts with `customer_sk = ${keys.unknown()}` |
| `Set<T> with x = this` | A `rel_` bridge or a child fact | `uniqueKey` on the bridge; child-to-parent reconciliation |
| Inline enum `status: open \| paid \| cancelled` | A code column `status_cd` and its glossary `code_lists` record | `rowConditions: ["status_cd in ('open', 'paid', 'cancelled')"]`; allowed values in the column description |
| Derived value | A computed column in a logic CTE (`_fl`, `_amt`, `_pct`) | Dataform unit test |
| Projection `invoices where status = open` | A filtered CTE, or an L3R scope | Unit test, or covered by the scope |
| Entity-level invariant, or `for x in E:` over one row | A row rule | `rowConditions` |
| Invariant across rows (counts, sums, uniqueness, overlaps) | A rule over the table | A `type: "assertion"` model named after the invariant |
| `transitions status { … }` | The allowed lifecycle, observed in snapshot history | Assertion over consecutive versions (below) |
| Field `when status = …` | A column filled only in some states | `rowConditions: ["(status_cd in ('shipped', 'delivered')) = (shipped_dt is not null)"]` |
| `config` | A threshold or window in `includes/constants.js` | Assertions and models read the constant, never a literal |
| `default` | A sentinel row or a scoped default member; look up its kind in keys-and-sentinels.md | Sentinel and default-member assertions |
| `rule` | The source system's behaviour that produced the data, or a status the warehouse derives (a customer is "lost" after N days without an order) | Unit test for derived logic; assertion that the `ensures` outcome holds in the data |
| `surface` facing a program | An `l3p_<target>` model. `exposes` is the exact column list | Column list compared by `weed`; `@guarantee` as assertions |
| `@guarantee` | A promise to the target (no sentinels, unique ids, non-empty names) | `uniqueKey`, `nonNull`, `rowConditions` on the L3P model |
| `open question` | A point to ask the user about (SKILL.md, "Ask before guessing") | Must be resolved before the affected model ships |

A warehouse observes the business; it doesn't run it. Most rules therefore describe what the source system did, and the warehouse checks that the outcome shows in the data. For example, a rule `InvoicePaid` with `ensures: invoice.open_amt = 0` becomes the row condition `status_cd != 'paid' or open_amt = 0`. Write a rule as warehouse logic only when the warehouse itself derives the state.

### Transitions in snapshot history

A `transitions` block becomes an assertion over the change-capture history (modeling-patterns.md) that returns every step the spec doesn't allow:

```sqlx
config {
  type: "assertion",
  schema: "dataform_assertions",
  name: "assert_order_status_transitions",
  tags: ["sales"]
}

-- specs/sales.allium, entity Order, transitions status. Returns every observed status change the
-- spec doesn't declare, including any change out of a terminal state. Fix the source mapping,
-- or the spec if the business confirms the new transition.
with
steps as (
  select
    order_sk
    , lag(status_cd) over (partition by order_sk order by valid_from_dt) as from_cd
    , status_cd                                                         as to_cd
  from ${ref({schema: 'l2_sales', name: 'fct_order_history'})}
)

select *
from steps
where
  from_cd is not null
  and from_cd != to_cd
  and concat(from_cd, '>', to_cd) not in (
    'pending>confirmed', 'confirmed>shipped', 'shipped>delivered',
    'pending>cancelled', 'confirmed>cancelled'
  )
```

A daily snapshot can skip states that came and went within a day. If the data shows `pending>shipped`, ask whether the snapshot missed `confirmed` or the source really skips it before you change either side.

## Workflows

### Specify before building (spec first)

Use this for a new business unit, a new L3P target, or logic built from classification rules.

1. Run `elicit` with the people who own the process. Every answer to "Ask before guessing" ends up in the spec, and every point still open becomes an `open question`.
2. Check the spec (`allium check`, or by hand against the language reference) and update the glossary with the new terms and codes.
3. Run `propagate` with Dataform as the target. It produces config assertions, custom assertion models and Dataform unit tests (`dataform test`), never application test code. A test that already passes before the model exists is vacuous or already covered; say which.
4. Build the models as usual (SKILL.md, "Workflows"), then run `weed` in check mode.

### Specify what exists (code first)

Use this to document a legacy schema, or before refactoring one.

1. Run `distill` over `definitions/l2/<business_unit>/` and the glossary. Distil what the SQL does, including filters and exclusions.
2. Review the result with the business. Each finding is either intended (keep it in the spec), accidental (keep the SQL for now and record an `open question`), or a bug (fix the SQL in its own change).
3. Run `propagate`, then run the tests against the data that is already in BigQuery. Today's data is the first test fixture.

### Change a rule

1. `tend` the spec first, then `propagate` again so the assertions and tests match it.
2. Change the SQLX and run the verification queries from quality-and-testing.md.
3. Never weaken a generated assertion until it passes. Either the data is wrong (fix the SQL or the source), or the spec is wrong (fix the spec and propagate again).

### Check for drift

Run `weed` on review, and at least before each release of an L3P target. In a warehouse, drift shows in two places:

- **Spec against SQLX:** fields without columns, enum values without a `rowConditions` check, invariants without an assertion, `exposes` lists that differ from the L3P select, and constants that differ from `config`.
- **Spec against data:** query the distinct values of each code column, the share of absent relationships and the observed transitions. A value in the data that the spec doesn't allow is a finding even when every assertion passes, for example because the assertion was never written.

### Done

A change that touches a spec is done when `dataform compile` succeeds, the assertions and unit tests pass, the verification queries in quality-and-testing.md are clean, `weed` reports no drift, no `open question` blocks the change, and the glossary, data dictionary and manifest match it. Run `witness` when an agent drove the loop unattended.

## Review checks

- The spec module and the implementing models name each other in their headers.
- Every invariant has an assertion, and every assertion that encodes a business rule cites its invariant.
- Every L3P model whose target has a surface returns exactly the `exposes` fields, renamed to the target's names, and enforces each `@guarantee`.
- No `config` value is repeated as a literal in SQL.
- No `open question` is answered silently in SQL.
