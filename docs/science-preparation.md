# Orchard to AstroPhot

Orchard makes sky cutouts. AstroPhot fits models using calibrated image inputs.
Orchard's **Cube** output describes its cutout files; it is not AstroPhot's
**Cutouts** array.

## Connect real sources

1. In the TRAIL sidebar, drag a registered catalog table or an image/cube layer
   onto the canvas. The resulting source node has a single output and no inputs.
   Select and preview your data before connecting it.
2. Connect a table to Orchard's **Target table** and select the row and explicit
   right-ascension and declination columns. Coordinates must be in degrees.
   Connect an owned FITS file to **Image file** or choose an available source in
   **Sky cutout**. Set the cutout dimensions in arcseconds.
3. Expand Orchard's **Cube**, then **files**, then a concrete array index.
   Expand AstroPhot's **Cutouts** in the same way. Wire compatible nested fields
   instead of connecting the entire Cube object. The science image, variance,
   mask, and PSF must come from the intended data products; the mask and variance
   need to align with the science image. A cast or reshape cannot generate
   calibration data. Supply **Models** separately.
4. Verify the required fields on the graph. Save the private pipeline and reopen
   it to check its connections and settings before submitting a run to CANFAR.

A bounded cube selection uses zero-based start, exclusive stop, and positive
stride. It applies to supported three-dimensional FITS cubes with a separable
spectral axis; the whole-file option remains available for other supported files.

## Run a saved revision from SILKEN

Open **Jobs** in an active SILKEN workspace, then choose **Saved pipelines**
from the **All jobs** menu. Select the private TRAIL revision under **My
pipelines** and review its inputs before choosing **Run pipeline**.

## Existing pipelines

Existing saved pipelines with a legacy preparation node or calibration
connection can still be reopened. Any Gaussian PSF or estimated noise they
produce remains an explicit approximation, not a measured calibration product.
The new graph builder does not offer those components as a generic way to
connect Orchard to AstroPhot.
