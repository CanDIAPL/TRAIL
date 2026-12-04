"""A fixed subprocess entry point: create Butler, save qgraph, execute that graph."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main() -> int:
    from lsst.daf.butler import Butler
    if len(sys.argv) != 2:
        raise ValueError("Exactly one server-created attempt directory is required")
    attempt = Path(sys.argv[1]).resolve(strict=True)
    repo = attempt / "butler"
    Butler.makeRepo(str(repo))
    Butler(str(repo), writeable=True).registry.registerRun("pipetask/inputs")
    # This is fixed application code. User values are confined to JSON config files.
    cli = [sys.executable, "-c", "from lsst.ctrl.mpexec.cli.pipetask import main; main()"]
    commands = [
        [*cli, "qgraph", "-b", str(repo), "-p", str(attempt / "pipeline.json"), "-i", "pipetask/inputs", "-o", "pipetask/output", "--save-qgraph", str(attempt / "pipeline.qgraph"), "--show", "graph"],
        [*cli, "run", "-b", str(repo), "-g", str(attempt / "pipeline.qgraph"), "--register-dataset-types"],
    ]
    for command in commands:
        result = subprocess.run(command, shell=False, check=False, cwd=attempt)
        if result.returncode:
            return result.returncode
    outputs = list(Butler(str(repo)).registry.queryDatasets("astrophot_fit", collections="pipetask/output/*"))
    if len(outputs) != 1:
        raise RuntimeError("Expected exactly one AstroPhot output dataset for this slice")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
