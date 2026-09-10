"""Program-addressed evidence repairs; model output cannot choose write paths."""
from __future__ import annotations

import copy
import json
import re

TOKEN = re.compile(r"\.([A-Za-z_][A-Za-z_0-9]*)|\[(\d+)\]")
INSTRUCTION = """Repair only the program-addressed fields below using the original source.
Return one value for every repair key under the replacement schema. Do not return
the full original submission or additional fields. The program merges these values
and validates the complete result. A splice repair replaces exactly the flagged
list member with zero or more independently evidenced items;
other list members are retained by the program. Do not change scientific
conclusions merely to remove a validation error.
"""


def tokens(path):
    if not path.startswith("$"):
        raise ValueError("repair path must be rooted")
    matches = list(TOKEN.finditer(path[1:]))
    if "".join(m.group() for m in matches) != path[1:]:
        raise ValueError("unsupported repair path")
    return tuple(int(m[2]) if m[2] is not None else m[1] for m in matches)


def _at(value, parts):
    for part in parts:
        value = value[part]
    return value


def _schema_at(schema, previous, parts):
    root = schema
    value = previous
    for position, part in enumerate(parts):
        while "$ref" in schema:
            ref = schema["$ref"]
            if not ref.startswith("#/"):
                raise ValueError("external repair schema reference")
            schema = root
            for key in ref[2:].split("/"):
                schema = schema[key.replace("~1", "/").replace("~0", "~")]
        if "anyOf" in schema or "oneOf" in schema:
            from stella.lit.extraction.schema_check import collect_schema_errors
            options = schema.get("anyOf", schema.get("oneOf"))
            matches = [o for o in options if not collect_schema_errors(value, o)]
            if len(matches) != 1:
                raise ValueError("ambiguous repair schema branch")
            schema = matches[0]
        schema = schema["items"] if isinstance(part, int) else schema["properties"][part]
        if position + 1 < len(parts):
            value = value[part]
    return copy.deepcopy(schema)


def build(previous, schema, roots, *, splice_roots=()):
    addressed = sorted(((tokens(p), p) for p in roots), key=lambda x: (len(x[0]), x[1]))
    selected = []
    for parts, path in addressed:
        if not any(parts[:len(old)] == old for old, _ in selected):
            selected.append((parts, path))
    if not selected:
        raise ValueError("no repair fields")
    properties, addresses = {}, {}
    for i, (parts, path) in enumerate(selected, 1):
        key = f"repair_{i:03d}"
        target = _schema_at(schema, previous, parts)
        splice = bool(parts and isinstance(parts[-1], int) and parts[:-1] in
                      {tokens(p) for p in splice_roots})
        properties[key] = {"type": "array", "items": target} if splice else target
        present = not (parts and isinstance(parts[-1], str)
                       and parts[-1] not in _at(previous, parts[:-1]))
        addresses[key] = {"path": path, "parts": parts, "splice": splice,
                          "previous": _at(previous, parts) if present else None,
                          "previous_present": present}
    contract = {"type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False}
    for key in ("$defs", "definitions"):
        if key in schema:
            contract[key] = copy.deepcopy(schema[key])
    description = {k: {f: a[f] for f in ("path", "splice", "previous", "previous_present")} for k, a in addresses.items()}
    return contract, addresses, INSTRUCTION + "\n" + json.dumps(description, ensure_ascii=False)


def merge(previous, replacements, addresses):
    if set(replacements) != set(addresses):
        raise ValueError("repair keys differ from program addresses")
    result = copy.deepcopy(previous)
    # Non-overlapping roots. Splices are applied from right to left so indices
    # remain bound to the original submission, including multiple deletions.
    order = sorted(addresses, key=lambda k: tuple(
        (1, p) if isinstance(p, int) else (0, p) for p in addresses[k]["parts"]), reverse=True)
    for key in order:
        address = addresses[key]
        parts = address["parts"]
        value = copy.deepcopy(replacements[key])
        if not parts:
            result = value
            continue
        parent = _at(result, parts[:-1])
        if address["splice"]:
            if not isinstance(value, list):
                raise ValueError("splice repair requires an array")
            parent[parts[-1]:parts[-1] + 1] = value
        else:
            parent[parts[-1]] = value
    return result


def transport_kwargs(kwargs, schema):
    result = copy.deepcopy(kwargs)
    extra = result.setdefault("extra_body", {})
    for tool in extra.get("tools", []):
        tool["function"]["parameters"] = copy.deepcopy(schema)
    output = extra.get("response_format", {})
    if output.get("type") == "json_schema":
        output["json_schema"]["schema"] = copy.deepcopy(schema)
    return result
