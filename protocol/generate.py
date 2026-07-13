#!/usr/bin/env python3
"""Hand-rolled code generator for the Earshot v2 protocol.

Reads protocol/earshot.protocol.json (THE single source of truth) and emits:

  gen/ts/protocol.ts  - TypeScript types: Envelope, string-literal enum unions,
                        one interface per event/cmd/resp/bus payload, a
                        NameToData mapping, const name arrays.
  gen/py/protocol.py  - pydantic v2 models + Literal enums mirroring the same.

Schema dialect rules (custom pragmatic dialect, NOT full JSON Schema):
  * "enums" section         -> named string-literal union types.
  * "envelope" / "handshake" and nested objects -> full object schemas
    ({"type": "object", "required": [...], "properties": {...}}).
  * events / commands / bus -> each entry's "data" is a BARE property map
    (property name -> type spec); "resp" is a single payload shape (RespData).
    A payload "data" may instead be a full object schema ({"type": "object",
    "properties": {...}, "required": [...]}) when per-field optionality is
    needed; the generator sniffs for a dict-valued "properties" key.
  * Type specs support: "type" (string | number | integer | boolean | object |
    null, or a list of those), "$ref" ("#/enums/<Name>"), inline "enum",
    "const", "array" + "items", and nested object schemas (emitted as named
    auxiliary types, e.g. doctor.report checks -> DoctorReportChecksItem).
  * Optionality: a field is OPTIONAL iff it has a "default", or the enclosing
    object schema has an explicit "required" list that omits it. Everything
    else is required. Nullability is expressed via "type": [X, "null"].
  * Validation constraints (minimum/maximum/minLength/maxLength) are treated
    as documentation only; they are not enforced by the generated types.

Names: dotted/underscored message names become PascalCase + "Data"
(e.g. "tts.progress" -> TtsProgressData).

Output is deterministic (message/enum names emitted sorted, property order as
authored, no timestamps) so regeneration is diff-stable;
protocol/test_regen.py fails when the checked-in gen/ files drift.

Stdlib only - runnable as `uv run --no-project python protocol/generate.py`.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SCHEMA = HERE / "earshot.protocol.json"
DEFAULT_OUT = HERE / "gen"

MISSING = object()

TS_PRIM = {
    "string": "string",
    "number": "number",
    "integer": "number",
    "boolean": "boolean",
    "object": "Record<string, unknown>",
    "null": "null",
}
PY_PRIM = {
    "string": "str",
    "number": "float",
    "integer": "int",
    "boolean": "bool",
    "object": "dict[str, Any]",
    "null": "None",
}


def pascal(name: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[._]", name) if p)


def payload_type_name(name: str) -> str:
    return pascal(name) + "Data"


def clean(text: str) -> str:
    """One-line-ify free text for safe embedding in comments."""
    return " ".join(text.split()).replace("*/", "*\\/")


def py_default(value: object) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    if value is None:
        return "None"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    raise ValueError(f"unsupported default literal: {value!r}")


@dataclass
class Prop:
    name: str
    ts_type: str
    py_type: str
    optional: bool  # may be omitted by the sender
    default: object  # MISSING when the schema declares no default
    description: str | None


@dataclass
class Model:
    name: str
    doc: str | None
    props: list[Prop]


class Generator:
    def __init__(self, schema: dict):
        self.schema = schema
        self.enums: dict[str, list[str]] = schema["enums"]
        self.event_names: list[str] = sorted(schema["events"])
        self.cmd_names: list[str] = sorted(schema["commands"])
        self.bus_names: list[str] = sorted(
            n for n, v in schema["bus"].items() if isinstance(v, dict) and "data" in v
        )
        # groups: (banner, [Model, ...]) in emission order
        self.groups: list[tuple[str, list[Model]]] = []
        self._current: list[Model] = []
        self._names: set[str] = set()

    # ---- IR building -----------------------------------------------------

    def build(self) -> None:
        self._begin_group("envelope + handshake")
        self._add_object_model(
            "Envelope",
            self.schema["envelope"],
            "WS message envelope (one JSON object per WS text frame).",
        )
        hs = self.schema["handshake"]
        self._add_object_model("HandshakeHello", hs["hello"], clean(hs.get("description", "")))

        for section, names in (
            ("events", self.event_names),
            ("commands", self.cmd_names),
            ("bus", self.bus_names),
        ):
            self._begin_group(section)
            for name in names:
                entry = self.schema[section][name]
                parts = [entry.get("direction", "")]
                if entry.get("description"):
                    parts.append(entry["description"])
                doc = clean(" -- ".join(p for p in parts if p))
                self._add_bare_model(payload_type_name(name), entry["data"], doc)

        self._begin_group("resp")
        resp = self.schema["resp"]
        self._add_bare_model("RespData", resp["data"], clean(resp.get("description", "")))

    def _begin_group(self, banner: str) -> None:
        self._current = []
        self.groups.append((banner, self._current))

    def _add_object_model(self, type_name: str, obj_schema: dict, doc: str | None) -> None:
        self._add(type_name, obj_schema.get("properties", {}), obj_schema.get("required"), doc)

    def _add_bare_model(self, type_name: str, props_map: dict, doc: str | None) -> None:
        # A payload "data" is normally a bare property map, but may be a full
        # object schema when per-field optionality is needed (see dialect rules).
        is_object_schema = isinstance(props_map.get("properties"), dict) and set(props_map) <= {
            "type",
            "properties",
            "required",
            "description",
        }
        if is_object_schema:
            self._add_object_model(type_name, props_map, doc)
        else:
            self._add(type_name, props_map, None, doc)

    def _add(
        self, type_name: str, props_map: dict, required: list[str] | None, doc: str | None
    ) -> None:
        if type_name in self._names:
            raise ValueError(f"duplicate generated type name: {type_name}")
        self._names.add(type_name)
        base = type_name[:-4] if type_name.endswith("Data") else type_name
        props: list[Prop] = []
        for pname, spec in props_map.items():  # authored order (deterministic via JSON parse)
            ts_t, py_t = self._resolve(spec, base, pname)
            has_default = "default" in spec
            if required is not None:
                optional = pname not in required
            else:
                optional = has_default
            props.append(
                Prop(
                    name=pname,
                    ts_type=ts_t,
                    py_type=py_t,
                    optional=optional,
                    default=spec["default"] if has_default else MISSING,
                    description=spec.get("description"),
                )
            )
        self._current.append(Model(type_name, doc or None, props))

    def _resolve(self, spec: dict, owner_base: str, prop_name: str) -> tuple[str, str]:
        """Return (ts_type, py_type) for one type spec; may emit auxiliary models."""
        where = f"{owner_base}.{prop_name}"
        if "$ref" in spec:
            target = spec["$ref"].rsplit("/", 1)[-1]
            if target not in self.enums:
                raise ValueError(f"{where}: unresolved $ref {spec['$ref']}")
            return target, target
        if "const" in spec:
            lit = json.dumps(spec["const"])
            return lit, f"Literal[{lit}]"
        if "enum" in spec:
            vals = [json.dumps(v) for v in spec["enum"]]
            return " | ".join(vals), f"Literal[{', '.join(vals)}]"
        t = spec.get("type")
        if isinstance(t, list):
            return (
                " | ".join(TS_PRIM[x] for x in t),
                " | ".join(PY_PRIM[x] for x in t),
            )
        if t == "array":
            items = spec.get("items")
            if not isinstance(items, dict):
                raise ValueError(f"{where}: array without items spec")
            if items.get("type") == "object" and "properties" in items:
                aux = owner_base + pascal(prop_name) + "Item"
                self._add_object_model(aux, items, None)
                return f"{aux}[]", f"list[{aux}]"
            ts_i, py_i = self._resolve(items, owner_base, prop_name)
            if " " in ts_i:
                ts_i = f"({ts_i})"
            return f"{ts_i}[]", f"list[{py_i}]"
        if t == "object" and "properties" in spec:
            aux = owner_base + pascal(prop_name)
            self._add_object_model(aux, spec, None)
            return aux, aux
        if isinstance(t, str) and t in TS_PRIM:
            return TS_PRIM[t], PY_PRIM[t]
        raise ValueError(f"{where}: unsupported type spec {spec!r}")

    # ---- shared header ----------------------------------------------------

    def _header_lines(self) -> list[str]:
        return [
            "AUTO-GENERATED FILE - DO NOT EDIT.",
            "Generated by protocol/generate.py from protocol/earshot.protocol.json"
            f" (id: {self.schema.get('$id', '?')}, version: {self.schema.get('version', '?')}).",
            "Regenerate: protocol/generate.ps1  (or: python protocol/generate.py).",
            "Drift guard: python protocol/test_regen.py",
        ]

    # ---- TypeScript rendering ----------------------------------------------

    def render_ts(self) -> str:
        L: list[str] = [f"// {h}" for h in self._header_lines()]
        L += ["", f"export const PROTOCOL_VERSION = {self.schema['version']};"]

        L += ["", "// ---------- enums ----------"]
        for ename in sorted(self.enums):
            union = " | ".join(json.dumps(v) for v in self.enums[ename])
            L += ["", f"export type {ename} = {union};"]

        for banner, models in self.groups:
            L += ["", f"// ---------- {banner} ----------"]
            for m in models:
                L += self._ts_model(m)

        L += ["", "// ---------- message names ----------"]
        for label, tname, names in (
            ("EVENT_NAMES", "EventName", self.event_names),
            ("CMD_NAMES", "CmdName", self.cmd_names),
            ("BUS_NAMES", "BusName", self.bus_names),
        ):
            L += ["", f"export const {label} = ["]
            L += [f"  {json.dumps(n)}," for n in names]
            L += ["] as const;", f"export type {tname} = (typeof {label})[number];"]

        L += [
            "",
            "/** Every named message (events + commands + bus frames) to its data payload."
            " resp is kind-level (RespData), not name-keyed. */",
            "export interface NameToData {",
        ]
        for banner, names in (
            ("events", self.event_names),
            ("commands", self.cmd_names),
            ("bus", self.bus_names),
        ):
            L.append(f"  // {banner}")
            L += [f"  {json.dumps(n)}: {payload_type_name(n)};" for n in names]
        L.append("}")
        return "\n".join(L) + "\n"

    def _ts_model(self, m: Model) -> list[str]:
        out = [""]
        if m.doc:
            out.append(f"/** {m.doc} */")
        out.append(f"export interface {m.name} {{")
        for p in m.props:
            notes = []
            if p.description:
                notes.append(clean(p.description))
            if p.default is not MISSING:
                notes.append(f"(default: {json.dumps(p.default)})")
            if notes:
                out.append(f"  /** {' '.join(notes)} */")
            q = "?" if p.optional else ""
            out.append(f"  {p.name}{q}: {p.ts_type};")
        out.append("}")
        return out

    # ---- Python rendering ---------------------------------------------------

    def render_py(self) -> str:
        L: list[str] = ['"""']
        L += self._header_lines()
        L += ['"""']
        L += [
            "",
            "from typing import Any, Final, Literal",
            "",
            "from pydantic import BaseModel",
            "",
            f"PROTOCOL_VERSION: Final = {self.schema['version']}",
        ]

        L += ["", "# ---------- enums ----------"]
        for ename in sorted(self.enums):
            vals = ", ".join(json.dumps(v) for v in self.enums[ename])
            L += ["", f"{ename} = Literal[{vals}]"]

        for banner, models in self.groups:
            L += ["", "", f"# ---------- {banner} ----------"]
            for m in models:
                L += self._py_model(m)

        L += ["", "", "# ---------- message names ----------"]
        for tname, cname, names in (
            ("EventName", "EVENT_NAMES", self.event_names),
            ("CmdName", "CMD_NAMES", self.cmd_names),
            ("BusName", "BUS_NAMES", self.bus_names),
        ):
            L += ["", f"{tname} = Literal["]
            L += [f"    {json.dumps(n)}," for n in names]
            L += ["]", f"{cname}: Final[tuple[{tname}, ...]] = ("]
            L += [f"    {json.dumps(n)}," for n in names]
            L += [")"]

        L += [
            "",
            "# Every named message (events + commands + bus frames) to its data model.",
            "# resp is kind-level (RespData), not name-keyed.",
            "NAME_TO_MODEL: Final[dict[str, type[BaseModel]]] = {",
        ]
        for banner, names in (
            ("events", self.event_names),
            ("commands", self.cmd_names),
            ("bus", self.bus_names),
        ):
            L.append(f"    # {banner}")
            L += [f"    {json.dumps(n)}: {payload_type_name(n)}," for n in names]
        L.append("}")
        return "\n".join(L) + "\n"

    def _py_model(self, m: Model) -> list[str]:
        out = ["", "", f"class {m.name}(BaseModel):"]
        body: list[str] = []
        if m.doc:
            body.append(f'    """{m.doc}"""')
            if m.props:
                body.append("")
        for p in m.props:
            if p.description:
                body.append(f"    # {clean(p.description)}")
            t = p.py_type
            if p.default is not MISSING:
                body.append(f"    {p.name}: {t} = {py_default(p.default)}")
            elif p.optional:
                if not t.endswith("None"):
                    t = f"{t} | None"
                body.append(f"    {p.name}: {t} = None")
            else:
                body.append(f"    {p.name}: {t}")
        if not body:
            body = ["    pass"]
        return out + body


def load_schema(path: Path = DEFAULT_SCHEMA) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def generate(schema: dict, out_root: Path) -> list[Path]:
    """Generate both files under out_root; returns the written paths."""
    gen = Generator(schema)
    gen.build()
    outputs = {
        out_root / "ts" / "protocol.ts": gen.render_ts(),
        out_root / "py" / "protocol.py": gen.render_py(),
    }
    for path, text in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))  # LF newlines, UTF-8, no BOM
    return list(outputs)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--schema", type=Path, default=DEFAULT_SCHEMA)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    for path in generate(load_schema(args.schema), args.out):
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
