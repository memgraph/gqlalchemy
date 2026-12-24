# AGENTS.md

Notes for coding agents (and humans) working on GQLAlchemy, a Python OGM and query builder for Memgraph.

## Setup

- Python: `.python-version` pins 3.12 for local work. The package supports Python 3.11 and newer (`requires-python` in `pyproject.toml`) and CI tests 3.11 to 3.14.
- Dependencies are managed with [uv](https://docs.astral.sh/uv/) (`pyproject.toml` + `uv.lock`):

  ```bash
  uv sync                                              # core + dev dependencies
  uv sync --extra arrow --extra docker --extra dot     # the extras most tests need
  ```

  Other extras: `torch_pyg` (PyTorch and PyTorch Geometric, needed for the `pyg` tests), `all`. CI installs `--extra arrow --extra docker --extra dot --extra torch_pyg`; see `.github/workflows/build-and-test.yml`.
- After changing dependencies in `pyproject.toml`, run `uv lock` and commit `uv.lock`.

## Run Memgraph for the tests

Most tests need a running Memgraph on `127.0.0.1:7687`. Start it with the storage flags CI uses:

```bash
docker run -d --rm --name gqlalchemy-memgraph -p 7687:7687 memgraph/memgraph:3.3.0 \
  --storage-properties-on-edges=true \
  --storage-snapshot-interval-sec=0 --storage-wal-enabled=false --storage-snapshot-on-exit=false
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

- `pytest.ini` adds coverage to every run. Add `-o addopts=''` to skip it while iterating.
- Markers (`pytest.ini`): `slow`, `ubuntu` (starts a local Memgraph binary with sudo), `docker` (starts its own Memgraph containers), `extras`, `arrow`, `pyg`, `routing`.
- The `routing` tests need a Memgraph high-availability cluster (`scripts/ha_cluster.sh start`, Enterprise license required) and skip themselves without one.

## Code style

- [Ruff](https://docs.astral.sh/ruff/) for linting and formatting, with line length 120 (config in `pyproject.toml`): `uv run ruff check .` and `uv run ruff format .`. CI runs `ruff check .` and `ruff format --check .`.

## Docs

- The docs are in `docs/` and built with [Zensical](https://zensical.org/) (`zensical.toml`). The tools are in the `docs` dependency group:

  ```bash
  uv run --group docs zensical serve            # preview on http://localhost:8000/gqlalchemy/
  uv run --group docs zensical build --strict   # what CI runs; fails on broken links, anchors and references
  uv run --group docs python scripts/check_docstrings.py   # griffe docstring parse warnings (CI runs this too)
  ```

- The API reference (`reference/gqlalchemy/...`) is generated from the docstrings on every build by the `api-autonav` and `mkdocstrings` plugins (config in `zensical.toml`); nothing is committed for it. Internal modules are listed in `exclude` there.
- Docstrings are the reference, so every public module, class, method and function in `gqlalchemy/` needs one (ruff's D1 rules enforce it). Use Google style: `Args:`, `Keyword Args:`, `Returns:`, `Raises:`, `Examples:` with fenced code blocks. Write Markdown, not reST, and link other objects with autorefs, e.g. ``[`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph]``. Don't repeat annotated types; give the type in parentheses only for unannotated parameters.
- Link guides to reference entries the same way (autorefs), so the strict build checks the links.
- Zensical is pre-1.0 and pinned to an exact version in `pyproject.toml`; check the build after upgrading it.

## Pull requests

- Branch from `main` and open PRs against `main`. See `CONTRIBUTING.md` for the release flow.
- CI (`.github/workflows/build-and-test.yml`) runs on PRs (not drafts) and on pushes to `main`.
