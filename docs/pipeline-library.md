# Saved pipelines and public templates

TRAIL stores pipelines privately in the authenticated owner's account. Saving a
graph does not publish it, run it, authorize an executable, or change a tool's
approved publication. The library uses its own private SQLite database under
TRAIL_STATE_DIR; existing jobs and their requests are not migrated or rewritten.

## Ownership and immutable revisions

Every pipeline has a UUID and positive integer revision. Save, publish, unpublish,
and delete require the latest expectedRevision, so a stale browser cannot silently
overwrite another edit. Publishing creates an immutable public snapshot and also
advances the private revision. Public records include privateRevision in the
publish response so the editor can continue saving the private draft.

Community is available through explicit publication. CanDIAPL publication additionally
requires the server-side reviewer capability. MMP checks its existing
community_reviewers membership for every request; the browser cannot set a role,
author, visibility, or collection on a private save. The internal authenticated
gateway forwards X-CanDIAPL-Pipeline-Curator and a bounded UTF-8 base64url public
author name. TRAIL accepts these headers only after its normal service-token and
stable issuer/subject authentication.

Unpublish removes the active public listing. Delete removes the private listing
and any active public listing. Both retain immutable revisions for existing links,
fork provenance, and previously submitted jobs. Exact public revisions remain
authenticated reads even after removal from discovery. Private revision history
remains accessible only to its owner.

## Publication preview and data binding

Export is nonmutating and returns the same sanitized document used by publication.
It removes Source run bindings, test samples, external input bindings, credential
fields, private ARC/Vault/filesystem paths, and private file defaults. Review
warnings explain that consumers must bind their own data. Scientific schemas,
units, numbers, HDU names, image identifiers, and ordinary model settings are
retained. A private scientific constant cannot be silently removed to weaken a
schema; publication rejects that contract.

For the installed Cutout and AstroPhot preparation integrations, the library
derives four declared configuration inputs when callers omit inputs:

| Key | Task adapter | Parameter path |
| --- | --- | --- |
| target | candiapl.cutout.v1 | target |
| cutout | candiapl.cutout.v1 | cutout |
| calibration | candiapl.astrophot.prepare.v1 | calibration |
| models | candiapl.astrophot.prepare.v1 | models |

Task identifiers come from the saved graph. Reusable Cutout templates clear the
example target ID/coordinates and file paths while retaining cutout size, image
IDs, and HDUs. Provided calibration remains provided. An estimated-calibration
template clears its acknowledgement, which the runner must make explicitly.

A Source is a regular candiapl.source.v1 task with one configurable value output.
Its run binding is configuration.parameters[taskId].sourceId. Test samples live
separately in document.samples and are never part of a submitted job. The server
adds the reserved expected sourcePort contract; clients cannot save or provide it.

Input descriptors contain key, label, type, required, binding, and applicable
cardinality, units, nestedSchema, fileSchema, semanticType, mediaType, and nullable
constraints. The supported bindings are:

- source: taskId.
- external: taskId and input.
- configuration: taskId and parameterPath, an array of string keys.

Source and external descriptors are derived from graph ports. Custom configuration
inputs must be explicitly declared; the service does not guess which arbitrary
configuration fields are run inputs. A private update that omits input descriptors
retains custom configuration inputs for surviving task IDs and adapters, refreshes
Source/external contracts from the current graph, and adds trusted descriptors for
new built-in tasks. Removed/replaced task bindings and changed port contracts
produce review warnings. Explicit descriptors still receive full validation. Overlapping bindings and server-controlled
execution fields are rejected.

## API

Every route uses the existing authenticated service boundary. Public means shared
with other signed-in users, not an unauthenticated access bypass.

| Method | Route | Body or result |
| --- | --- | --- |
| GET | /api/pipelines | Optional collection=mine,candiapl,community; omitted combines groups. offset defaults to 0; limit defaults to 100 and is capped at 200. Returns pipelines, capabilities, nextOffset. |
| POST | /api/pipelines | name, description?, document, inputs?; always private. |
| GET | /api/pipelines/{id} | Latest private record, owner only. |
| GET | /api/pipelines/{id}/revisions/{revision} | Exact private revision, owner only. |
| PUT | /api/pipelines/{id} | Private save body plus expectedRevision. |
| POST | /api/pipelines/{id}/export | Optional expectedRevision; returns document and reviewWarnings. |
| POST | /api/pipelines/{id}/publish | expectedRevision and collection=community or candiapl. |
| POST | /api/pipelines/{id}/unpublish | expectedRevision. |
| DELETE | /api/pipelines/{id} | expectedRevision. |
| GET | /api/pipelines/public/{id}/revisions/{revision} | Exact immutable public record. |
| POST | /api/pipelines/public/{id}/revisions/{revision}/fork | Optional name; creates a new private owner copy. |

Single-record responses use {pipeline: record}. Summaries include authorLabel,
owned, visibility, collection, contentHash, revision, inputs, and timestamps.
Private summaries also expose the active publication reference. Collections in
records are private, candiapl, and community; mine is only a list filter.

The content hash binds canonical document and input-descriptor bytes. Library
errors use finite codes: pipeline_not_found, pipeline_revision_conflict,
pipeline_forbidden, pipeline_invalid, pipeline_limit_reached, and
pipeline_origin_mismatch. Error messages contain no submitted private values.

## Running an immutable template

SILKEN and TRAIL use the existing /api/jobs endpoint and scheduler. The body remains
schemaVersion, pipeline, name, and slices, with an optional pipelineLibrary
reference containing id, revision, contentHash, and collection.

A referenced run must use the exact compiled graph from that immutable revision.
Only declared configuration, Source, and external-input binding locations may
vary. Every required value must be supplied and match its declared contract.
Fixed settings, tool revisions, connections, and numeric/boolean distinctions
must remain exact. Conditional built-in image and calibration requirements are
checked explicitly using the installed integration grammar.

The service resolves the owner-private or public immutable record and checks the
reference before job creation. The normal job validator then recompiles and
verifies registered adapter contracts. The library does not grant execution
permission and contains no alternative executor. Job status, events, and list
responses retain the verified origin; historical unmarked jobs stay unmarked.
