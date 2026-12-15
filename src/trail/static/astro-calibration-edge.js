// First-party edge conversion: the raw Cutout and AstroPhot model ports stay independent.
export const ASTRO_CALIBRATION = "astrophot-calibration";
const approved = /^mmp\.5334d965-7286-465b-ad58-161bc0a598c1\.[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const owns = (value, key) => Object.hasOwn(value, key);
const object = value => value && typeof value === "object" && !Array.isArray(value);
const roles = ["image", "variance", "mask", "psf"];

export function astroCalibrationAvailable(edge, sourceTask, targetTask, output, input) {
  if (sourceTask?.adapter !== "candiapl.cutout.v1" || !approved.test(targetTask?.adapter || "")
      || edge.from.output !== "cube" || edge.from.path?.length || owns(edge.from, "projection")
      || edge.to.input !== "cutouts" || edge.to.path?.length || owns(edge, "allowNumericMismatch")
      || output?.type !== "object" || (output.cardinality || "one") !== "one"
      || input?.type !== "array" || (input.cardinality || "one") !== "one") return false;
  const items = input.nestedSchema?.items;
  return items?.type === "object" && ["name", ...roles].every(key => items.required?.includes(key))
    && roles.every(role => items.properties?.[role]?.properties?.path?.type === "string");
}
export function checkAstroCalibration(declaration) {
  if (!object(declaration) || Object.keys(declaration).length !== 4 || declaration.kind !== ASTRO_CALIBRATION
      || declaration.version !== 1 || declaration.execution !== "per-slice") throw new Error("Use the built-in AstroPhot calibration converter.");
  const data = declaration.settings;
  if (!object(data) || Object.keys(data).some(key => !["mode", "acknowledged", "psf_fwhm_arcsec", "noise_sigma"].includes(key))
      || data.mode !== "estimated" || data.acknowledged !== true) throw new Error("Acknowledge the estimated noise and PSF.");
  if (!Number.isFinite(data.psf_fwhm_arcsec) || data.psf_fwhm_arcsec < .01 || data.psf_fwhm_arcsec > 600) throw new Error("Choose a PSF width between 0.01 and 600 arcsec.");
  if (owns(data, "noise_sigma") && (!Number.isFinite(data.noise_sigma) || data.noise_sigma <= 0 || data.noise_sigma > 1e150)) throw new Error("Enter a positive finite noise sigma, or leave it blank.");
  return declaration;
}

export function astroCalibrationDiagnostics(edge, sourceTask, targetTask, output, input) {
  const requested = edge.conversion?.kind === ASTRO_CALIBRATION;
  const eligible = astroCalibrationAvailable(edge, sourceTask, targetTask, output, input);
  if ((!requested && !eligible) || (edge.conversion && !requested)) return null;
  const offer = {available: eligible, numericOnly: false, warnings: [], errors: [],
    descriptor: eligible ? {kind: ASTRO_CALIBRATION, version: 1, execution: "per-slice"} : null,
    sourceLabel: "Cutout manifest", targetLabel: "Calibrated images"};
  let message = "Raw Cutout is not an AstroPhot image bundle. Add calibration on this wire.";
  if (requested) {
    if (!eligible) message = "This converter needs a registered Cutout Cube and AstroPhot cutouts input.";
    else {
      try {checkAstroCalibration(edge.conversion); message = "";}
      catch (error) {message = error.message;}
    }
  }
  return {compatible: !message, status: message ? "incompatible" : "compatible", warnings: [], offer,
    errors: message ? [{code: requested ? "astro_calibration_invalid" : "astro_calibration_required", message}] : []};
}
