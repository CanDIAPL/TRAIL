// Read-only, origin-scoped staging status. It cannot authorize submission.
export function createStageRunHold({available, active, request, status, connect, inProgress}) {
  let held = null;
  const knownHold = result => result && Object.keys(result).length === 3 &&
    result.schemaVersion === 1 && result.access === "held" && result.reason === "stage_source_review";
  const current = turn => !!turn && held === turn && active(turn.context);
  function clear() { held = null; connect(false); }
  function show(error, context) {
    if (!available || error?.status !== 409 || error.code !== "staging_run_held" || !active(context)) return false;
    held = {context, inFlight: false};
    connect(true);
    status("Run access is on hold in staging. This attempt didn't start a job. Your inputs are still here.");
    return true;
  }
  async function check() {
    const turn = held;
    if (!current(turn) || turn.inFlight) return;
    turn.inFlight = true;
    inProgress(true);
    const unconfirmed = "Run access wasn't confirmed. Your inputs are still here. Checking never grants access.";
    status("Checking staging run access.");
    try {
      const result = await request();
      if (current(turn)) status(knownHold(result)
        ? "Still on hold. No job started, and checking did not grant access." : unconfirmed, !knownHold(result));
    } catch (error) {
      if (current(turn) && error?.name !== "AbortError") status(unconfirmed, true);
    } finally {
      if (current(turn)) { turn.inFlight = false; inProgress(false); }
    }
  }
  function review() {
    if (!current(held)) return false;
    clear();
    status("Review these inputs. Only an explicit submission can retry after staging access is confirmed.");
    return true;
  }
  return {show, check, review, clear, isHeld: () => current(held)};
}
