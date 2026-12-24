import pytest

from gqlalchemy.transformations.export.graph_transporter import GraphTransporter


@pytest.mark.extras
@pytest.mark.pyg
def test_export_pyg():
    PyGTranslator = pytest.importorskip("gqlalchemy.transformations.translators.pyg_translator").PyGTranslator

    transporter = GraphTransporter(graph_type="pyG")
    assert isinstance(transporter.translator, PyGTranslator)
    transporter.export()  # even with empty graph we should check that something doesn't fail


def test_export_nx():
    from gqlalchemy.transformations.translators.nx_translator import NxTranslator

    transporter = GraphTransporter(graph_type="Nx")
    assert isinstance(transporter.translator, NxTranslator)
    transporter.export()  # even with empty graph we should check that something doesn't fail


@pytest.mark.parametrize(
    "graph_type, replacement",
    [
        ("DGL", "dgl.from_networkx"),
        ("dgl", "dgl.from_networkx"),
        ("TFGNN", "gnn.tf_export"),
        ("tfgnn", "gnn.tf_export"),
    ],
)
def test_export_removed_graph_type(graph_type, replacement):
    with pytest.raises(ValueError, match="removed in GQLAlchemy 2.0") as exc_info:
        GraphTransporter(graph_type=graph_type)
    assert replacement in str(exc_info.value)


def test_export_unknown_graph_type():
    with pytest.raises(ValueError, match="Unknown export option"):
        GraphTransporter(graph_type="unknown")
