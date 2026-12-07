# Cutout to AstroPhot

A Cutout result is an object describing science images. AstroPhot expects an array of calibrated cutouts and a separate array of scene models. Connecting those ports directly cannot supply the missing variance, mask, PSF, or model information.

The installed SILKEN integration provides **Prepare AstroPhot inputs** for this boundary. It reads the completed Cutout owned by the signed-in user, creates the calibrated FITS files, and returns the arrays declared by the registered AstroPhot tool. Preparation does not launch a fit. The approved tool still determines the executable image and command used by the following AstroPhot node.

## Build the pipeline

1. Start a new canvas and add **Cutout**.
2. Select Cutout. In **Sky cutout**, enter a target identifier, right ascension and declination in degrees, and the requested width and height in arcseconds.
3. Add one or more science images. Choose an owner-accessible absolute `/arc/` FITS path and HDU, or a public HTTPS HiPS survey URL. A FITS cube can select one plane; leaving the plane blank processes its supported planes. FITS keeps its native pixel scale, while **HiPS image pixels** controls the survey resampling.
4. Save the tool settings and add the approved **AstroPhot** tool.
5. Connect Cutout's **cube** output to AstroPhot's **cutouts** input. The incompatible connection offers **Prepare AstroPhot inputs**. Choose **Add preparation** to insert the preparation node and its cutouts connection. TRAIL also connects its models output when the AstroPhot models input is not already bound.
6. Select the preparation node and supply calibration and scene models as described below. Save the tool settings.
7. Save the pipeline draft. The saved file includes the graph and its tool settings. Reopening it restores those settings; credentials and run identities are not part of the saved configuration.
8. Choose **Run**, review the tool settings, and submit the pipeline. Cutout runs first, preparation consumes its completed manifest, and the approved AstroPhot adapter consumes the resulting arrays.

An existing models connection or external models input is preserved when preparation is inserted. Review that binding if you intend to use the models produced by preparation.

The toolbar distinguishes a valid graph from a graph whose science settings are complete. Missing coordinates, image paths, calibration, or models prevent a science run from being presented as ready.

## Choose calibration deliberately

### Provided variance and PSF

For every source image identifier, provide a variance FITS file and a PSF FITS file. A mask is optional. These are owner-accessible ARC files, with an explicit HDU index or extension name.

The variance and mask must align with the original science pixel grid or the resulting cutout, as checked by SILKEN's preparation routine. The PSF must be an odd-sized sampled image with usable normalization. Preparation writes the actual cutout, variance, mask, and normalized PSF files into its own job directory. Invalid science pixels are included in the output mask.

### Explicitly estimated noise and Gaussian PSF

Choose the estimated mode, enter a positive Gaussian PSF FWHM in arcseconds, and explicitly check **Use estimated noise and a Gaussian PSF**. Enter a noise sigma in science-image units or leave it blank for the cutout's robust MAD estimate.

This choice is recorded in provenance. An estimate is an assumption about the data; it does not establish that the supplied survey pixels have a calibrated variance or measured PSF.

## Set the scene models

Each model has a name, an AstroPhot model type, offsets from the target in arcseconds, a PSF sampling choice, and optional initial parameters. The initial default is one point source at the target with midpoint sampling. Server validation accepts the model types and parameters supported by the installed AstroPhot schema.

**Pixel-sampled PSF (midpoint)** preserves an already pixel-sampled PSF during model sampling. **AstroPhot model default** lets AstroPhot choose its sampling behavior; that choice can integrate the PSF again. Choose the option appropriate to the input PSF and scientific model.

Preparation converts offsets into sky coordinates and returns the model array required by the approved wrapper. The editor supports up to 16 models. Model parameters are data, not executable expressions.

## Contract and ownership

The preparation adapter is `candiapl.astrophot.prepare.v1`. Its single input is the whole Cutout `cube` object. Its outputs are:

| Output | Type | Meaning |
| --- | --- | --- |
| `cutouts` | Array of objects | Named science, variance, mask, and PSF FITS references |
| `models` | Array of objects | Named models with sky coordinates and parameters |
| `provenance` | Object | Actual source and calibration choices |

The server reloads the owned, completed Cutout by its exact step identifier. Caller-supplied filenames and target values do not authorize another user's files. Preparation uses the same owner-bound step lifecycle, cancellation, and idempotency mechanism as the installed integration. An uncertain submission can reuse only the same data-bound request; changing the settings requires a distinct run.

The picker omits the old `astrophot.joint.v1` example and the TRAIL orchestrator itself. The legacy adapter remains registered so saved pipelines can still be loaded and executed through their existing contract.

## Converters and preparation are different actions

Click a compatible format-conversion edge, or focus it and press Enter or Space, to open its conversion choices directly. Supported FITS/HDF5 conversions use an explicit converter dot and preserve the declared shape and metadata constraints.

Input preparation is a visible tool node because it creates additional scientific inputs. It does not coerce an object into an array, and it does not mark an uncalibrated image as ready for fitting.
