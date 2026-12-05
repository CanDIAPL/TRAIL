# Nested output wiring in TRAIL 0.0.2

A connection selects a value relative to one named output port. The whole output
continues to work, and the same output can feed several independent selections.
No extra extraction adapter or science task is required.

## Serialized connection contract

```json
{
  "from": {
    "task": "astrophot",
    "output": "fit",
    "path": ["artifacts", "images", 0, "path"]
  },
  "to": {"task": "imageTool", "input": "image"}
}
```

`path` is optional. An omitted path or `[]` selects the whole output, exactly as
in schema-version-1 graphs created before 0.0.2. A `projection` declaration is
not allowed on a whole-output connection.

Each string token is a literal, own object key. Each integer token is a list
index. A string `"0"` and an integer `0` are different tokens. Dots, slashes,
tildes, empty keys, Unicode and JSON keys such as `"__proto__"` are ordinary data;
there is no dotted expression, wildcard, recursive descent, attribute lookup or
evaluation. Negative, fractional, boolean and unsafe integer indexes are invalid.
Paths are bounded to 128 tokens and 32 KiB of serialized JSON. The complete
graph retains the existing 16-task, 64-edge and one-MiB limits. Nested JSON data
and schemas permit structural depth 320; port metadata remains bounded to 32 KiB.

Several connections may use the same source output and different paths, including
the root, intermediate objects, arrays and leaves at once. One destination input
still receives exactly one connection. Distinct destination inputs can select
the same value or different values independently.

## Type inference and explicit declarations

Known paths use the output's `nestedSchema`. The resolver understands JSON Schema
`type`, `properties`, `items`, `prefixItems`, and a union of one JSON type with
`null`. `additionalProperties:false` and `items:false` reject a known impossible
selection. Open or unfamiliar structure, references and complex unions remain
unknown. TRAIL does not fetch referenced schemas.

An unknown selection requires a declared expectation:

```json
{
  "from": {
    "task": "producer", "output": "result", "path": ["dynamic", "flux"],
    "projection": {"type": "number", "units": "Jy"}
  },
  "to": {"task": "consumer", "input": "flux"}
}
```

`type` is required in `projection`. The remaining permitted fields are
`cardinality`, `required`, `nullable`, `units`, `semanticType`, `mediaType` and
`nestedSchema`. Defaults are cardinality `one`, required `true`, and nullable
`false`. `unknown` cardinality cannot run. An explicit declaration cannot change
the known selected type or constraints. Parent units, media types and semantic
labels never automatically apply to a descendant.

Selecting a path asserts that its value exists at execution time. Optional
properties and array indexes can therefore be wired into required inputs, but a
missing value fails instead of using an implicit default. JSON null is present
data: it requires a `json` or `any` destination, or `nullable:true`. An optional
input alone does not make a selected null acceptable. Zero, false, null, empty
objects and empty arrays retain their exact values. Python booleans do not pass
integer or number checks.

A schema node can state a portable TRAIL type separately from physical JSON:

```json
{
  "type": "string",
  "x-trail": {
    "type": "file", "semanticType": "image", "mediaType": "application/fits"
  }
}
```

The supported `x-trail` fields are `type`, `nullable`, `units`, `semanticType`
and `mediaType`. Its type must have a compatible JSON representation: for
example, a file can be a string path or object descriptor, while a table can be
an object or array. This annotation performs no file read, format conversion or
access grant. Installed adapters retain their own file access checks.

## Runtime and persisted graphs

The pipetask generator creates one physical Butler Input for each distinct
source dataset used by a destination task. The dataset continues to use
`StructuredDataDict` and the existing `{schemaVersion:1,value:...}` envelope,
even when selected arguments are primitive values. Cardinality `many` is a list
inside one envelope; it is not a set of Butler datasets.

The generated wrapper reads and unwraps that root once per consuming task. It
extracts each value independently, validates the selected and destination
contracts, and supplies isolated copies to the installed callable. Literal
user objects that themselves contain `schemaVersion` and `value` are not
unwrapped again. No producer value is mutated by extraction or another argument.

The persisted graph keeps the original connection paths. The normal execution
backend recompiles those paths before saving and executing the quantum graph.
Missing paths and incompatible values fail before the downstream adapter runs;
the existing owner-scoped step record contains the sanitized source/path error.

An installed adapter may explicitly allow a newly added output schema to be
omitted by historical graph declarations. Only that additive omission is
accepted. Run validation fills it from the current installed schema; input
schemas, base types, cardinalities, nullable settings and explicitly supplied
schemas remain checked. This lets old whole-fit graphs continue while keeping
new known-path selections tied to server metadata.

## AstroPhot fields and existing products

The fit object retains `step_id`, the TRAIL-added `stepId`, `target`, `converged`,
`message`, `chi2_ndf` and `provenance`. Nullable summary values remain nullable.
The `target` object exposes its real coordinate fields; arbitrary provenance
fields can be selected with an explicit declaration when their schema is unknown.

TRAIL adds these groups from the same completed authenticated step response:

| Selection | Value and type |
| --- | --- |
| `[]` | Complete fit object |
| `["target"]` | Coordinate object |
| `["target","ra"]` | Number in degrees |
| `["artifacts","images"]` | Array of actual image descriptors |
| `["artifacts","images",0]` | FITS image file descriptor |
| `["artifacts","images",0,"path"]` | Actual ARC FITS image path |
| `["artifacts","tables",0]` | CSV catalogue file descriptor |
| `["artifacts","tables",0,"path"]` | Actual ARC parameter CSV path |

Grouping preserves each descriptor's existing fields. Paths and declared formats
are checked before the new groups are published; malformed or missing descriptor
paths fail clearly. No new science request, artifact request or file read is
introduced. Parameter rows are not invented: they remain in the real CSV and any
table data already present in the response. Historical persisted fit values may
lack the new groups, and requesting a missing historical path reports its absence.

## Verification

The normal Python test entry includes a generated real-Butler/runQuantum fixture:
one stored root feeds its whole object and ten independent nested values, with
one physical read and one unwrap. It checks array indexes, several depths,
literal keys, false/zero/null, missing paths, type failures and producer isolation.
Another fixture stores a graph, recompiles it in the maintained subprocess
worker, saves a real qgraph and executes nested bindings through installed
adapters using a local HTTP science-worker double. A missing-path case checks
the actual visible failed step record before the downstream callable executes.
Shared browser/Python selector cases and the fit schema fixture prevent contract
drift. These are offline fixtures and do not submit scientific runs.
