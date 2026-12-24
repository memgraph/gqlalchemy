# GQLAlchemy

<p>
    <a href="https://github.com/memgraph/gqlalchemy/actions"><img src="https://github.com/memgraph/gqlalchemy/workflows/Build%20and%20Test/badge.svg" /></a>
    <a href="https://github.com/memgraph/gqlalchemy/blob/main/LICENSE"><img src="https://img.shields.io/github/license/memgraph/gqlalchemy" /></a>
    <a href="https://pypi.org/project/gqlalchemy"><img src="https://img.shields.io/pypi/v/gqlalchemy" /></a>
    <a href="https://github.com/astral-sh/ruff"><img alt="Ruff" src="https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json"></a>
    <a href="https://memgraph.com/docs/gqlalchemy" alt="Documentation"><img src="https://img.shields.io/badge/documentation-GQLAlchemy-orange" /></a>
    <a href="https://github.com/memgraph/gqlalchemy/stargazers" alt="Stargazers"><img src="https://img.shields.io/github/stars/memgraph/gqlalchemy?style=social" /></a>
</p>

**GQLAlchemy** is a fully open-source Python library and **Object Graph Mapper** (OGM) - a link between graph database objects and Python objects.

An Object Graph Mapper or OGM provides a developer-friendly workflow that allows for writing object-oriented notation to communicate with graph databases. Instead of writing Cypher queries, you will be able to write object-oriented code, which the OGM will automatically translate into Cypher queries.

## Installation

### Prerequisites

- **Python 3.11+**
- [`pymgclient`](https://github.com/memgraph/pymgclient):

  - Install `pymgclient` [build prerequisites](https://memgraph.github.io/pymgclient/introduction.html#build-prerequisites)
  - Install `pymgclient` via pip:

  ```bash
  pip install --user pymgclient
  ```

> [!NOTE]
> GQLAlchemy is tested on Python `3.11` through `3.14` in CI.

### Install GQLAlchemy

After you’ve installed the [prerequisites](#prerequisites), run the following command to install
GQLAlchemy:

```bash
pip install gqlalchemy
```

With the above command, you get the default GQLAlchemy installation which
doesn’t include import/export support for certain formats (see below). To get
additional import/export capabilities, use one of the following install options:

```bash
pip install gqlalchemy[arrow] # Support for the CSV, Parquet, ORC and IPC/Feather/Arrow formats
pip install gqlalchemy[docker] # Docker support
pip install gqlalchemy[dot] # DOT graph import support (pydot)
pip install gqlalchemy[torch_pyg] # PyTorch Geometric support (also includes torch)

pip install gqlalchemy[all] # All of the above
```

The PyG translator doesn't need PyTorch Geometric's optional compiled extensions (`torch-scatter`, `torch-sparse` and so on).

The DGL and TF-GNN translators and the `dgl` and `tfgnn` extras were removed in GQLAlchemy 2.0. See [Export data from Memgraph into Python graphs](https://memgraph.github.io/gqlalchemy/how-to-guides/translators/export-python-graphs/#dgl-and-tf-gnn-removed-in-20) for the replacements.

If you are using the zsh terminal, surround `gqlalchemy[$extras]` with quotes:

```bash
pip install 'gqlalchemy[arrow]'
```

If you are using [Conda](https://docs.conda.io/en/latest/) for Python environment management, you can install GQLAlchemy through pip.

## Build & Test

The project uses [uv](https://docs.astral.sh/uv/) to manage dependencies and build the library. Clone or download the [GQLAlchemy source code](https://github.com/memgraph/gqlalchemy) locally and run the following command to build it from source with uv:

```bash
uv sync --all-extras
```

The `uv sync --all-extras` command installs GQLAlchemy with all extras
(optional dependencies). Alternatively, you can use the `--extra` option to define
what extras to install:

```bash
uv sync # No extras

uv sync --extra arrow # Support for the CSV, Parquet, ORC and IPC/Feather/Arrow formats
uv sync --extra docker # Docker support
uv sync --extra dot # DOT graph import support (pydot)
uv sync --extra torch_pyg # PyTorch Geometric support (also includes torch)
```

To run the tests, make sure you have an [active Memgraph instance](https://memgraph.com/docs/getting-started), and execute one of the following commands:

```bash
uv run pytest -m "not slow and not ubuntu and not docker" # If all extras are installed

uv run pytest -m "not slow and not ubuntu and not docker and not extras" # Otherwise
```

If you’ve installed only certain extras, it’s also possible to run their associated tests:

```bash
uv run pytest -m "arrow"
uv run pytest -m "docker"
uv run pytest -m "pyg"
```

## Development (how to build)

```bash
uv run ruff check .
uv run ruff format .
uv run pytest -m "not slow and not ubuntu and not docker and not extras"
```

## Documentation

The GQLAlchemy documentation is available on [GitHub](https://memgraph.github.io/gqlalchemy/).

The docs are built with [Zensical](https://zensical.org/) from the Markdown files in the `docs`
directory and `zensical.toml`. The API reference is generated from the docstrings in the code
with [mkdocstrings](https://mkdocstrings.github.io/python/) on every build. To preview the docs locally, run:

```bash
uv run --group docs zensical serve
```

CI builds the docs with `uv run --group docs zensical build --strict`, which fails on broken links
and references.

## License

Copyright (c) 2016-2023 [Memgraph Ltd.](https://memgraph.com)

Licensed under the Apache License, Version 2.0 (the "License"); you may not use
this file except in compliance with the License. You may obtain a copy of the
License at

     http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software distributed
under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
CONDITIONS OF ANY KIND, either express or implied. See the License for the
specific language governing permissions and limitations under the License.
