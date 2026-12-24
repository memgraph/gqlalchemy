"""The graph types the translators support, and the errors for graph types removed in GQLAlchemy 2.0."""

from enum import Enum

GraphType = Enum("GraphType", ["PYG", "NX"])

# Graph types removed in GQLAlchemy 2.0, with what to use instead.
REMOVED_GRAPH_TYPES = {
    "DGL": (
        "The DGL translator was removed in GQLAlchemy 2.0 because DGL is no longer developed. "
        "Export the graph with graph_type='NX' and convert it with dgl.from_networkx(); "
        "to import a DGL graph, convert it with dgl.to_networkx() first."
    ),
    "TFGNN": (
        "The TF-GNN translator was removed in GQLAlchemy 2.0 because TensorFlow GNN is no longer developed. "
        "Use MAGE's gnn.tf_export() and gnn.tf_import() procedures instead, "
        "or gnn.pyg_export() and gnn.pyg_import() for PyG."
    ),
}


def raise_if_removed_graph_type(graph_type: str) -> None:
    """Raises a ValueError that names the replacement if `graph_type` was removed in GQLAlchemy 2.0."""
    message = REMOVED_GRAPH_TYPES.get(graph_type.upper())
    if message:
        raise ValueError(message)
