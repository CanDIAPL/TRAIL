# Type conversions on connections

TRAIL can convert a selected output into the type declared by a receiving input. The converter appears as a small node on the connection, so the conversion stays visible alongside the two tools.

Connection decisions use the developers' declared input and output types. TRAIL does not probe a tool's data when you connect it. The converter applies the declared cast when the pipeline runs; invalid data produces an ordinary runtime error that the tool developer can correct.

## Connect and choose

1. Connect an output, or a selected nested output field, to an input.
2. When the types differ and a supported conversion is available, a small prompt shows the source type, destination type, and any precision or truncation warning.
3. Choose **Add converter** to insert the conversion node. The converted connection becomes green.
4. Choose **Keep without converting** to retain the original values. A numeric mismatch becomes yellow after this explicit acknowledgement. A string-to-number mismatch remains red without its converter.

The same decision applies when connecting different numeric declarations, including Integer to Number and Float32 to Float64. Even lossless widening, such as Float32 to Float64, remains an explicit choice so the declared type change stays visible.

Select an existing connection to add a converter later. Select its conversion node to inspect the connection or choose **Remove converter**. Pressing Escape dismisses the prompt without accepting a conversion or acknowledging the risk of a numeric mismatch.

## Connection colors

| Color | Meaning |
| --- | --- |
| Green | The declared contracts are compatible, or an explicit supported converter bridges them. |
| Yellow | Numeric declarations differ. Choose a converter, or explicitly keep the original values unchanged. |
| Red | The declared contracts are incompatible, a required conversion has not been accepted, or another connection rule is unsatisfied. |

These colors describe declared compatibility. A green connection is not a guarantee that a tool will produce valid data. If a tool promises numeric strings and emits `"not a number"`, the numeric cast fails when that value reaches the converter.

Yellow is an intentional risk choice. For example, passing Float64 values into a Float32 input may lose precision inside the receiving tool. Passing Number values into an Integer input may fail, truncate, or be interpreted differently by that tool. TRAIL's yellow connection does not perform a cast or choose the receiving tool's behavior for it.

A yellow numeric connection awaiting your choice blocks generation and execution. After you choose **Keep without converting**, yellow alone does not block an otherwise valid graph. Red connections still block generation and execution. Tools must also match their installed adapters.

## Supported casts

Conversions apply to scalars and to corresponding leaves of recursively declared arrays.

| Source | Destination | Conversion |
| --- | --- | --- |
| Integer | Number, Float32, or Float64 | Convert to the destination numeric representation. A fixed float precision can round large integers. |
| Number, Float32, or Float64 | Another numeric declaration | Convert numeric representation. Narrowing to Float32 can round values; a value outside its finite range fails. |
| Number, Float32, or Float64 | Integer | Truncate toward zero. For example, `1.9` becomes `1`, and `-1.9` becomes `-1`. |
| String | Integer | Parse an exact, mathematically integral decimal value. Fractional values fail. |
| String | Number, Float32, or Float64 | Parse a finite decimal value, then apply the destination precision. |
| Integer, Number, Float32, or Float64 | String | Produce the numeric value's string representation. |
| Boolean | Integer, Number, Float32, or Float64 | Convert `false` to `0`, and `true` to `1`. |
| Integer, Number, Float32, or Float64 | Boolean | Convert zero to `false`, and any finite nonzero value to `true`. |
| Boolean | String | Produce `"true"` or `"false"`. |
| String | Boolean | Accept exactly `"true"` or `"false"`. Other spellings, capitalization, and surrounding whitespace fail. |

Boolean values remain a separate type. Boolean/numeric connections require an explicit converter; choosing **Keep without converting** leaves them red. The prompt explains the zero/nonzero mapping before you accept it.

Numeric string parsing accepts surrounding whitespace and complete decimal or exponent notation, such as `"12"`, `"-2.5"`, `".5"`, and `"1e3"`. It rejects empty strings, trailing text, embedded units, hexadecimal notation, underscores, `NaN`, and `Infinity`.

