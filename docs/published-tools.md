# Publish a headless tool

A published headless tool uses the input and output definitions from its developer form throughout TRAIL: in the catalogue, on the canvas, during validation, and in each submitted job. The approved container definition describes how those ports reach the executable and how its results become outputs.

## Fill out the tool form

1. Add the tool's source repository, documentation, description, and relevant distribution links.
2. Define its inputs and outputs, including required values, defaults, units, file formats, and recursive array or object schemas.
3. Enable **Headless container** and enter the deployed image's digest reference, its command, and the port bindings.
4. Select public registry access or a user registry connection, and set any CPU, memory, and GPU requirements.
5. Submit the tool for review. Approval and publication make the complete headless definition discoverable in TRAIL.

A container image must already contain its executable and dependencies. Use its immutable reference, such as `registry.example.org/team/tool@sha256:<digest>`. The registry may be public or private, but CANFAR must trust that registry host. Image visibility in a public listing is not required for a full reference that the scheduler can access. The reviewer should verify the deployed image and its documented command before approving execution.

Each user supplies their own required registry connection in SILKEN settings. Credentials are stored privately for that exact host and used for the provider's image pull. The tool form, published page, exported pipeline, and command arguments contain no registry secrets.

## Review AI suggestions

Auto-fill analyzes a saved source repository at an immutable commit. If several repository links are saved, choose the one that defines the container's interface. A library repository and a deployment wrapper may expose different commands.

Review the suggested names, types, required fields, and defaults. Existing variables are preserved when suggestions are merged, so remove or reconcile duplicates before submission. The form records the repository and full source commit for review. This provenance identifies the source analyzed; it does not certify the image or replace the author's review.

TRAIL uses the declared contracts to assess connections. It does not inspect a dataset to guess whether a port should be numeric, a string, an array, or a file. Invalid values fail when the declared contract or tool is executed.

## Bind the executable

The command is an ordered argument list. Its first item is the executable included in the image. The form supports these argument choices:

| Argument | Runtime value |
| --- | --- |
| Literal | The exact reviewed text |
| Input value | A scalar value or declared file path; an optional flag can precede it |
| Input JSON | The selected input serialized as JSON |
| Repeated input | Each array item, with the selected flag repeated for each item |
| Boolean flag | The flag when the declared value is true |
| Inputs file | The path to a UTF-8 JSON document containing all canonical input values |
| Output directory | The owned work directory used for this run |

An absent optional value, or a null value on an optional or nonrequired port, omits its command or environment binding and associated flag. A repeated optional array with no items emits no arguments. A required nullable JSON binding renders null as JSON; a required null cannot serve as a scalar value, repeated argument, or Boolean flag. Use a JSON binding or the inputs file when null must reach the executable. The inputs file preserves the complete canonical JSON object, including null values. Declared defaults apply only to omitted inputs and retain their data type.

Environment bindings can contain reviewed literal text or a declared input value. They are for ordinary tool configuration, not registry credentials. Commands and arguments are assembled as data; pipeline inputs are never evaluated as shell source.

For example, a container command can receive a science file and a JSON input manifest, then write its outputs into the supplied directory. The developer maps these arguments in the same form that defines the science and configuration ports.

## Collect the outputs

Each output port has one binding inside the owned work directory:

| Binding | Published output |
| --- | --- |
| File | The path to one declared output file |
| Files | A bounded relative glob for a port with cardinality **Many** |
| Directory | A declared relative subdirectory |
| JSON | A value read from a JSON file, optionally selected by an RFC 6901 JSON pointer |

A JSON pointer is a literal path into JSON data. An empty pointer selects the whole document. `/summary` selects its `summary` member. Use `~1` for a slash in an object key and `~0` for a tilde.

Generated output paths must remain inside the run's work directory. A structured JSON result may also refer back to an already declared input file or a file inside a declared input directory. The runtime checks those references against the saved, validated inputs and the current owner's path access; it does not treat them as newly generated artifacts. Traversal and symbolic links are rejected. Input manifests, wrapper files, and completion receipts are stored separately so an output glob cannot accidentally collect them. The runtime validates the selected result against the same output contract shown on the tool page.

For structured inputs, nested file descriptors may declare `x-trail.type: file` and a media type in their schema. Arrays still need explicit recursive item schemas. Primitive alternatives such as an integer or a string can be declared explicitly; values are preserved without coercion.

## Use the published tool

Refresh TRAIL's tools after publication, add the tool to the canvas, and connect its declared ports. Supply external inputs or use upstream outputs. A tool runs once for each pipeline slice, using its approved image, resource settings, and bindings.

Conversion dots work on these ports as they do on other tools. Numeric conversions may run inside the generated wrapper. File conversions can run as a separate step per slice, with their own progress and outputs.

An unfinished or unapproved definition can be shown as a draft. It becomes runnable only after its complete headless contract is approved and published. Non-headless tools remain ordinary catalogue entries.

## Revisions and existing jobs

Changes to an executable image, command, binding, resource requirement, or bound input/output contract require review. Pending edits do not replace the approved execution definition.

TRAIL binds a graph to a specific approved publication revision. Validation, submission, and execution refresh that approved reference. If the tool changes or is withdrawn, refresh the tool catalogue and choose its current approved revision before starting another run.

Existing jobs retain their approved snapshot, owner, outputs, and provider ID. Their status and cancellation remain available after publication changes. Repeating a submission with the same idempotency key resolves the same job. If a provider response is lost, the system retains the uncertain submission and checks it before creating a replacement.

See [Deployment and security](deployment.md#published-headless-containers) for catalogue and execution-service configuration.
