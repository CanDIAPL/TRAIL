<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/masters/trail-full-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="branding/masters/trail-full-light.png">
    <img src="branding/masters/trail-full-light.png" alt="TRAIL — Task Routing, Automation, and Integration Layer" width="800">
  </picture>
</h1>

TRAIL takes its name from [Trail](https://publications.gc.ca/collections/collection_2013/aac-aafc/agrhist/A53-1672-1983-eng.pdf#page=11), an applecrab variety developed at the Central Experimental Farm in Ottawa, continuing CanDIAPL's Canadian apple naming tradition.

A generic **astronomy pipeline orchestrator** with a separate deterministic **automation library** for CanDIAPL. Developers declare typed inputs, outputs, and connections; the system generates tool wrappers and tracks their execution.

Source repository: [CanDIAPL/TRAIL](https://github.com/CanDIAPL/TRAIL).

Developers describe a graph using ordinary values, objects, tables, and files. The automation library generates readable Python and an execution manifest without running the graph. The orchestrator manages ownership, independent slices, dependencies, cancellation, and published outputs through a named execution-backend interface. Tool declarations do not require a particular survey, instrument, dataset format, or user interface.

TRAIL, MMP, and SILKEN are separate tools. MMP can provide a developer interface and authenticated gateway; SILKEN can provide astronomy data, execution adapters, and viewers. Either is an optional integration. TRAIL's core can run an independently installed tool without either application or any SILKEN callback configuration.

## Documentation

Read the [TRAIL documentation](https://candiapl-trail.readthedocs.io/en/latest/) for setup, pipeline composition, API reference, astronomy integration, and deployment guidance.

- [Getting started](https://candiapl-trail.readthedocs.io/en/latest/getting-started/)
- [Pipeline composition and execution](https://candiapl-trail.readthedocs.io/en/latest/pipelines/)
- [Nested output wiring](https://candiapl-trail.readthedocs.io/en/latest/nested-output-wiring/)
- [Array data types](https://candiapl-trail.readthedocs.io/en/latest/array-contracts/)
- [Auto-fill and output handoffs](https://candiapl-trail.readthedocs.io/en/latest/editor-autofill/)
- [Astronomy integration](https://candiapl-trail.readthedocs.io/en/latest/astronomy-integration/)
- [Deployment and security](https://candiapl-trail.readthedocs.io/en/latest/deployment/)

The Markdown source is in [docs/](docs/index.md). Documentation builds use a separate, pinned environment; see the [local build instructions](docs/getting-started.md#building-the-documentation).

## License

TRAIL is licensed under the [GNU General Public License, version 3](LICENSE), matching the license used by CanDIAPL's candiamazing, lass, melba, and rubin-sunrise projects.