String-to-Integer parsing preserves exact integers, including values beyond JavaScript's safe-integer range. For example, `"9007199254740993"` remains that integer; it is not first rounded through a floating-point value. `"12.0"` and `"1e3"` are integral and can become `12` and `1000`. `"12.5"` cannot become an Integer through this cast. Expanded integer results are limited to 4,300 decimal digits.

Float-to-Integer truncation is an explicit conversion policy. String-to-Integer parsing does not silently use that policy for fractional strings. A numeric mismatch kept without conversion also leaves fractional values untouched.

## Arrays and constraints

The converter preserves array structure, order, and lengths. An Array[String] can become an Array[Integer], and nested arrays convert their corresponding leaves. Ragged rows and empty arrays retain their shape; no flattening, reshaping, broadcasting, or automatic wrapping occurs.

For example:

```json
["12", "-4", "1e3"]
```

can be converted to Array[Integer] as:

```json
[12, -4, 1000]
```

An input such as `["12", "unknown"]` raises a runtime conversion error. TRAIL does not substitute a default, drop the invalid element, or pass a partly converted argument to the receiving callable.

Array items must still have complete recursive declarations. An empty array does not establish an item type. Port `cardinality` remains separate from the dimensions declared by array `items`. Nullable values remain null only where the contracts permit them.

Converters retain source annotations and must satisfy every constraint required by the destination. They do not change units, semantic labels, media types, cardinality, nullable requirements, or array structure. A less constrained destination can accept an annotated source, but a converter does not invent a missing annotation or translate a unit.

For a supported numeric type change, unit compatibility follows this policy:

| Source units | Destination units | Converter available? |
| --- | --- | --- |
| `m` | `m` | Yes, if the remaining contracts are compatible. |
| `m` | `cm` | No; use a tool that explicitly converts units. |
| Unspecified | `m` | No; the source does not guarantee the required units. |
| `m` | Unspecified | Yes, if the remaining contracts are compatible; the values keep their original units. |

The same requirement applies to semantic labels and media types, including annotations on array items. A nullable source still needs a destination that accepts null; compatible optional destinations remain allowed. Neither a converter nor a yellow acknowledgement bypasses these constraints.

Converters do not read a file, decode a format, rename object fields, or install an execution adapter. To convert a field inside an object, select that field using [nested output wiring](nested-output-wiring.md), then add a supported scalar or array converter.

Existing JSON/Any compatibility remains a data-contract rule. Choosing a wildcard does not make it evidence for a concrete numeric, file, or array type.

## Saved graph representation

The graph schema remains version 1. A converter is stored on its connection, rather than as an additional task or an executable supplied by the graph:

```json
{
  "from": {"task": "producer", "output": "samples"},
  "to": {"task": "consumer", "input": "samples"},
  "conversion": {"kind": "cast", "version": 1}
}
```

The source and destination declarations determine the types. A cast from a Number-valued leaf to an Integer leaf also records its explicit rounding policy:

```json
{
  "from": {"task": "producer", "output": "samples"},
  "to": {"task": "consumer", "input": "samples"},
  "conversion": {
    "kind": "cast",
    "version": 1,
    "rounding": "truncate"
  }
}
```

An intentionally retained numeric mismatch uses `"allowNumericMismatch": true` on the connection instead. That acknowledgement and `conversion` are mutually exclusive. The acknowledgement applies only to numeric type or precision differences; it cannot override the other connection constraints.

The editor preserves these choices when saving, exporting, importing, renaming a tool step, or undoing an edit. Ordinary connections without either field retain their existing representation.

## Runtime behavior and performance

The generated consumer wrapper selects the source value, applies the connection's explicit cast, and supplies an isolated converted value to the installed callable. The producer's output remains unchanged, so another outgoing connection can consume it in its original form.

Numeric batches use NumPy operations. Exact integer parsing and values outside the fast integer representation use a precision-preserving path where needed. Recursive arrays retain their declared structure; vectorization does not permit rounding, overflow, or shape changes outside the selected conversion policy.

Range and parsing errors are ordinary task failures. There is no automatic fallback to a yellow direct connection after a converter fails. See [pipeline composition and execution](pipelines.md) for compilation, installed adapters, and job execution.

