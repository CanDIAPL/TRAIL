# Scientific data, units and Source nodes

## Describe the scientific interface

Tool publishers can describe the data that astronomers supply and receive,
including nested objects and arrays. A headless publication requires explicit
units for numeric inputs and outputs. Use `1` for a dimensionless quantity;
missing units mean **unknown**, not dimensionless. Informational publications
such as dashboards and notebooks may omit their interface. They do not become
runnable adapters merely by describing an interface or checking a headless box.

The compact **Fields & rules** editor supports required object fields, nested
arrays, units, fixed values, allowed values and numeric bounds. A boolean fixed
to `true` is different from the number `1`. Array units apply to their numeric
items, including nested numeric arrays; they do not silently apply to numeric
properties of an object inside the array.

Units are checked conservatively. Recognized spelling aliases such as Jansky
and `Jy` agree, while `mJy` and `Jy` require an explicit conversion. Declared
bounds describe a particular scientific quantity. TRAIL does not invent a
universal acceptable flux, mass or distance from its unit alone.

## Describe FITS and HDF5 interiors

A file port's transport representation and its scientific file structure are
separate. Expand **File structure** to declare the required FITS HDUs or HDF5
datasets/groups. FITS selectors use a name with an optional extension version,
or an exact HDU index. HDF5 selectors use absolute internal paths.

Each data member can specify its dtype, dimensions and units. Dimensions may
be exact, bounded or unconstrained, for example `33 × 1..4096 × *`. Header,
attribute and table-column requirements can include fixed values and allowed
choices. Advanced JSON remains available for contracts that need it.

Static wiring checks compare guarantees: a source must promise the structure,
units and value constraints required by its destination. A file descriptor
alone cannot prove the contents of a FITS cube. Source inspection and runtime
validation check the actual bytes as well.

## Attach real data

Add a **Source** node and choose **Pipeline input** for data that a run should
consume. The picker supports a local upload, authorized ARC/Vault files, saved
SILKEN layers and catalogues, saved-workspace table selections, and HTTP(S)
files. Survey layers require an explicit sky region; catalogues require an
explicit selection. A survey root URL is not treated as an already existing
FITS image.

An optional bearer token is used for one HTTPS retrieval and is then discarded.
The graph retains only an owner-scoped source handle. Private pipeline saves
can retain that binding; public publication removes it. Another user must bind
their own data.

Inspection reports only units found in metadata or explicitly declared by the
source owner. If a numeric field has no units and you know them, expand the
missing-units section and acknowledge the declaration. This creates a new,
private, byte-identical snapshot with separate unit evidence. It does not edit
the original file or override conflicting metadata.

## Check a sample without running science tools

Choose **Test sample** when data is only an example for checking a build.
Samples are stored separately from run bindings and never silently become run
inputs. **Check path** inspects the sample against the Source contract and its
direct destinations without submitting science jobs.

Solid highlighted paths refer to inspected data. Dashed paths refer to downstream
declared contracts; no transformed output has been produced. Amber means a
requirement is unverified, and red identifies an incompatibility. Checks stop
at blocked or unverified transformations. A successfully inspected input does
not prove that an optimizer converges or that a downstream science result is
correct.

Data values are checked against declared constraints. A bounded inspection
that cannot verify all required values reports that limitation rather than
treating a sample as proof of the whole file. Runtime resolution refuses
incompatible or unverified required contracts.

## Save and share a build

See the [pipeline library](pipeline-library.md) for private saves, explicit
publication to Community or CanDIAPL, immutable revisions, and launching the
same templates from SILKEN's tools menu and job interface.
