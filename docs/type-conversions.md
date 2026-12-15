# Type conversions on connections

TRAIL can convert a selected output into the type declared by a receiving input. The converter appears as a small circular dot on the connection. Hover or focus the dot to show its ring, and click it to inspect the conversion without adding another full tool card to the canvas.

Connection decisions use the developers' declared input and output types. TRAIL does not probe a tool's data when you connect it. The converter applies the declared conversion when the pipeline runs; invalid data produces an ordinary runtime error that the tool developer can correct.

## Connect and choose

1. Connect an output, or a selected nested output field, to an input.
2. When the types differ and a supported conversion is available, a small prompt shows the source type, destination type, and any precision or truncation warning.
3. Choose **Add converter** to insert the converter dot. The converted connection becomes green.
4. Choose **Keep unchanged** to retain the original values. A numeric mismatch becomes yellow after this explicit acknowledgement. A string-to-number mismatch remains red without its converter.

The same decision applies when connecting different numeric declarations, including Integer to Number and Float32 to Float64. Even lossless widening, such as Float32 to Float64, remains an explicit choice so the declared type change stays visible.

Select an existing connection to add a converter later. Click a converter dot, or focus its connection and press Enter or Space, to open **Conversion**. The compact panel shows the declared source and destination, execution choice, and relevant warning. Choose **Apply** to save a change, or **Remove** to remove the conversion. Escape closes the panel without accepting its pending changes.

## Stack reusable operations

Select a connection, then choose **Operation stack** if the quick conversion
menu opens. Add stages, use the arrow buttons to reorder them, and add parallel
operations within a stage for disjoint fields. Each stage receives the previous
stage's result. A parallel stage cannot write the same field twice or write both
a parent and one of its descendants. Inputs to operations are the selected wire
value or an explicitly selected literal field, not arbitrary code.

Generic operations include casts, trimming text, scaling numbers, and offsetting
numbers. Operations can run over corresponding leaves of compatible arrays
without changing their shape. Decimal-to-integer truncation is explicit. Choose
**In wrapper** or **Separate step per slice** for the whole stack. A cast does
not change physical units or produce a science calibration product. Use **FITS
reference** by itself to package a FITS file path with an optional HDU index or
name. It preserves the file and does not read or transform the image pixels.

## Choose where the conversion runs

Each converter has a **Run** choice:

| Choice | Behavior | Default |
| --- | --- | --- |
| **In wrapper** | Convert inside the receiving tool's generated wrapper, each time that tool runs. | Scalar and array casts. |
| **Separate step per slice** | Generate a separate conversion task and wrapper between the two tools for every run slice. Its progress, outputs, and errors are tracked as a pipeline step. | FITS/HDF5 conversions. |

The canvas stays compact in both modes: the conversion is still a dot on its connection. The generated pipeline and run details reveal the separate step when selected.

A slice is an independent input item for the pipeline. For a collection of cubes, supply one cube in each slice. The separate conversion then runs for that cube within its slice; TRAIL does not convert the entire collection before creating the slices. **In wrapper** also runs within the receiving task's slice, rather than introducing a global preprocessing pass. The choice controls whether conversion has its own task boundary, progress, and failure state.

In a hosted deployment, file conversion runs on the authorized worker that can access the files. Scheduling a conversion does not require copying the full cubes to the orchestration service.

## Connection colors

| Color | Meaning |
| --- | --- |
| Green | The declared contracts are compatible, or an explicit supported converter bridges them. |
| Yellow | Numeric declarations differ. Choose a converter, or explicitly keep the original values unchanged. |
| Red | The declared contracts are incompatible, a required conversion has not been accepted, or another connection rule is unsatisfied. |

These colors describe declared compatibility. A green connection is not a guarantee that a tool will produce valid data. If a tool promises numeric strings and emits `"not a number"`, the numeric cast fails when that value reaches the converter.

Yellow is an intentional risk choice. For example, passing Float64 values into a Float32 input may lose precision inside the receiving tool. Passing Number values into an Integer input may fail, truncate, or be interpreted differently by that tool. TRAIL's yellow connection does not perform a cast or choose the receiving tool's behavior for it.

A yellow numeric connection awaiting your choice blocks generation and execution. After you choose **Keep unchanged**, yellow alone does not block an otherwise valid graph. Red connections still block generation and execution. Tools must also match their installed adapters.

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

Boolean values remain a separate type. Boolean/numeric connections require an explicit converter; choosing **Keep unchanged** leaves them red. The prompt explains the zero/nonzero mapping before you accept it.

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

Scalar and array casts retain source annotations and must satisfy every constraint required by the destination. They do not change units, semantic labels, media types, cardinality, nullable requirements, or array structure. A less constrained destination can accept an annotated source, but a converter does not invent a missing annotation or translate a unit.

For a supported numeric type change, unit compatibility follows this policy:

| Source units | Destination units | Converter available? |
| --- | --- | --- |
| `m` | `m` | Yes, if the remaining contracts are compatible. |
| `m` | `cm` | No; use a tool that explicitly converts units. |
| Unspecified | `m` | No; the source does not guarantee the required units. |
| `m` | Unspecified | Yes, if the remaining contracts are compatible; the values keep their original units. |

