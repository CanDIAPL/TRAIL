# Orchard to AstroPhot

Orchard is the generic sky-cutout tool. Its `cube` output describes the cutout; it is not the array of calibrated images that AstroPhot expects. AstroPhot also requires a separate `models` array. TRAIL rejects an unconverted `cube` → `cutouts` connection and does not infer models from the images.

## Build the pipeline

1. Add **Orchard** and the published **AstroPhot** tool.
2. In the cutout node’s **Sky cutout** settings, enter a target identifier, right ascension and declination in degrees, and width and height in arcseconds. Add at least one source image: an owner-accessible absolute `/arc/` FITS path and HDU, or a public HTTPS HiPS survey. FITS keeps its native pixel scale; **HiPS image pixels** controls survey resampling.
3. Drag **cube** to AstroPhot’s **cutouts** port. Open **Calibrate Orchard images**, set a positive **PSF FWHM (arcsec)**, and check **Use estimated noise and a Gaussian PSF**. You can enter **Noise sigma (optional)** in image units or let the converter estimate it. Select **Add converter**. The small circle on the wire is the converter, not a third tool node.
4. Wire a compatible source to **models**, or supply the array under **Run inputs**. Adding the converter preserves an existing model connection and never invents models. Use the AstroPhot node’s declared model schema to structure the array.
5. Save the private pipeline and reopen it to check its settings and connections. Choose **Run** and review the inputs before submitting to CANFAR.

The converter runs per slice. It uses the completed cutout to produce the science, variance, mask, and Gaussian PSF FITS references for that slice. The noise and PSF choices are explicit assumptions, not proof that the source provides measured variance or a measured PSF.

## Run the same revision from SILKEN

In an active SILKEN workspace, open **Jobs** and choose **Saved pipelines** from the **All jobs** menu. Under **My pipelines**, select the revision you saved in TRAIL. Confirm the target, image source, and models, then choose **Run pipeline**. The run appears in SILKEN Jobs and in TRAIL Runs. Saved models remain separate from the cutout calibration settings.

For a small M51 check, use the [cataloged DSS2 Red survey](https://alasky.cds.unistra.fr/MocServer/query?ID=CDS%2FP%2FDSS2%2Fred&fmt=html&get=record) at `https://alasky.cds.unistra.fr/DSS/DSS2Merged`. A survey’s display name is not necessarily its service URL. Confirm the returned FITS covers your target before interpreting a fit.

## When you already have calibrated data

Use [nested wiring](nested-output-wiring.md) to connect a source field that actually supplies a compatible array of calibrated cutouts. Expand the source output one level at a time to find the field. No converter is needed on a compatible connection. Orchard’s raw manifest alone is not a calibrated array.

Use the circle on an existing converter wire to review, change, or remove its settings. The [conversion reference](type-conversions.md) describes how TRAIL saves and executes converters.

## Existing pipelines

Saved pipelines that already contain the legacy **Prepare AstroPhot inputs** node can still be reopened. Its provided-variance and provided-PSF settings are specific to that older adapter; the inline converter above currently supports estimated calibration. The new workflow does not require adding the legacy node.
