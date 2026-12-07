# Recursive array contracts in TRAIL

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

## Compatibility and explicit conversion

Compatibility uses the declared contracts. Matching numeric declarations connect directly. Different numeric declarations, including Integer to Number and Float32 to Float64, offer an explicit converter. Accepting it makes the connection green; explicitly keeping a numeric mismatch without conversion makes it yellow and passes the original values through. Supported String and Boolean conversions also require an explicit converter and remain red without one. See [type conversions](type-conversions.md) for the supported casts, rounding policies, and connection metadata.

Bare arrays are invalid on either side of a connection. A concrete item type may flow to deliberately selected JSON/Any items; a JSON/Any source cannot guarantee a concrete destination item type. Only the exact full-union marker above is recognized as that deliberate wildcard, with no unrelated constraints hidden inside it. JSON finite-value and data-only checks still apply.

Each level of `items` adds an array dimension. `cardinality` separately describes multiplicity of the whole port value: one list argument uses `one`, while `many` wraps those declared values in another list. The editor does not silently change saved cardinality. An optional connection and a nullable value are different concepts. `type:["integer","null"]` allows null items; nullable on the outer port does not allow null elements in an otherwise nonnullable item schema.

An empty list is valid for a complete homogeneous item contract unless an explicit `minItems` constraint requires one or more elements. It does not establish an item type for a declaration. Nested empty arrays follow the same rule.

## Runtime checks and precision

External values, installed adapter arguments, installed adapter outputs, and generated output envelopes use the recursive contract validator. A generated wrapper validates the selected source value, applies any explicit connection converter, and checks the resulting destination value before invoking the callable. An acknowledged yellow connection permits the declared numeric mismatch while retaining the other constraints. Whole-root bindings follow the same rules. Multiple projections from one output still use one physical `StructuredDataDict` dataset and one envelope read per consuming task.

The validator itself does not mutate, cast, reshape, truncate, or round data. A converter is a separate, explicit operation on a connection. Errors name the first failing index or literal object key. Integer checks distinguish Boolean values; nullable items preserve `null`, and valid `0`, `false`, empty lists, and empty objects remain unchanged. Object properties, required keys, and closed additional properties retain their constraints inside arrays.

Float64 means a finite parsed JSON number exactly representable in binary64. An integer such as 9007199254740993 fails that check; 9007199254740992 passes. Float32 additionally requires an exact binary32 round trip: 0.5 passes, while the usual binary64 representation of 0.1 does not silently round. A value already serialized from a real binary32 number can pass. Subnormal values, overflow, and negative zero are checked without changing the value passed to the adapter. An explicit converter to Float32 can round a finite value to binary32 before destination validation; a value outside the finite destination range fails.

These are checks of parsed JSON values, not a promise to preserve arbitrary decimal source spelling or inspect file contents. The browser cannot safely represent arbitrary-size integers, so its Integer editor rejects unsafe JavaScript integers; the Python runtime retains its exact integer checks. File paths, descriptors, and semantic labels do not establish the numeric dtype of file contents. A reviewed adapter must inspect and validate file contents when that is required.

## Bounded schema support

Supported runtime structure is `type`, explicit primitive unions (for example, `type:["integer","string"]`), one type plus `null`, `nullable`, recursive `items`, explicit `prefixItems`, `properties`, `required`, `additionalProperties`, `minItems`, `maxItems`, `minLength`, and `maxLength`, with the existing semantic/unit annotations and numeric `x-trail.dtype`. Length bounds must be integers between 0 and 1,000,000; a minimum cannot exceed its maximum. String lengths count Unicode code points. Existing port/request byte and nesting limits apply. Boolean property schemas retain their ordinary meaning, but boolean or empty schemas are not item-type selections. A closed tuple uses nonempty concrete `prefixItems` plus `items:false`; list-valued legacy `items` is rejected. Malformed item structures and unsupported numeric dtype names fail metadata validation.

Object/property constraints and explicit tuple schemas retain conservative exact compatibility where a wider guarantee is not implemented. Advanced/opaque schemas are never flattened into a homogeneous item type. Their schema-bearing branches and definitions are still checked for missing Array items; `examples` and `default` remain ordinary data. If execution needs an unsupported constraint, it fails clearly and requires an explicit supported contract. No reference URL is fetched, no schema code runs, and no new tool becomes executable through type metadata. Existing completed-run records remain readable; these declaration checks do not rewrite historical job state.

## Auto-fill

The inference contract is `trail-port-autofill-strict-arrays-v3`. Cache identity includes this version along with owner, repository, immutable commit, subdirectory, schema, and provider configuration. An old bare-array suggestion does not suppress the first new analysis; later identical requests under this version reuse the new result.

Static analysis prefers one documented headless CLI or API. It identifies the selected interface and its evidence without mixing file or JSON arguments with internal native Python objects. A Python list annotation can establish item types, but an untyped ndarray or internal cast does not prove an input float precision. Empty examples do not establish items. An array port whose item type cannot be established is omitted with a concise review warning; other valid suggestions and their evidence remain available. Explicit JSON/Any items require source evidence for arbitrary JSON values and are never substituted for uncertainty. Native-object serialization requirements and uncertain tuples/unions stay explicit warnings. Human review and installed-adapter execution restrictions remain unchanged.