The same requirement applies to semantic labels and media types, including annotations on array items. A nullable source still needs a destination that accepts null; compatible optional destinations remain allowed. Neither a converter nor a yellow acknowledgement bypasses these constraints.

Scalar and array casts do not decode files, rename object fields, or install an execution adapter. The separate FITS/HDF5 conversion described below changes the declared file format. To convert a field inside an object, select that field using [nested output wiring](nested-output-wiring.md), then add a supported scalar or array converter.

Existing JSON/Any compatibility remains a data-contract rule. Choosing a wildcard does not make it evidence for a concrete numeric, file, or array type.

## FITS and HDF5 image cubes

Connect a File output declared as FITS to a File input declared as HDF5, or vice versa. TRAIL offers a file converter from those declarations, without opening the file during connection setup. The receiving input determines the destination format.

Use `mediaType: "application/fits"` or `mediaType: "application/x-hdf5"` in the port declaration. A generic File declaration without its format does not establish a FITS/HDF5 conversion. The declarations must still satisfy the receiving port's other constraints, including requiredness, units, and semantic type.

### What is preserved

FITS-to-HDF5 conversion preserves image HDUs, array shape, scientific pixel values, and the original FITS header cards, including WCS, COMMENT, and HISTORY cards. It supports empty primary HDUs and compressed image HDUs. Image arrays are stored in ordered `/hdus/0000`, `/hdus/0001`, and subsequent groups; `/data` is a hard-link alias to the first nonempty image dataset for conventional readers.

Converting that file back to FITS reconstructs the image HDUs and their supported metadata. Storage, scaling, and checksum keywords are adjusted to describe the actual output representation. This preserves scientific values rather than promising identical file bytes or the original compression encoding. NaN and infinite floating-point pixels remain valid scientific file values; the finite-number rule for scalar String casts does not apply to them.

Converters write a new output and leave the source file unchanged. Array copying uses tiles of at most 8 MiB. HDF5 storage chunks and compressed FITS tiles larger than 64 MiB are rejected before copying. These limits bound the converter's copy buffers and supported storage chunks; HDF5's internal metadata parsing can allocate additional memory.

### HDF5 files from other tools

HDF5 can contain several datasets with unrelated purposes. With **Dataset** left empty, conversion requires an unambiguous supported image dataset, or the recognized layout produced by this converter. It does not silently choose one cube and discard the others.

For a file containing multiple datasets, enter an absolute HDF5 dataset path such as `/science/cube` in the compact **Dataset** field. That explicitly selects the dataset to export. The path names a dataset inside the file, not a filesystem path. Supported numeric data, compatible FITS header metadata, and FITS-compatible scalar attributes are carried into the result. Scalar attributes from the file, ancestor groups, and selected dataset are combined; conflicting values produce an error. Nonstandard attribute names use FITS `HIERARCH HDF5.<name>` cards. Selecting `/data` or an individual image dataset from a file produced by TRAIL preserves that image's header and WCS.

This converter handles image arrays and cubes. FITS tables, unsupported HDF5 data types or metadata, externally backed datasets, and ambiguous layouts produce ordinary conversion errors. It does not invent a universal mapping for arbitrary HDF5 structures. Use an installed tool when a dataset needs a specialized scientific transformation.

## Saved graph representation

The graph schema remains version 1. A converter is stored on its connection as a versioned policy. The graph does not supply executable source. Compilation expands a separate conversion task when the policy selects per-slice execution:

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

Both kinds accept an optional `execution` value of `"inline"` or `"per-slice"`. Omitting it keeps old cast graphs inline; file converters default to a separate step per slice.

A file converter is represented as:

```json
{
  "from": {"task": "producer", "output": "cube"},
  "to": {"task": "consumer", "input": "cube"},
  "conversion": {
    "kind": "file-format",
    "version": 1,
    "execution": "per-slice"
  }
}
```

For HDF5-to-FITS conversion only, an optional `"hdf5Dataset": "/science/cube"` selects a dataset. No rounding policy is accepted for a file converter. The destination MIME type continues to come from the receiving port.

An intentionally retained numeric mismatch uses `"allowNumericMismatch": true` on the connection instead. That acknowledgement and `conversion` are mutually exclusive. The acknowledgement applies only to numeric type or precision differences; it cannot override the other connection constraints.

The editor preserves these choices when saving, exporting, importing, renaming a tool step, or undoing an edit. Ordinary connections without either field retain their existing representation.

## Runtime behavior and performance

For inline execution, the generated consumer wrapper selects the source value, applies the connection's explicit conversion, and supplies an isolated converted value to the installed callable. For a separate step, a generated conversion wrapper performs the same operation and publishes a dataset that the consumer receives. The producer's output remains unchanged, so another outgoing connection can consume it in its original form.

Numeric batches use NumPy operations. Exact integer parsing and values outside the fast integer representation use a precision-preserving path where needed. Recursive arrays retain their declared structure; vectorization does not permit rounding, overflow, or shape changes outside the selected conversion policy.

Range, parsing, and file-format errors are ordinary task failures. There is no automatic fallback to a yellow direct connection after a converter fails. See [pipeline composition and execution](pipelines.md) for compilation, installed adapters, and job execution.

