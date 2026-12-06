# Getting started

## Development

Python 3.12 or newer is required. The reproducible staging runtime uses requirements.lock, including lsst-ctrl-mpexec==30.0.12 and pinned Butler/PipelineTask dependencies.

~~~bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install --no-deps -e . ./examples/adapters/numeric
.venv/bin/python -m unittest discover -s tests -v
~~~

The integration tests create actual Butler repositories, save real two-quantum graphs, and execute them with pipetask. A separately installed numeric adapter runs a two-step graph over two slices with no enabled SILKEN integration or callback settings. Additional tests explicitly enable SILKEN and use a clearly marked HTTP science-worker double to prove cutout dependency and cleanup behavior. Those tests do not claim a real CANFAR session or scientific fit; staging verification additionally exercises the real tools and their user interfaces.

### Commit versions

TRAIL uses the same Husky commit-prefix convention as SILKEN and MMP. Install the developer hooks once with Node.js 18 or newer:

~~~bash
npm ci
npm run check:version
npm run test:version
~~~

The private npm package supplies developer hooks. The application is installed and executed as a Python package.

| Commit subject | Version change |
| --- | --- |
| `patch: Fix a defect` | `0.0.1` → `0.0.2` |
| `minor(science): Add a capability` | `0.0.1` → `0.1.0` |
| `major: Change a contract` | `0.0.1` → `1.0.0` |
| Other prefixes | Keep the current version |

Prefixes are case-insensitive and may include a scope. After the commit, Husky updates `pyproject.toml`, `src/trail/__init__.py`, `package.json`, and both root versions in `package-lock.json`, then amends that same commit. It leaves unrelated staged paths alone. The check command and CI reject mismatched versions.

An ordinary amend or reused commit message does not increment again. Set `CC_FORCE_VERSION_BUMP=1` to request an increment during an amend, `SKIP_VERSION_BUMP=1` to preserve an explicit release version, or `HUSKY=0` to disable hooks for an automated operation. `git commit --no-verify` alone does not disable Git's post-commit hook. If version files have pending edits, the hook reports the skipped bump and leaves those edits intact.

The initial release was **0.0.1**. The current **0.0.3** source brings the visual pipeline workspace, nested output selection, recursively typed arrays, typed AstroPhot artifact paths, and repository Auto-fill with request-scoped connected-GitHub access together. Creating a commit does not create a release tag or deploy the service; staging activation remains a separate action.

## Building the documentation

The documentation uses MkDocs with its bundled Read the Docs theme. Its pinned dependencies are separate from TRAIL's execution runtime, so building the site does not install LSST or run a pipeline.

From the repository root on Linux or macOS:

~~~bash
python3.12 -m venv .venv-docs
.venv-docs/bin/python -m pip install --requirement docs/requirements.txt
.venv-docs/bin/python -m pip check
.venv-docs/bin/python -m mkdocs build --strict
~~~

On Windows:

~~~powershell
py -3.12 -m venv .venv-docs
.venv-docs\Scripts\python.exe -m pip install --requirement docs/requirements.txt
.venv-docs\Scripts\python.exe -m pip check
.venv-docs\Scripts\python.exe -m mkdocs build --strict
~~~

The generated site is written to `site/`. Use the same environment's `python -m mkdocs serve` command to preview changes locally. Both the documentation CI job and Read the Docs reject build warnings. The Read the Docs `latest` version follows the repository's `staging` branch.
