# Copyright (c) 2016-2023 Memgraph Ltd. [https://memgraph.com]
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Export of the graph stored in Memgraph to NetworkX and PyG graphs."""

from gqlalchemy.exceptions import raise_if_not_imported
import gqlalchemy.memgraph_constants as mg_consts
from gqlalchemy.transformations.export.transporter import Transporter
from gqlalchemy.transformations.graph_type import GraphType, raise_if_removed_graph_type
from gqlalchemy.transformations.translators.nx_translator import NxTranslator

try:
    from gqlalchemy.transformations.translators.pyg_translator import PyGTranslator
except ModuleNotFoundError:
    PyGTranslator = None


class GraphTransporter(Transporter):
    """Exports the graph stored in Memgraph to a NetworkX or PyG graph.

    Args:
        graph_type: The graph type to export to: `"NX"` for NetworkX or `"PYG"` for PyTorch Geometric
            (case-insensitive). PyG needs the `torch_pyg` extra.
        host: The Memgraph host.
        port: The Memgraph port.
        username: The username for Memgraph.
        password: The password for Memgraph.
        encrypted: Whether the connection is encrypted with SSL.
        client_name: The client name sent to Memgraph.
        lazy: Whether results are fetched lazily.

    Raises:
        ValueError: When `graph_type` is `"DGL"` or `"TFGNN"` (removed in GQLAlchemy 2.0) or isn't a
            supported graph type.
        ModuleNotFoundError: When `graph_type` is `"PYG"` and PyTorch Geometric isn't installed.

    Examples:
        Export the graph to a NetworkX graph:

        ```python
        from gqlalchemy.transformations.export.graph_transporter import GraphTransporter

        transporter = GraphTransporter("nx")
        graph = transporter.export()
        ```
    """

    def __init__(
        self,
        graph_type: str,
        host: str = mg_consts.MG_HOST,
        port: int = mg_consts.MG_PORT,
        username: str = mg_consts.MG_USERNAME,
        password: str = mg_consts.MG_PASSWORD,
        encrypted: bool = mg_consts.MG_ENCRYPTED,
        client_name: str = mg_consts.MG_CLIENT_NAME,
        lazy: bool = mg_consts.MG_LAZY,
    ) -> None:
        super().__init__()
        raise_if_removed_graph_type(graph_type)
        self.graph_type = graph_type.upper()
        if self.graph_type == GraphType.PYG.name:
            raise_if_not_imported(dependency=PyGTranslator, dependency_name="torch_geometric")
            self.translator = PyGTranslator(host, port, username, password, encrypted, client_name, lazy)
        elif self.graph_type == GraphType.NX.name:
            self.translator = NxTranslator(host, port, username, password, encrypted, client_name, lazy)
        else:
            raise ValueError("Unknown export option. Currently supported options are: PyG and NetworkX.")

    def export(self):
        """Returns the graph stored in Memgraph as a graph of the chosen type.

        Returns:
            (networkx.DiGraph | torch_geometric.data.HeteroData): A `networkx.DiGraph` for NetworkX or a
                `torch_geometric.data.HeteroData` object for PyG.
        """
        return self.translator.get_instance()
