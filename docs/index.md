# TRAIL

**Task Routing, Automation, and Integration Layer**

TRAIL takes its name from [Trail](https://publications.gc.ca/collections/collection_2013/aac-aafc/agrhist/A53-1672-1983-eng.pdf#page=11), an applecrab variety developed at the Central Experimental Farm in Ottawa, continuing CanDIAPL's Canadian apple naming tradition.

A generic **pipeline orchestrator** with a separate deterministic **automation library** for CanDIAPL. Developers declare typed inputs, outputs, and connections; the system generates tool wrappers and tracks their execution.

Source repository: [CanDIAPL/TRAIL](https://github.com/CanDIAPL/TRAIL).

Developers describe a graph using ordinary values, objects, tables, and files. The automation library generates readable Python and an execution manifest without running the graph. The orchestrator manages ownership, independent slices, dependencies, cancellation, and published outputs through a named execution-backend interface. Tool declarations do not require a particular survey, instrument, dataset format, or user interface.

Applications can provide an authenticated gateway, installed execution adapters, and output viewers. These are deployment integrations. TRAIL's core can run an independently installed tool without a particular user interface or remote callback service.

## Start here

- [Getting started](getting-started.md) covers installation, developer checks, commit versions, and local documentation builds.
- [Pipeline composition and execution](pipelines.md) explains backends, the compiler API, graph runs, and adapter registration.
- [Nested output wiring](nested-output-wiring.md) describes selecting and connecting fields within an output.
- [Array data types](array-contracts.md) documents recursive item types, precision, nullability, and validation.
- [Type conversions](type-conversions.md) explains compact converter dots, connection colors, FITS/HDF5 cubes, execution modes, and precision choices.
- [Cutout to AstroPhot](science-preparation.md) covers explicit calibration preparation, scene models, and saved tool settings.
- [Auto-fill and output handoffs](editor-autofill.md) covers the visual editor, authorized repository reading, and completed outputs.
- [Deployment and security](deployment.md) documents gateway authentication, service configuration, and staging operation.

## License

TRAIL is distributed under the [GNU General Public License, version 3](license.md).
