# Astronomy integration

## Optional SILKEN integration: first astronomy test case

Enable `TRAIL_INTEGRATIONS=silken` and configure the fixed callback URL and token to use this integration. AstroPhot is the first end-to-end test case, rather than a required TRAIL dependency:

1. Submit one CanDIAPL FITS cutout slice for the selected sky coordinate.
2. Wait for that slice's outputs.
3. Submit Connor's headless AstroPhot-tool fit against that slice's images.
4. Expose model/residual FITS and numeric results to SILKEN as they become available.

Each coordinate has isolated state and output storage. A failed cutout prevents its dependent fit from running; other slices can finish independently. `examples/generic-job.json` expresses this pipeline as a generic graph. The shorthand below expands to the same representation inside `integrations/silken/preset.py`.

### AstroPhot preset request

~~~json
{
  "schemaVersion": 1,
  "pipeline": "astrophot",
  "name": "Selected galaxies",
  "targets": [
    {"id": "row-1", "ra": 202.4696, "dec": 47.1952, "width_arcsec": 60, "height_arcsec": 40}
  ],
  "cutout": {
    "images": [{"type": "hips", "hips_id": "CDS/P/PanSTARRS/DR1/g"}],
    "pixels": 256
  },
  "astrophot": {
    "models": [{"name": "galaxy", "type": "sersic galaxy model"}],
    "calibration": {"mode": "estimated", "acknowledged": true, "psf_fwhm_arcsec": 1.2}
  }
}
~~~

One AstroPhot preset request accepts 1–1000 coordinates, 1–16 source images, and 1–32 scene models. Sources can be HiPS surveys, authorized FITS paths, or indexed owned datasets, with final source and scientific validation performed again by SILKEN.

Estimated calibration must be explicitly acknowledged. It is a convenience for exploratory fitting, not measured instrument calibration. Provided variance, mask, and PSF artifacts should be used for calibrated science. No calibration is silently invented by this service.

### SILKEN callback boundary

The trusted adapters call the fixed TRAIL_CALLBACK_URL, never a URL from a job:

~~~text
POST   /api/trail/service/steps
GET    /api/trail/service/steps/{id}
DELETE /api/trail/service/steps/{id}
~~~

The submitted body is {adapter,target,cutout,astrophot,inputs,idempotencyKey}. The per-step key derives from the parent job, slice, task, and adapter. A step result reports pending|queued|running|completed|failed|cancelled, and completed outputs must be exactly {"cube":{…}} or {"fit":{…}}. The cube's full target must match the fit's target. SILKEN resolves the opaque cube.step_id against its owner-scoped manifest; it does not trust caller-supplied artifact paths.

CADC credentials remain in SILKEN. The pipeline process sees the server callback token through its environment and carries only authenticated identity identifiers and data configuration into the Butler graph. Tokens are never embedded in generated Python, pipeline YAML, job JSON, or browser responses.
