# AGENTS.md

Notes for coding agents (and humans) working on GQLAlchemy, a Python OGM and query builder for Memgraph.

## Setup

- Python: `.python-version` pins 3.12 for local work. The package supports Python 3.10 to 3.14 (`requires-python` in `pyproject.toml`) and CI tests all of them.
- Dependencies are managed with [uv](https://docs.astral.sh/uv/) (`pyproject.toml` + `uv.lock`):

  ```bash
  uv sync                                              # core + dev dependencies
  uv sync --extra arrow --extra docker --extra dot     # the extras most tests need
  ```

  Other extras: `tfgnn` (Python 3.10 to 3.12 only), `dgl`, `torch_pyg`, `all`. CI installs DGL and PyG from their own wheel indexes; see `.github/workflows/build-and-test.yml`.
- After changing dependencies in `pyproject.toml`, run `uv lock` and commit `uv.lock`.

## Run Memgraph for the tests

Most tests need a running Memgraph on `127.0.0.1:7687`. Start it with the same flags CI uses, and always with `--telemetry-enabled=false`:

```bash
docker run -d --rm --name gqlalchemy-memgraph -p 7687:7687 memgraph/memgraph:3.3.0 \
  --storage-properties-on-edges=true \
  --storage-snapshot-interval-sec=0 --storage-wal-enabled=false --storage-snapshot-on-exit=false \
  --telemetry-enabled=false
```

Use the Memgraph version in `MG_VERSION` in `.github/workflows/build-and-test.yml`. If port 7687 is taken, map another host port and set `MG_PORT` (and `MG_HOST` if needed); the tests read them through `gqlalchemy/memgraph_constants.py`.

The Neo4j tests expect Neo4j on port 7688 with the credentials `neo4j/test` (the port is fixed in `tests/conftest.py`):

```bash
docker run -d --rm --name gqlalchemy-neo4j -p 7688:7687 --env NEO4J_AUTH=neo4j/test neo4j:4.4.18
```

## Run the tests

```bash
uv run pytest -m "not slow and not ubuntu and not docker"
uv run pytest tests/memgraph tests/query_builders -m "not slow and not ubuntu and not docker"
```

- `pytest.ini` adds `--black`, `--flake8` and coverage to every run, so formatting and lint errors show up as test failures. Add `-o addopts=''` to skip them while iterating.
- Markers (`pytest.ini`): `slow`, `ubuntu` (starts a local Memgraph binary with sudo), `docker` (starts its own Memgraph containers), `extras`, `arrow`, `pyg`, `dgl`, `tfgnn` (Python 3.12 or older, set `TF_USE_LEGACY_KERAS=1`), `routing`.
- The `routing` tests need a Memgraph high-availability cluster (`scripts/ha_cluster.sh start`, Enterprise license required) and skip themselves without one.

## Code style

- [Black](https://black.readthedocs.io/) with line length 120 and [flake8](https://flake8.pycqa.org/) (config in `pyproject.toml` and `.flake8`): `uv run black .` and `uv run flake8 gqlalchemy tests`.

## Docs

- The docs are in `docs/` and built with MkDocs (`mkdocs.yml`). Preview them with `uvx --from mkdocs==1.6.1 --with mkdocs-material==9.7.6 mkdocs serve`.
- `docs/reference/` is generated from docstrings with pydoc-markdown (`pydoc-markdown.yml`) by the Prepare Release workflow; don't edit it by hand. Document new public API in docstrings.

## Pull requests

- Branch from `main` and open PRs against `main`. See `CONTRIBUTING.md` for the release flow.
- CI (`.github/workflows/build-and-test.yml`) runs on PRs (not drafts), on pushes to `main` and weekly.

## Memgraph telemetry

Whenever you run Memgraph (Docker image or binary) for tests, docs examples or anything else, start it with `--telemetry-enabled=false`.
