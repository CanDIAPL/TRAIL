# Recursive array contracts in TRAIL 0.0.3

The manifest schema remains version 1. Item types use the existing `nestedSchema` field, without changing dataset identities, adapters, or the value envelope.

| Display | Port type | nestedSchema |
| --- | --- | --- |
| Array[Integer] | array | `{"type":"array","items":{"type":"integer"}}` |
| Array[String] | array | `{"type":"array","items":{"type":"string"}}` |
| Array[Number] | array | `{"type":"array","items":{"type":"number"}}` |
| Array[Float32] | array | `{"type":"array","items":{"type":"number","x-trail":{"dtype":"float32"}}}` |
| Array[Float64] | array | `{"type":"array","items":{"type":"number","x-trail":{"dtype":"float64"}}}` |
| Array[Array[Integer]] | array | `{"type":"array","items":{"type":"array","items":{"type":"integer"}}}` |
| Array[JSON] | array | `{"type":"array","items":{"type":["null","boolean","integer","number","string","object","array"],"x-trail":{"type":"json"}}}` |
| Array[Any] | array | The same explicit full union, with `"x-trail":{"type":"any"}` |

The ordinary Float32 and Float64 presets use base type `number` and the same numeric schema node. String is the label for the existing `string` base type. Numeric dtype is not a top-level port field. Projecting a known numeric leaf keeps the complete node, including `x-trail.dtype`, in its selected `nestedSchema`. The Array… construction preset is marked `requiresItems`; it is an incomplete draft, not a savable declaration. Every declared Array requires explicit recursive items, including arrays inside object properties, advanced schema branches, and definitions. Missing items, empty-schema items, and `items:true` are rejected.

## Compatibility without conversion

Compatibility is directional. Integer items may flow to Number items without fixed precision; Float32 may flow to Float64. The reverse direction and an unspecified Number/Integer to a fixed float dtype are rejected. Bare arrays are invalid on either side of a connection. A concrete item type may flow to deliberately selected JSON/Any items; a JSON/Any source cannot guarantee a concrete destination item type. Only the exact full-union marker above is recognized as that deliberate wildcard, with no unrelated constraints hidden inside it. JSON finite-value and data-only checks still apply.

Each level of `items` adds an array dimension. `cardinality` separately describes multiplicity of the whole port value: one list argument uses `one`, while `many` wraps those declared values in another list. The editor does not silently change saved cardinality. An optional connection and a nullable value are different concepts. `type:["integer","null"]` allows null items; nullable on the outer port does not allow null elements in an otherwise nonnullable item schema.

An empty list is valid for any complete homogeneous item contract because it contains no invalid item. It does not establish an item type for a declaration. Nested empty arrays follow the same rule.

## Runtime checks and precision

External values, installed adapter arguments, installed adapter outputs, and generated output envelopes all use the same recursive validator. A generated wrapper validates both the selected source contract and the destination contract before invoking the callable. Whole-root bindings also validate their contracts. Multiple projections from one output still use one physical `StructuredDataDict` dataset and one envelope read per consuming task.

The validator does not mutate, cast, reshape, truncate, or round data. Errors name the first failing index or literal object key. Integer checks distinguish Boolean values; nullable items preserve `null`, and valid `0`, `false`, empty lists, and empty objects remain unchanged. Object properties, required keys, and closed additional properties retain their constraints inside arrays.

Float64 means a finite parsed JSON number exactly representable in binary64. An integer such as 9007199254740993 fails that check; 9007199254740992 passes. Float32 additionally requires an exact binary32 round trip: 0.5 passes, while the usual binary64 representation of 0.1 does not silently round. A value already serialized from a real binary32 number can pass. Subnormal values, overflow, and negative zero are checked without changing the value passed to the adapter.

These are checks of parsed JSON values, not a promise to preserve arbitrary decimal source spelling or inspect file contents. The browser cannot safely represent arbitrary-size integers, so its Integer editor rejects unsafe JavaScript integers; the Python runtime retains its exact integer checks. File paths, descriptors, and semantic labels do not establish the numeric dtype of file contents. A reviewed adapter must inspect and validate file contents when that is required.

## Bounded schema support

Supported runtime structure is `type`, one type plus `null`, `nullable`, recursive `items`, explicit `prefixItems`, `properties`, `required`, and `additionalProperties`, with the existing semantic/unit annotations and numeric `x-trail.dtype`. Existing port/request byte and nesting limits apply. Boolean property schemas retain their ordinary meaning, but boolean or empty schemas are not item-type selections. A closed tuple uses nonempty concrete `prefixItems` plus `items:false`; list-valued legacy `items` is rejected. Malformed item structures and unsupported numeric dtype names fail metadata validation.

Object/property constraints and explicit tuple schemas retain conservative exact compatibility where a wider guarantee is not implemented. Advanced/opaque schemas are never flattened into a homogeneous item type. Their schema-bearing branches and definitions are still checked for missing Array items; `examples` and `default` remain ordinary data. If execution needs an unsupported constraint, it fails clearly and requires an explicit supported contract. No reference URL is fetched, no schema code runs, and no new tool becomes executable through type metadata. Existing completed-run records remain readable; these declaration checks do not rewrite historical job state.

## Auto-fill

The inference contract is `trail-port-autofill-strict-arrays-v3`. Cache identity includes this version along with owner, repository, immutable commit, subdirectory, schema, and provider configuration. An old bare-array suggestion does not suppress the first new analysis; later identical requests under this version reuse the new result.

Static analysis prefers one documented headless CLI or API. It identifies the selected interface and its evidence without mixing file or JSON arguments with internal native Python objects. A Python list annotation can establish item types, but an untyped ndarray or internal cast does not prove an input float precision. Empty examples do not establish items. An array port whose item type cannot be established is omitted with a concise review warning; other valid suggestions and their evidence remain available. Explicit JSON/Any items require source evidence for arbitrary JSON values and are never substituted for uncertainty. Native-object serialization requirements and uncertain tuples/unions stay explicit warnings. Human review and installed-adapter execution restrictions remain unchanged.
