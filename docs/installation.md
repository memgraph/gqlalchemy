# How to install GQLAlchemy

There are two main ways of installing GQLAlchemy: with package managers such
as pip and uv, and by building it from source.

## Prerequisites

To install GQLAlchemy, you will need **Python 3.11 or newer**.

GQLAlchemy connects to Memgraph with [`pymgclient`](https://github.com/memgraph/pymgclient),
which pip installs with GQLAlchemy. pymgclient publishes wheels for the common
platforms; if pip has to build it from source on yours, install the
[pymgclient build prerequisites](https://memgraph.github.io/pymgclient/introduction.html#build-prerequisites) first.

!!! note
    GQLAlchemy is tested on Python `3.11` through `3.14` in CI.

## Install with pip

After you’ve installed the prerequisites, run the following command to install
GQLAlchemy:

```bash
pip install gqlalchemy
```

With the above command, you get the default GQLAlchemy installation which
doesn’t include import/export support for certain formats (see below). To get
additional import/export capabilities, use one of the following install options:

```bash
pip install gqlalchemy[arrow] # Support for the CSV, Parquet, ORC and IPC/Feather/Arrow formats
pip install gqlalchemy[dot] # DOT graph import support (pydot)
pip install gqlalchemy[docker] # Docker support
pip install gqlalchemy[torch_pyg] # PyTorch Geometric support (also includes torch)

pip install gqlalchemy[all] # All of the above
```

The PyG translator doesn't need PyTorch Geometric's optional compiled extensions (`torch-scatter`, `torch-sparse` and so on).

!!! note
    The DGL and TF-GNN translators and the `dgl` and `tfgnn` extras were removed in
    GQLAlchemy 2.0. See [DGL and TF-GNN: removed in 2.0](how-to-guides/translators/export-python-graphs.md#dgl-and-tf-gnn-removed-in-20)
    for the replacements.

!!! note
    If you are using the zsh terminal, surround `gqlalchemy[$extras]` with quotes:
    ```bash
    pip install 'gqlalchemy[arrow]'
    ```
## Build from source

Clone or download the [GQLAlchemy source code](https://github.com/memgraph/gqlalchemy) locally and run the following command to build it from source with [uv](https://docs.astral.sh/uv/):

```bash
uv sync --all-extras
```

The `uv sync --all-extras` command installs GQLAlchemy with all extras
(optional dependencies). Alternatively, you can use the `--extra` option to define
what extras to install:

```bash
uv sync # No extras

uv sync --extra arrow # Support for the CSV, Parquet, ORC and IPC/Feather/Arrow formats
uv sync --extra dot # DOT graph import support (pydot)
uv sync --extra docker # Docker support
uv sync --extra torch_pyg # PyTorch Geometric support (also includes torch)

```

To run the tests, make sure you have an [active Memgraph instance](https://memgraph.com/docs/getting-started/install-memgraph), and execute one of the following commands:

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

See [`AGENTS.md`](https://github.com/memgraph/gqlalchemy/blob/main/AGENTS.md) in the repository for the Memgraph flags the tests expect.

To preview these docs locally, install the `docs` dependency group and start the Zensical server:

```bash
uv run --group docs zensical serve
```
