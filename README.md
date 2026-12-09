<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/masters/trail-full-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="branding/masters/trail-full-light.png">
    <img src="branding/masters/trail-full-light.png" alt="TRAIL — Task Routing, Automation, and Integration Layer" width="800">
  </picture>
</h1>

TRAIL takes its name from [Trail](https://publications.gc.ca/collections/collection_2013/aac-aafc/agrhist/A53-1672-1983-eng.pdf#page=11), an applecrab variety developed at the Central Experimental Farm in Ottawa, continuing CanDIAPL's Canadian apple naming tradition.

A generic **pipeline orchestrator** with a separate deterministic **automation library** for CanDIAPL. Developers declare typed inputs, outputs, and connections; the system generates tool wrappers and tracks their execution.

Source repository: [CanDIAPL/TRAIL](https://github.com/CanDIAPL/TRAIL).

Developers describe a graph using ordinary values, objects, tables, and files. The automation library generates readable Python and an execution manifest without running the graph. The orchestrator manages ownership, independent slices, dependencies, cancellation, and published outputs through a named execution-backend interface. Tool declarations do not require a particular survey, instrument, dataset format, or user interface.

Applications can provide an authenticated gateway, installed execution adapters, and output viewers. These are deployment integrations. TRAIL's core can run an independently installed tool without a particular user interface or remote callback service.

## Documentation

Read the [TRAIL documentation](https://candiapl-trail.readthedocs.io/en/latest/) for setup, pipeline composition, API reference, adapter registration, and deployment guidance.

- [Getting started](https://candiapl-trail.readthedocs.io/en/latest/getting-started/)
- [Pipeline composition and execution](https://candiapl-trail.readthedocs.io/en/latest/pipelines/)
- [Nested output wiring](https://candiapl-trail.readthedocs.io/en/latest/nested-output-wiring/)
- [Array data types](https://candiapl-trail.readthedocs.io/en/latest/array-contracts/)
- [Type and file conversions](https://candiapl-trail.readthedocs.io/en/latest/type-conversions/)
- [Auto-fill and output handoffs](https://candiapl-trail.readthedocs.io/en/latest/editor-autofill/)
- [Deployment and security](https://candiapl-trail.readthedocs.io/en/latest/deployment/)

The Markdown source is in [docs/](docs/index.md). Documentation builds use a separate, pinned environment; see the [local build instructions](docs/getting-started.md#building-the-documentation).

## Staging CI

Trusted `staging` pushes can run on TRAIL's dedicated Arbutus runner. Pull requests stay on standard GitHub-hosted runners; PR code does not run on the persistent VM.

To verify the runner without changing staging routing, use **Pipeline checks on Arbutus → Run workflow** on `staging` with `validate_runner` enabled. Check that the job ran on `trail-runner` and that its cleanup step passed. If the runner goes offline, unset `TRAIL_ARBUTUS_ENABLED` to restore hosted checks for new staging pushes. This does not reroute jobs already queued.

## License

TRAIL is licensed under the [GNU General Public License, version 3](LICENSE).
