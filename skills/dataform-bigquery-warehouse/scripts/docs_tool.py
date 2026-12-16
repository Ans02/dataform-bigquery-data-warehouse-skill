#!/usr/bin/env python3
"""Check, query and render the JSON glossary and data dictionary of a Dataform repository.

  docs/glossary.json          the repository glossary      (schema: docs/schemas/glossary.schema.json)
  docs/data-dictionary.json   the Gold-layer data dictionary (schema: docs/schemas/data-dictionary.schema.json)

Commands:
  check  [REPO] [--json] [--strict]   validate both files against their schemas, check ids and
                                      cross-references, and compare them with definitions/
  get    [REPO] ID                    print the records whose id is ID, as JSON (e.g. customer,
                                      l2_sales.fct_invoice, l3r_sales.fct_invoice.gross_amt)
  render [REPO] [--doc glossary|data-dictionary]
                                      print a Markdown rendering for people

The schemas are read from the repository's docs/schemas/, or from this skill's templates when the
repository has none. Needs only the Python standard library; never connects to BigQuery.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from kimball_scan import parse_model  # noqa: E402

SKILL_SCHEMAS = HERE.parent / "assets" / "templates" / "docs" / "schemas"
DOCS = {
    "glossary": ("docs/glossary.json", "glossary.schema.json"),
    "data-dictionary": ("docs/data-dictionary.json", "data-dictionary.schema.json"),
}
PLACEHOLDER_RE = re.compile(r"<[^<>\s][^<>]*>")
# Lists of records in the glossary that carry an id, by JSON path.
GLOSSARY_LISTS = (
    ("layers",), ("schemas",), ("sources",), ("naming", "sentinels"), ("terms",), ("code_lists",),
    ("hardcoded_ids",), ("calendar", "flags"), ("calendar", "rules"), ("calendar", "cutoffs"),
    ("measures",), ("objects",), ("pitfalls",),
)
TYPES = {
    "object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
    "integer": int, "number": (int, float),
}


# --- a small JSON Schema validator (the subset the shipped schemas use) ---------------------------

def resolve(root: dict, ref: str) -> dict:
    node = root
    for part in ref.lstrip("#/").split("/"):
        node = node[part]
    return node


def type_ok(value, name: str) -> bool:
    if name in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, TYPES[name])


def validate(value, schema: dict, root: dict, path: str, errors: list[str]) -> None:
    if "$ref" in schema:
        validate(value, resolve(root, schema["$ref"]), root, path, errors)
    where = path or "(root)"
    if "type" in schema:
        names = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(type_ok(value, n) for n in names):
            errors.append(f"{where}: expected {' or '.join(names)}, got {type(value).__name__}")
            return
    if "const" in schema and value != schema["const"]:
        errors.append(f"{where}: must be {json.dumps(schema['const'])}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {json.dumps(value)} is not one of {json.dumps(schema['enum'])}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{where}: must not be empty")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{where}: {json.dumps(value)} does not match {schema['pattern']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{where}: needs at least {schema['minItems']} item(s)")
        if "items" in schema:
            for i, item in enumerate(value):
                validate(item, schema["items"], root, f"{path}[{i}]", errors)
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{where}: missing required key '{key}'")
        for key, item in value.items():
            if key in props:
                validate(item, props[key], root, f"{path}.{key}" if path else key, errors)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{where}: unknown key '{key}'")


# --- loading --------------------------------------------------------------------------------------

def load_json(path: Path, errors: list[str]):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"docs/{path.name}: invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}")
    return None


def schema_for(root: Path, filename: str) -> Path:
    local = root / "docs" / "schemas" / filename
    return local if local.exists() else SKILL_SCHEMAS / filename


def dig(doc: dict, keys: tuple[str, ...]) -> list:
    node = doc
    for key in keys:
        node = node.get(key, {}) if isinstance(node, dict) else {}
    return node if isinstance(node, list) else []


def records(name: str, doc: dict):
    """(label, record) for every record that carries an id."""
    if name == "glossary":
        for keys in GLOSSARY_LISTS:
            for rec in dig(doc, keys):
                if isinstance(rec, dict):
                    yield ".".join(keys), rec
    else:
        for model in dig(doc, ("models",)):
            if not isinstance(model, dict):
                continue
            yield "models", model
            for col in model.get("columns", []):
                if isinstance(col, dict) and "name" in col:
                    yield "columns", {**col, "id": f"{model.get('id')}.{col['name']}", "model": model.get("id")}


def placeholders(value, path: str = ""):
    if isinstance(value, str):
        if PLACEHOLDER_RE.search(value):
            yield path
    elif isinstance(value, dict):
        for k, v in value.items():
            if k != "$schema":
                yield from placeholders(v, f"{path}.{k}" if path else k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from placeholders(v, f"{path}[{i}]")


def models_in(root: Path) -> dict[str, dict]:
    out = {}
    for f in sorted((root / "definitions").rglob("*.sqlx")):
        m = parse_model(f, root)
        if m["layer"] in ("l2", "l3p", "l3r") and m["type"] != "assertion":
            out[f'{m["schema"]}.{m["name"]}'] = m
    return out


# --- check ----------------------------------------------------------------------------------------

def check(root: Path) -> dict:
    errors: list[str] = []
    warnings: list[str] = []
    docs: dict[str, dict] = {}

    for name, (rel, schema_file) in DOCS.items():
        path = root / rel
        if not path.exists():
            errors.append(f"{rel}: missing (create it from the skill's assets/templates/{rel})")
            continue
        doc = load_json(path, errors)
        if doc is None:
            continue
        schema_path = schema_for(root, schema_file)
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        schema_errors: list[str] = []
        validate(doc, schema, schema, "", schema_errors)
        errors += [f"{rel}: {e}" for e in schema_errors]
        docs[name] = doc

        seen: dict[tuple[str, str], int] = {}
        for label, rec in records(name, doc):
            key = (label, str(rec.get("id")))
            seen[key] = seen.get(key, 0) + 1
            if seen[key] == 2:
                errors.append(f"{rel}: duplicate id '{rec.get('id')}' in {label}")
        for p in placeholders(doc):
            warnings.append(f"{rel}: template placeholder left at {p}")

    glossary = docs.get("glossary", {})
    dictionary = docs.get("data-dictionary", {})
    g, d = DOCS["glossary"][0], DOCS["data-dictionary"][0]

    schema_ids = {s.get("id") for s in dig(glossary, ("schemas",)) if isinstance(s, dict)}
    for obj in dig(glossary, ("objects",)):
        if not isinstance(obj, dict):
            continue
        if obj.get("id") != f'{obj.get("schema")}.{obj.get("name")}':
            errors.append(f"{g}: objects '{obj.get('id')}': id must be '{obj.get('schema')}.{obj.get('name')}'")
        if glossary and obj.get("schema") not in schema_ids:
            errors.append(f"{g}: objects '{obj.get('id')}': schema '{obj.get('schema')}' is not in schemas")
    for model in dig(dictionary, ("models",)):
        if isinstance(model, dict) and model.get("id") != f'{model.get("schema")}.{model.get("name")}':
            errors.append(f"{d}: models '{model.get('id')}': id must be '{model.get('schema')}.{model.get('name')}'")
        seen_cols = set()
        for col in model.get("columns", []) if isinstance(model, dict) else []:
            if isinstance(col, dict) and col.get("name") in seen_cols:
                errors.append(f"{d}: models '{model.get('id')}': column '{col.get('name')}' listed twice")
            seen_cols.add(col.get("name") if isinstance(col, dict) else None)

    if glossary and dictionary:
        term_ids = {t.get("id") for t in dig(glossary, ("terms",)) if isinstance(t, dict)}
        code_ids = {c.get("id") for c in dig(glossary, ("code_lists",)) if isinstance(c, dict)}
        for _, col in records("data-dictionary", dictionary):
            if "model" not in col:
                continue
            for term in col.get("terms", []):
                if term not in term_ids:
                    errors.append(f"{d}: {col['id']}: term '{term}' is not in {g} terms")
            if "code_list" in col and col["code_list"] not in code_ids:
                errors.append(f"{d}: {col['id']}: code list '{col['code_list']}' is not in {g} code_lists")

    if (root / "definitions").is_dir():
        models = models_in(root)
        if glossary:
            listed = {o.get("id"): o for o in dig(glossary, ("objects",)) if isinstance(o, dict)}
            for mid, m in models.items():
                if mid not in listed:
                    errors.append(f"{g}: objects: {mid} ({m['file']}) is missing")
                elif listed[mid].get("type") != m["type"]:
                    errors.append(f"{g}: objects '{mid}': type is '{listed[mid].get('type')}', the model says '{m['type']}'")
            for mid in listed:
                if mid not in models:
                    errors.append(f"{g}: objects '{mid}': no such L2/L3 model in definitions/ (stale entry)")
        if dictionary:
            listed = {o.get("id"): o for o in dig(dictionary, ("models",)) if isinstance(o, dict)}
            for mid, m in models.items():
                if m["layer"] in ("l3p", "l3r"):
                    if mid not in listed:
                        errors.append(f"{d}: models: {mid} ({m['file']}) is missing")
                    elif listed[mid].get("materialization") != m["type"]:
                        errors.append(f"{d}: models '{mid}': materialization is '{listed[mid].get('materialization')}', the model says '{m['type']}'")
            for mid in listed:
                if mid not in models:
                    errors.append(f"{d}: models '{mid}': no such L3 model in definitions/ (stale entry)")
    else:
        warnings.append("definitions/ not found: skipped the comparison with the models")

    return {"repo": str(root), "errors": errors, "warnings": warnings}


# --- get ------------------------------------------------------------------------------------------

def get(root: Path, ident: str) -> list[dict]:
    hits = []
    for name, (rel, _) in DOCS.items():
        path = root / rel
        if not path.exists():
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        for label, rec in records(name, doc):
            if rec.get("id") == ident:
                hits.append({"file": rel, "list": label, "record": rec})
    return hits


# --- render ---------------------------------------------------------------------------------------

def cell(value) -> str:
    if value is None or value == "" or value == []:
        return ""
    if isinstance(value, list):
        return ", ".join(cell(v) for v in value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).replace("|", "\\|").replace("\n", " ")


def code(value) -> str:
    return f"`{value}`" if value not in (None, "", []) else ""


def table(headers: list[str], rows: list[list]) -> list[str]:
    if not rows:
        return ["_None._", ""]
    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    out += ["| " + " | ".join(cell(c) for c in row) + " |" for row in rows]
    return out + [""]


def render_glossary(doc: dict) -> str:
    n = doc.get("naming", {})
    cal = doc.get("calendar", {})
    t, r = doc.get("target", {}), doc.get("last_full_review", {})
    out = [f"# {doc.get('organization')} Data Warehouse Glossary", "",
           "_Rendered from `docs/glossary.json`. Edit the JSON, not this page._", "",
           f"**Target:** BigQuery project `{t.get('project')}`, location `{t.get('location')}`.  ",
           f"**Last full review:** {r.get('date')}, against `{r.get('branch')}`.", ""]
    out += ["## Layers", ""] + table(["Layer", "Schema pattern", "Purpose"],
                                    [[x["id"], code(x["schema_pattern"]), x["purpose"]] for x in doc.get("layers", [])])
    out += ["## Schemas", ""] + table(["Schema", "Layer", "Business unit / reader", "Description"],
                                     [[code(x["id"]), x["layer"], x.get("business_unit") or x.get("reader"), x["description"]]
                                      for x in doc.get("schemas", [])])
    out += ["## Sources", ""] + table(["Source", "L1 schema", "System", "Main data", "Load cadence"],
                                     [[x["name"], code(x["l1_schema"]), x["system"], x["main_data"], x["load_cadence"]]
                                      for x in doc.get("sources", [])])
    out += ["## Naming", "", "### Table prefixes", ""] + table(["Prefix", "Meaning"], [[code(x["prefix"]), x["meaning"]] for x in n.get("table_prefixes", [])])
    out += ["### Column suffixes", ""] + table(["Suffix", "Meaning", "Examples"],
                                              [[code(x["suffix"]), x["meaning"], ", ".join(code(e) for e in x.get("examples", []))] for x in n.get("column_suffixes", [])])
    out += ["### Column prefixes", ""] + table(["Prefix", "Meaning", "Examples"],
                                              [[code(x["prefix"]), x["meaning"], ", ".join(code(e) for e in x.get("examples", []))] for x in n.get("column_prefixes", [])])
    out += [f"- {x}" for x in n.get("rules", [])] + [""]
    sk = n.get("surrogate_keys", {})
    out += ["### Surrogate keys", "", f"Strategy `{sk.get('strategy')}`, set in `{sk.get('defined_in')}`: {sk.get('rationale')}  ",
            f"`keys.surrogate(\"id\")` generates `{sk.get('expression')}`.", ""]
    out += ["### Sentinel values", ""] + table(["Helper", "Value", "Label", "Meaning"],
                                              [[code(x["helper"]), code(x["value"]), x.get("label"), x["meaning"]] for x in n.get("sentinels", [])])
    if n.get("deviations"):
        out += ["### Deviations", ""] + [f"- {x}" for x in n["deviations"]] + [""]
    out += ["## Business terms", ""] + table(["Term", "Language", "English", "Business unit", "Definition", "Synonyms", "Used in"],
                                            [[x["term"], x["language"], code(x["english"]), x["business_unit"], x.get("definition"),
                                              x.get("synonyms"), ", ".join(code(u) for u in x.get("used_in", []))] for x in doc.get("terms", [])])
    out += ["## Codes and enumerations", ""]
    for cl in doc.get("code_lists", []):
        where = cl.get("column") or cl.get("source_field")
        out += [f"### {cl['title']} (`{where}`)" if where else f"### {cl['title']}", ""]
        if cl.get("source_field") and cl.get("column"):
            out += [f"Source field `{cl['source_field']}`."]
        out += [f"Decoded in {', '.join(code(m) for m in cl['decoded_in'])}." + (f" Fallback: {cl['fallback']}." if cl.get("fallback") else ""), ""]
        out += table(["Code", "Meaning"], [[code(v["code"]), v["meaning"]] for v in cl["values"]])
    out += ["### Hardcoded ids", ""] + table(["Constant", "Where", "Values", "Meaning"],
                                            [[code(x["id"]), code(x["where"]), ", ".join(code(v) for v in x["values"]), x["meaning"]]
                                             for x in doc.get("hardcoded_ids", [])])
    out += ["## Calendar and period flags", ""] + table(["Flag", "Meaning", "Computed as"],
                                                       [[code(x["id"]), x["meaning"], code(x.get("computed_as"))] for x in cal.get("flags", [])])
    out += [f"- {x['rule']}" for x in cal.get("rules", [])] + ([""] if cal.get("rules") else [])
    out += ["### Data-release cut-offs", ""] + table(["Source", "Object", "Rule"],
                                                    [[x["source"], code(x["object"]), x["rule"]] for x in cal.get("cutoffs", [])])
    out += ["## Measures", ""]
    for unit in sorted({m["business_unit"] for m in doc.get("measures", [])}):
        out += [f"### {unit}", ""] + table(["Column", "Meaning", "Source field", "Unit", "Sign", "Models"],
                                         [[code(x["column"]), x["meaning"], code(x.get("source_field")), x["unit"], x["sign"],
                                           ", ".join(code(m) for m in x["models"])] for x in doc["measures"] if x["business_unit"] == unit])
    for layer, title in (("l2", "L2 object catalogue"), ("l3p", "L3P object catalogue (programs)"), ("l3r", "L3R object catalogue (people)")):
        objs = [o for o in doc.get("objects", []) if o["layer"] == layer]
        out += [f"## {title}", ""]
        for schema in sorted({o["schema"] for o in objs}):
            rows = [[o["name"], o["type"], o["grain"], o["description"]] + ([", ".join(code(f) for f in o.get("fixed_fields", []))] if layer == "l3p" else [])
                    for o in objs if o["schema"] == schema]
            out += [f"### `{schema}`", ""] + table(["Object", "Type", "Grain", "Description"] + (["Fixed field names"] if layer == "l3p" else []), rows)
        if not objs:
            out += ["_None._", ""]
    out += ["## Pitfalls: names that mislead", ""] + table(["Where", "The name suggests", "The SQL does", "As of"],
                                                          [[code(x["where"]), x["suggests"], x["actually"], x["as_of"]] for x in doc.get("pitfalls", [])])
    return "\n".join(out).rstrip() + "\n"


def render_dictionary(doc: dict) -> str:
    out = [f"# {doc.get('organization')} Data Dictionary", "",
           "_Rendered from `docs/data-dictionary.json`. Edit the JSON, not this page._", ""]
    for m in doc.get("models", []):
        out += [f"## `{m['id']}`", "", f"**Purpose:** {m['purpose']}  ", f"**Grain:** {m['grain']}  ",
                f"**Reader:** {m['reader']['name']} ({m['reader']['kind']}), {m['materialization']}  "]
        if m.get("primary_key"):
            out += [f"**Key:** {', '.join(code(k) for k in m['primary_key'])}  "]
        if m.get("scope"):
            out += [f"**Scope:** {m['scope']}  "]
        out += [""]
        rows = []
        for c in m["columns"]:
            notes = []
            if c.get("nullable") is False:
                notes.append("not null")
            if c.get("fixed_name"):
                notes.append("fixed name")
            if c.get("allowed_values"):
                notes.append("allowed: " + ", ".join(code(v) for v in c["allowed_values"]))
            if c.get("examples"):
                notes.append("e.g. " + ", ".join(code(v) for v in c["examples"]))
            notes += [code(x) for x in c.get("constraints", [])]
            if c.get("code_list"):
                notes.append(f"codes: {c['code_list']}")
            desc = c["description"] + (f" (synonyms: {', '.join(c['synonyms'])})" if c.get("synonyms") else "")
            rows.append([code(c["name"]), code(c["type"]), desc, "; ".join(notes)])
        out += table(["Column", "Type", "Description", "Values and constraints"], rows)
    return "\n".join(out).rstrip() + "\n"


# --- main -----------------------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Check, query and render docs/glossary.json and docs/data-dictionary.json.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="validate both files and compare them with definitions/")
    c.add_argument("repo", nargs="?", default=".")
    c.add_argument("--json", action="store_true", help="machine-readable output")
    c.add_argument("--strict", action="store_true", help="treat warnings (e.g. template placeholders) as errors")
    gp = sub.add_parser("get", help="print the records with this id")
    gp.add_argument("repo", nargs="?", default=".")
    gp.add_argument("id")
    rp = sub.add_parser("render", help="print Markdown for people")
    rp.add_argument("repo", nargs="?", default=".")
    rp.add_argument("--doc", choices=list(DOCS), default="glossary")
    args = ap.parse_args()
    root = Path(args.repo).resolve()

    if args.cmd == "check":
        result = check(root)
        failed = bool(result["errors"]) or (args.strict and bool(result["warnings"]))
        if args.json:
            print(json.dumps({**result, "ok": not failed}, indent=2))
        else:
            for e in result["errors"]:
                print(f"ERROR   {e}")
            for w in result["warnings"]:
                print(f"WARNING {w}")
            print(f"{len(result['errors'])} error(s), {len(result['warnings'])} warning(s)")
        return 1 if failed else 0

    if args.cmd == "get":
        hits = get(root, args.id)
        print(json.dumps(hits, indent=2, ensure_ascii=False))
        return 0 if hits else 1

    rel = DOCS[args.doc][0]
    path = root / rel
    if not path.exists():
        print(f"{rel} not found", file=sys.stderr)
        return 1
    doc = json.loads(path.read_text(encoding="utf-8"))
    sys.stdout.write(render_glossary(doc) if args.doc == "glossary" else render_dictionary(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
