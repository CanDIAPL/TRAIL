"""A fixed subprocess entry point: create Butler, save qgraph, execute that graph."""

from __future__ import annotations

import subprocess
import json
import sys
from pathlib import Path


def main() -> int:
    from lsst.daf.butler import Butler, DatasetType
    from ..adapters import wrap_value, unwrap_value
    from ..security import private_json
    if len(sys.argv) != 2:
        raise ValueError("Exactly one server-created attempt directory is required")
    attempt = Path(sys.argv[1]).resolve(strict=True)
    repo = attempt / "butler"
    Butler.makeRepo(str(repo))
    butler = Butler(str(repo), writeable=True)
    butler.registry.registerRun("pipetask/inputs")
    execution = json.loads((attempt / "execution.json").read_text())
    for input_ in execution["externalInputs"]:
        dataset = DatasetType(input_["dataset"], dimensions=(), storageClass="StructuredDataDict", universe=butler.dimensions)
        butler.registry.registerDatasetType(dataset)
        butler.put(wrap_value(input_["value"]), dataset, {}, run="pipetask/inputs")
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
    butler = Butler(str(repo))
    outputs = {}
    for output in execution["outputs"]:
        refs = list(butler.registry.queryDatasets(output["dataset"], collections="pipetask/output/*"))
        if len(refs) != 1:
            raise RuntimeError("Expected exactly one declared output dataset per slice")
        outputs.setdefault(output["task"], {})[output["name"]] = unwrap_value(butler.get(refs[0]))
    private_json(attempt / "execution-result.json", outputs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
