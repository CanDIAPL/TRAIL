# TRAIL

TRAIL takes its name from [Trail](https://publications.gc.ca/collections/collection_2013/aac-aafc/agrhist/A53-1672-1983-eng.pdf#page=11), an applecrab variety developed at the Central Experimental Farm in Ottawa, continuing CanDIAPL's Canadian apple naming tradition.

A generic **astronomy pipeline orchestrator** with a separate deterministic **automation library** for CanDIAPL. Developers declare typed inputs, outputs, and connections; the system generates tool wrappers and tracks their execution.

Source repository: [CanDIAPL/TRAIL](https://github.com/CanDIAPL/TRAIL).

Developers describe a graph using ordinary values, objects, tables, and files. The automation library generates readable Python and an execution manifest without running the graph. The orchestrator manages ownership, independent slices, dependencies, cancellation, and published outputs through a named execution-backend interface. Tool declarations do not require a particular survey, instrument, dataset format, or user interface.

TRAIL, MMP, and SILKEN are separate tools. MMP can provide a developer interface and authenticated gateway; SILKEN can provide astronomy data, execution adapters, and viewers. Either is an optional integration. TRAIL's core can run an independently installed tool without either application or any SILKEN callback configuration.

## Start here

- [Getting started](getting-started.md) covers installation, developer checks, commit versions, and local documentation builds.
- [Pipeline composition and execution](pipelines.md) explains backends, the compiler API, graph runs, and adapter registration.
- [Nested output wiring](nested-output-wiring.md) describes selecting and connecting fields within an output.
- [Array data types](array-contracts.md) documents recursive item types, precision, nullability, and validation.
- [Auto-fill and output handoffs](editor-autofill.md) covers the visual editor, authorized repository reading, and completed outputs.
- [Astronomy integration](astronomy-integration.md) describes the optional SILKEN and AstroPhot workflow.
- [Deployment and security](deployment.md) documents gateway authentication, service configuration, and staging operation.

## License

TRAIL is distributed under the [GNU General Public License, version 3](license.md).
