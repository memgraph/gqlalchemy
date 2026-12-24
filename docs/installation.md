# How to install GQLAlchemy

There are two main ways of installing GQLAlchemy: with package managers such
as pip and uv, and by building it from source.

## Prerequisites

To install GQLAlchemy, you will need the following:

- **Python 3.11+**
- [`pymgclient`](https://github.com/memgraph/pymgclient):

    * Install `pymgclient` [build prerequisites](https://memgraph.github.io/pymgclient/introduction.html#build-prerequisites)
    * Install `pymgclient` via pip:

    ```bash
    pip install --user pymgclient
    ```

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
uv run pytest . -k "not slow" # If all extras installed

uv run pytest . -k "not slow and not extras" # Otherwise
```

If you’ve installed only certain extras, it’s also possible to run their associated tests:

```bash
uv run pytest . -k "arrow"
uv run pytest . -k "docker"
uv run pytest . -k "pyg"
```
