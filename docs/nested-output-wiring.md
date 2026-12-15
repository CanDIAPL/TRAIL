# Nested input and output wiring in TRAIL

A connection selects a value relative to one named output port. The whole output
continues to work, and the same output can feed several independent selections.
No extra extraction adapter or processing task is required. A supported
[converter](type-conversions.md) can be added to the connection after selecting
the field, without changing its source path.

## Expand a port in place

Select the chevron on a named input or output to show its immediate fields below
that row. Repeat on any field with internal structure. For a repeated array,
select a concrete index to wire a value; the example item alone is not a value.
Declared units and metrics appear alongside the field that specifies them.

Drag between an input and an output from either end. Incompatible types can
stay connected in an editable draft, but you must resolve the mismatch and
supply all required fields before running. Select the dot on a connection to
inspect or add reusable operations without adding a tool.

## Serialized connection contract

```json
{
  "from": {
    "task": "producer",
    "output": "result",
    "path": ["records", 0, "value"]
  },
  "to": {"task": "consumer", "input": "settings", "path": ["value"]}
}
```

This illustrative connection selects a numeric field from the declared object
in the [worked example](#worked-object-selection). The task names are graph
identifiers; an executable graph still needs matching, installed adapters.

The optional `conversion` descriptor applies to this selected value, including
corresponding leaves of a selected array. Alternatively, `allowNumericMismatch`
records an explicit decision to keep a numeric mismatch unchanged. These fields
are mutually exclusive, and neither changes the meaning of `path` or bypasses
units, semantics, media types, cardinality, or nullability constraints. See
[type conversions](type-conversions.md#saved-graph-representation) for the exact
saved representation.

`path` is optional. An omitted path or `[]` selects the whole output. A `projection` declaration is
not allowed on a whole-output connection.

Each string token is a literal, own object key. Each integer token is a list
index. A string `"0"` and an integer `0` are different tokens. Dots, slashes,
tildes, empty keys, Unicode, and JSON keys such as `"__proto__"` are ordinary data;
there is no dotted expression, wildcard, recursive descent, attribute lookup, or
evaluation. Negative, fractional, boolean, and unsafe integer indexes are invalid.
Paths are bounded to 128 tokens and 32 KiB of serialized JSON. The complete
graph retains the existing 16-task, 64-edge, and one-MiB limits. Nested JSON data
and schemas permit structural depth 320; port metadata remains bounded to 32 KiB.

Several connections may use the same source output and different paths. Multiple
connections can fill disjoint fields of one destination input. Connecting a parent
and one of its descendants at the same time is ambiguous and is rejected. Required
sibling fields and concrete array indexes must be supplied before execution.

## Type inference and explicit declarations

Known paths use the output's `nestedSchema`. The resolver understands JSON Schema
`type`, `properties`, `items`, `prefixItems`, and a union of one JSON type with
`null`. `additionalProperties:false` and `items:false` reject a known impossible
selection. Open or unfamiliar structure, references, and complex unions remain
unknown. TRAIL does not fetch referenced schemas.

An unknown selection requires a declared expectation:

```json
{
  "from": {
    "task": "producer", "output": "result", "path": ["dynamic", "score"],
    "projection": {"type": "number"}
  },
  "to": {"task": "consumer", "input": "score"}
}
```

`type` is required in `projection`. The remaining permitted fields are
`cardinality`, `required`, `nullable`, `units`, `semanticType`, `mediaType`, and
`nestedSchema`. Defaults are cardinality `one`, required `true`, and nullable
`false`. `unknown` cardinality cannot run. An explicit declaration cannot change
the known selected type or constraints. Parent units, media types, and semantic
labels never automatically apply to a descendant.

Selecting a path asserts that its value exists at execution time. Optional
properties and array indexes can therefore be wired into required inputs, but a
missing value fails instead of using an implicit default. JSON null is present
data: it requires a `json` or `any` destination, or `nullable:true`. An optional
input alone does not make a selected null acceptable. Zero, false, null, empty
objects, and empty arrays retain their exact values. Python booleans do not pass
integer or number checks.

A schema node can state a portable TRAIL type separately from physical JSON:

```json
{
  "type": "string",
  "x-trail": {
    "type": "file", "mediaType": "text/csv"
  }
}
```

The supported `x-trail` fields are `type`, `nullable`, `units`, `semanticType`,
and `mediaType`. Its type must have a compatible JSON representation: for
example, a file can be a string path or object descriptor, while a table can be
an object or array. This annotation performs no file read, format conversion, or
access grant. Installed adapters retain their own file access checks.

## Runtime and persisted graphs

The pipetask generator creates one physical Butler Input for each distinct
source dataset used by a destination task. The dataset continues to use
`StructuredDataDict` and the existing `{schemaVersion:1,value:...}` envelope,
even when selected arguments are primitive values. Cardinality `many` is a list
inside one envelope; it is not a set of Butler datasets.

The generated wrapper reads and unwraps that root once per consuming task. It
extracts each value independently, validates the source contract, applies any
explicit converter, and checks the destination contract before supplying an
isolated argument to the installed callable. An acknowledged yellow connection
permits its numeric mismatch while retaining the other checks. Literal user
objects that themselves contain `schemaVersion` and `value` are not unwrapped
again. No producer value is mutated by extraction, conversion, or another argument.

The persisted graph keeps the original connection paths and any conversion or
numeric acknowledgement. The normal execution backend recompiles those bindings
before saving and executing the quantum graph. Missing paths, failed casts, and
values that violate the binding's contract fail before the downstream adapter runs;
the existing owner-scoped step record contains the sanitized source/path error.

An installed adapter may explicitly allow a newly added output schema to be
omitted by historical graph declarations. Only that additive omission is
accepted. Run validation fills it from the current installed schema; input
schemas, base types, cardinalities, nullable settings, and explicitly supplied
schemas remain checked. This lets old whole-output graphs continue while keeping
new known-path selections tied to server metadata.

## Worked object selection

Consider an adapter whose `result` output is the following object:

```json
{
  "records": [{"value": 1.5, "label": "first"}],
  "summary": {"count": 1}
}
```

Its output port has type `object` and declares this `nestedSchema`:

```json
{
  "type": "object",
  "properties": {
    "records": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {"value": {"type": "number"}, "label": {"type": "string"}},
        "required": ["value", "label"]
      }
    },
    "summary": {
      "type": "object",
      "properties": {"count": {"type": "integer"}},
      "required": ["count"]
    }
  },
  "required": ["records", "summary"]
}
```

The array's item type and every selected field are explicit. TRAIL can infer
these connections from the declaration:

| Selection | Selected value | Port type |
| --- | --- | --- |
| `[]` | Complete result | Object |
| `["records"]` | `[{"value":1.5,"label":"first"}]` | Array with the declared object items |
| `["records",0]` | `{"value":1.5,"label":"first"}` | Object |
| `["records",0,"value"]` | `1.5` | Number |
| `["records",0,"label"]` | `"first"` | String |
| `["summary","count"]` | `1` | Integer |

The consumer's input must accept the selected contract. Selecting index 0
requires that element to exist when the producer finishes; the array declaration
does not promise a nonempty result. An empty `records` array therefore causes
that selection to fail clearly. Selecting the complete array remains valid.

## Verification

The normal Python test entry includes a generated real-Butler/runQuantum fixture:
one stored root feeds its whole object and ten independent nested values, with
one physical read and one unwrap. It checks array indexes, several depths,
literal keys, false/zero/null, missing paths, type failures, and producer isolation.
Additional fixtures store a graph, recompile it in the maintained subprocess
worker, and exercise nested bindings through installed adapters. A missing-path
case checks the visible failed step record before the downstream callable
executes. Shared browser/Python selector cases check the same contract in both
interfaces. These are local fixtures and do not submit work to a deployed service.
