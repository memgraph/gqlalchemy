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

"""Import of NetworkX and PyG graphs, and of Graphviz DOT files, into Memgraph."""

from gqlalchemy import Memgraph
from gqlalchemy.transformations.graph_type import GraphType, raise_if_removed_graph_type
from gqlalchemy.transformations.importing.importer import Importer

from gqlalchemy.exceptions import raise_if_not_imported
import gqlalchemy.memgraph_constants as mg_consts
import networkx as nx
import json
import re
from collections import defaultdict
from typing import Any, Dict

from gqlalchemy.transformations.translators.nx_translator import NxTranslator

try:
    from gqlalchemy.transformations.translators.pyg_translator import PyGTranslator
except ModuleNotFoundError:
    PyGTranslator = None

try:
    import pydot
except ModuleNotFoundError:
    pydot = None


class GraphImporter(Importer):
    """Imports NetworkX or PyG graphs into Memgraph.

    Args:
        graph_type: The graph type to import from: `"NX"` for NetworkX or `"PYG"` for PyTorch Geometric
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
        Import a NetworkX graph:

        ```python
        import networkx as nx
        from gqlalchemy.transformations.importing.graph_importer import GraphImporter

        graph = nx.DiGraph()
        graph.add_edge(1, 2)
        importer = GraphImporter("nx")
        importer.translate(graph)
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
            raise ValueError("Unknown import option. Currently supported options are: PyG and NetworkX.")

    def translate(self, graph) -> None:
        """Translates the graph to Cypher queries and runs them in Memgraph.

        Args:
            graph (networkx.Graph | torch_geometric.data.Data | torch_geometric.data.HeteroData): The graph to
                import, of the type given by `graph_type`.
        """
        memgraph = Memgraph()
        for query in self.translator.to_cypher_queries(graph):
            memgraph.execute(query)

    def translate_dot_file(self, path: str) -> None:
        """Parses a Graphviz DOT file to a NetworkX graph and imports it into Memgraph.

        Only the first graph in the file is imported. Needs `graph_type="NX"` and the `dot` extra (pydot).

        Args:
            path: The path to the DOT file.

        Raises:
            ValueError: When the importer's graph type isn't NetworkX or the file can't be parsed.
            ModuleNotFoundError: When pydot isn't installed.
        """
        self._raise_if_not_nx_importer()
        raise_if_not_imported(dependency=pydot, dependency_name="pydot")

        pydot_graphs = pydot.graph_from_dot_file(path)
        if not pydot_graphs:
            raise ValueError("Unable to parse DOT file.")

        graph = self._normalize_dot_graph(self._graph_from_pydot(pydot_graphs[0]))
        self.translate(graph)

    def translate_dot_data(self, dot_data: str) -> None:
        """Parses Graphviz DOT content to a NetworkX graph and imports it into Memgraph.

        Only the first graph in the content is imported. Needs `graph_type="NX"` and the `dot` extra (pydot).

        Args:
            dot_data: The DOT graph content.

        Raises:
            ValueError: When the importer's graph type isn't NetworkX or the content can't be parsed.
            ModuleNotFoundError: When pydot isn't installed.
        """
        self._raise_if_not_nx_importer()
        raise_if_not_imported(dependency=pydot, dependency_name="pydot")

        pydot_graphs = pydot.graph_from_dot_data(dot_data)
        if not pydot_graphs:
            raise ValueError("Unable to parse DOT data.")

        graph = self._normalize_dot_graph(self._graph_from_pydot(pydot_graphs[0]))
        self.translate(graph)

    def _raise_if_not_nx_importer(self) -> None:
        if self.graph_type != GraphType.NX.name:
            raise ValueError("DOT import is supported only for NetworkX graph importer.")

    def _normalize_dot_graph(self, graph: nx.Graph) -> nx.Graph:
        """Enriches raw DOT graphs with stable, Cypher-friendly metadata."""
        normalized_graph = graph.__class__()
        edge_ids = defaultdict(int)
        sequence = 0

        for node_id, data in graph.nodes(data=True):
            node_properties = self._normalize_dot_properties(data)
            node_properties["dot_type"] = "node"
            node_properties["display_name"] = node_properties.get("attributes_label", str(node_id))
            node_properties["source_graph"] = "dot"
            node_properties["sequence"] = sequence
            sequence += 1
            if "id" not in node_properties:
                node_properties["id"] = self._normalize_dot_value(node_id)
            normalized_graph.add_node(node_id, **node_properties)

        for source, dest, data in graph.edges(data=True):
            edge_properties = self._normalize_dot_properties(data)
            edge_properties["dot_type"] = "edge"
            edge_properties["type"] = "DOT_EDGE"
            edge_key = f"{source}->{dest}"
            edge_index = edge_ids[edge_key]
            edge_ids[edge_key] += 1
            edge_id = edge_key if edge_index == 0 else f"{edge_key}#{edge_index}"
            edge_properties["id"] = self._normalize_dot_value(edge_id)
            edge_properties["points"] = [self._normalize_dot_value(source), self._normalize_dot_value(dest)]
            edge_properties["sequence"] = sequence
            sequence += 1
            normalized_graph.add_edge(source, dest, **edge_properties)

        return normalized_graph

    def _graph_from_pydot(self, dot_graph) -> nx.MultiDiGraph:
        """Builds a MultiDiGraph from a pydot graph."""
        graph = nx.MultiDiGraph()

        def _walk(current_graph) -> None:
            for node in current_graph.get_nodes():
                node_id = self._normalize_dot_value(node.get_name())
                # Ignore pydot/graphviz pseudo-nodes used for defaults.
                if node_id in {"", "node", "edge", "graph"}:
                    continue

                properties = self._normalize_dot_attributes(node.get_attributes() or {})
                if node_id in graph.nodes:
                    graph.nodes[node_id].update(properties)
                else:
                    graph.add_node(node_id, **properties)

            for edge in current_graph.get_edges():
                source = self._normalize_dot_value(edge.get_source())
                dest = self._normalize_dot_value(edge.get_destination())
                if not source or not dest:
                    continue

                properties = self._normalize_dot_attributes(edge.get_attributes() or {})
                graph.add_edge(source, dest, **properties)

            for subgraph in current_graph.get_subgraphs():
                _walk(subgraph)

        _walk(dot_graph)

        return graph

    def _normalize_dot_properties(self, properties: Dict[str, Any]) -> Dict[str, Any]:
        normalized_attributes = self._normalize_dot_attributes(properties)
        normalized_properties: Dict[str, Any] = dict(normalized_attributes)
        normalized_properties["attributes_json"] = json.dumps(normalized_attributes, sort_keys=True)

        for key, value in normalized_attributes.items():
            prefixed_key = f"attributes_{key}"
            while prefixed_key in normalized_properties:
                prefixed_key = f"{prefixed_key}_attribute"
            normalized_properties[prefixed_key] = value

        return normalized_properties

    def _normalize_dot_attributes(self, attributes: Dict[str, Any]) -> Dict[str, Any]:
        normalized_attributes: Dict[str, Any] = {}
        for key, value in attributes.items():
            sanitized_key = self._sanitize_property_key(key)
            unique_key = self._resolve_key_collision(sanitized_key, normalized_attributes)
            normalized_attributes[unique_key] = self._normalize_dot_value(value)
        return normalized_attributes

    @staticmethod
    def _resolve_key_collision(base_key: str, properties: Dict[str, Any]) -> str:
        unique_key = base_key
        suffix = 1
        while unique_key in properties:
            unique_key = f"{base_key}_{suffix}"
            suffix += 1
        return unique_key

    @staticmethod
    def _normalize_dot_value(value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().strip('"')
        return value

    @staticmethod
    def _sanitize_property_key(key: str) -> str:
        return re.sub(r"[^0-9A-Za-z_]", "_", key)
