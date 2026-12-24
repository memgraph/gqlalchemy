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

"""Translation between NetworkX graphs and the graph stored in Memgraph."""

from typing import Iterator, List, Dict, Any, Union
import logging
import multiprocessing as mp

import networkx as nx
import mgclient


from gqlalchemy import Memgraph
from gqlalchemy.transformations.constants import LABEL, EDGE_TYPE, DEFAULT_EDGE_TYPE, DEFAULT_NODE_LABEL
from gqlalchemy.transformations.translators.translator import Translator
from gqlalchemy.models import Node, Relationship, MemgraphIndex
from gqlalchemy.utilities import NetworkXCypherConfig, to_cypher_labels, to_cypher_properties, to_cypher_value
from gqlalchemy.memgraph_constants import (
    MG_HOST,
    MG_PORT,
    MG_USERNAME,
    MG_PASSWORD,
    MG_ENCRYPTED,
    MG_CLIENT_NAME,
    MG_LAZY,
)


class NetworkXGraphConstants:
    """Names of the NetworkX node and edge attributes that hold labels, relationship types and ids."""

    LABELS = "labels"
    TYPE = "type"
    ID = "id"


class NetworkXCypherBuilder:
    """Builds the Cypher queries that create a NetworkX graph in Memgraph.

    Each node becomes a `CREATE` query. The node attribute `labels` (a string or a list of strings) gives
    its labels, and the other attributes become properties. A node without an `id` attribute gets its
    NetworkX node ID as the `id` property. Each edge becomes a `MATCH ... CREATE` query that matches its end
    nodes by label and `id`. The edge attribute `type` gives the relationship type (`TO` if missing), and the
    other attributes become properties.

    Args:
        config: The settings for creating indexes and handling `NaN` values.

    Raises:
        NoNetworkXConfigException: When `config` is `None`.

    Examples:
        ```python
        import networkx as nx
        from gqlalchemy.transformations.translators.nx_translator import NetworkXCypherBuilder
        from gqlalchemy.utilities import NetworkXCypherConfig

        graph = nx.DiGraph()
        graph.add_node(1, labels="Person", name="Kate")
        graph.add_node(2, labels="Person", name="Ana")
        graph.add_edge(1, 2, type="KNOWS", since=2020)
        for query in NetworkXCypherBuilder(NetworkXCypherConfig(create_index=True)).yield_queries(graph):
            print(query)
        # CREATE (:Person {name: "Kate", id: 1});
        # CREATE (:Person {name: "Ana", id: 2});
        # CREATE INDEX ON :Person(id);
        # MATCH (n:Person {id: 1}), (m:Person {id: 2}) CREATE (n)-[:KNOWS {since: 2020}]->(m);
        ```
    """

    def __init__(self, config: NetworkXCypherConfig):
        if config is None:
            raise NoNetworkXConfigException("No NetworkX configuration provided!")

        self._config = config

    def yield_queries(self, graph: nx.Graph) -> Iterator[str]:
        """Yields the Cypher queries that create the graph in Memgraph.

        The node queries come first, then the label indexes if `config.create_index` is set, and then the
        relationship queries.

        Args:
            graph: The NetworkX graph. If it's `None`, nothing is yielded.

        Yields:
            The Cypher queries.
        """
        if graph is None:
            return []

        if self._config.create_index:
            yield from self._nx_nodes_to_cypher_with_index(graph)
        else:
            yield from self._nx_nodes_to_cypher(graph)
        yield from self._nx_edges_to_cypher(graph)

    def yield_query_groups(self, graph: nx.Graph) -> List[Iterator[str]]:
        """Returns the Cypher queries that create the graph in two groups, so each group can be run in parallel.

        Args:
            graph: The NetworkX graph.

        Returns:
            Two iterators. The first yields the node queries (and the index queries if `config.create_index` is
                set), the second the relationship queries.
        """

        query_groups = []

        if self._config.create_index:
            query_groups.append(self._nx_nodes_to_cypher_with_index(graph))
        else:
            query_groups.append(self._nx_nodes_to_cypher(graph))

        query_groups.append(self._nx_edges_to_cypher(graph))

        return query_groups

    def _nx_nodes_to_cypher(self, graph: nx.Graph) -> Iterator[str]:
        """Generates Cypher queries for creating nodes."""
        for nx_id, data in graph.nodes(data=True):
            yield self._create_node(nx_id, data)

    def _nx_nodes_to_cypher_with_index(self, graph: nx.Graph) -> Iterator[str]:
        """Generates Cypher queries for creating nodes and indexes."""
        labels = set()
        for nx_id, data in graph.nodes(data=True):
            node_labels = data.get(NetworkXGraphConstants.LABELS, None)
            if isinstance(node_labels, (list, set)):
                labels |= set(node_labels)
            else:
                labels.add(node_labels)
            yield self._create_node(nx_id, data)
        labels.discard(None)
        for label in labels:
            yield self._create_index(label)

    def _nx_edges_to_cypher(self, graph: nx.Graph) -> Iterator[str]:
        """Generates Cypher queries for creating edges."""
        for n1, n2, data in graph.edges(data=True):
            from_label = graph.nodes[n1].get(NetworkXGraphConstants.LABELS, "")
            to_label = graph.nodes[n2].get(NetworkXGraphConstants.LABELS, "")

            n1_id = graph.nodes[n1].get(NetworkXGraphConstants.ID, n1)
            n2_id = graph.nodes[n2].get(NetworkXGraphConstants.ID, n2)
            yield self._create_edge(n1_id, n2_id, from_label, to_label, data)

    def _create_node(self, nx_id: int, properties: Dict[str, Any]) -> str:
        """Returns Cypher query for node creation."""
        if "id" not in properties:
            properties = {**properties, "id": nx_id}
        labels_str = to_cypher_labels(properties.get(NetworkXGraphConstants.LABELS, ""))
        properties_without_labels = {k: v for k, v in properties.items() if k != NetworkXGraphConstants.LABELS}
        properties_str = to_cypher_properties(properties_without_labels, self._config)

        return f"CREATE ({labels_str} {properties_str});"

    def _create_edge(
        self,
        from_id: Union[int, str],
        to_id: Union[int, str],
        from_label: Union[str, List[str]],
        to_label: Union[str, List[str]],
        properties: Dict[str, Any],
    ) -> str:
        """Returns Cypher query for edge creation."""
        edge_type = to_cypher_labels(properties.get(NetworkXGraphConstants.TYPE, "TO"))
        properties = {k: v for k, v in properties.items() if k != NetworkXGraphConstants.TYPE}
        properties_str = to_cypher_properties(properties, self._config)
        from_label_str = to_cypher_labels(from_label)
        to_label_str = to_cypher_labels(to_label)
        from_id_str = to_cypher_value(from_id)
        to_id_str = to_cypher_value(to_id)

        return f"MATCH (n{from_label_str} {{id: {from_id_str}}}), (m{to_label_str} {{id: {to_id_str}}}) CREATE (n)-[{edge_type} {properties_str}]->(m);"

    def _create_index(self, label: str, property: str = None):
        """Returns Cypher query for index creation."""
        index = MemgraphIndex(label, property)
        return f"CREATE INDEX ON {index.to_cypher()}(id);"


class NoNetworkXConfigException(Exception):
    """Raised when a `NetworkXCypherBuilder` is created without a configuration."""

    pass


class NxTranslator(Translator):
    """Translates between NetworkX graphs and the graph stored in Memgraph.

    When exporting (`get_instance()`), the NetworkX graph keeps the internal Memgraph IDs as node IDs, and all
    properties are stored as node and edge attributes. Labels are stored in the `label` node attribute and
    relationship types in the `type` edge attribute. When importing (`to_cypher_queries()`), the node labels
    are read from the `labels` attribute instead; see
    [`NetworkXCypherBuilder`][gqlalchemy.transformations.translators.nx_translator.NetworkXCypherBuilder].

    Args:
        host: The Memgraph host.
        port: The Memgraph port.
        username: The username for Memgraph.
        password: The password for Memgraph.
        encrypted: Whether the connection is encrypted with SSL.
        client_name: The client name sent to Memgraph.
        lazy: Whether results are fetched lazily.
    """

    def __init__(
        self,
        host: str = MG_HOST,
        port: int = MG_PORT,
        username: str = MG_USERNAME,
        password: str = MG_PASSWORD,
        encrypted: bool = MG_ENCRYPTED,
        client_name: str = MG_CLIENT_NAME,
        lazy: bool = MG_LAZY,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.encrypted = encrypted
        self.__all__ = ("nx_to_cypher", "nx_graph_to_memgraph_parallel")
        super().__init__(host, port, username, password, encrypted, client_name, lazy)

    def to_cypher_queries(self, graph: nx.Graph, config: NetworkXCypherConfig = None) -> Iterator[str]:
        """Yields the Cypher queries that create the NetworkX graph in Memgraph.

        Args:
            graph: The NetworkX graph.
            config: The settings for creating indexes and handling `NaN` values. Defaults to
                `NetworkXCypherConfig()`.

        Yields:
            The Cypher queries, built by `NetworkXCypherBuilder.yield_queries()`.
        """

        if config is None:
            config = NetworkXCypherConfig()

        builder = NetworkXCypherBuilder(config=config)

        yield from builder.yield_queries(graph)

    def nx_graph_to_memgraph_parallel(
        self,
        graph: nx.Graph,
        config: NetworkXCypherConfig = None,
    ) -> None:
        """Creates the NetworkX graph in Memgraph, running the queries in parallel processes.

        The nodes are created first and the relationships after them, each group split over half the CPU
        cores. If `config.create_index` isn't set and Memgraph has no indexes, a warning is logged because
        matching the end nodes of relationships is slow without them.

        Args:
            graph: The NetworkX graph.
            config: The settings for creating indexes and handling `NaN` values. Defaults to
                `NetworkXCypherConfig()`.
        """
        if config is None:
            config = NetworkXCypherConfig()

        builder = NetworkXCypherBuilder(config=config)
        query_groups = builder.yield_query_groups(graph)

        if not config.create_index:
            self._check_for_index_hint(
                self.host,
                self.port,
                self.username,
                self.password,
                self.encrypted,
            )

        for query_group in query_groups:
            self._start_parallel_execution(query_group)

    def _start_parallel_execution(self, queries_gen: Iterator[str]) -> None:
        num_of_processes = mp.cpu_count() // 2
        queries = list(queries_gen)
        chunk_size = len(queries) // num_of_processes
        processes = []

        for i in range(num_of_processes):
            process_queries = queries[i * chunk_size : chunk_size * (i + 1)]
            processes.append(
                mp.Process(
                    target=self._insert_queries,
                    args=(
                        process_queries,
                        self.host,
                        self.port,
                        self.username,
                        self.password,
                        self.encrypted,
                    ),
                )
            )
        for p in processes:
            p.start()
        for p in processes:
            p.join()

    def _insert_queries(
        self, queries: List[str], host: str, port: int, username: str, password: str, encrypted: bool
    ) -> None:
        """Used by multiprocess insertion of nx into memgraph, works on a chunk of queries."""
        memgraph = Memgraph(host, port, username, password, encrypted)
        while len(queries) > 0:
            try:
                query = queries.pop()
                memgraph.execute(query)
            except mgclient.DatabaseError as e:
                queries.append(query)
                logging.getLogger(__file__).warning(f"Ignoring database error: {e}")
                continue

    def _check_for_index_hint(
        self,
        host: str = "127.0.0.1",
        port: int = 7687,
        username: str = "",
        password: str = "",
        encrypted: bool = False,
    ):
        """Check if the there are indexes, if not show warnings."""
        memgraph = Memgraph(host, port, username, password, encrypted)
        indexes = memgraph.get_indexes()
        if len(indexes) == 0:
            logging.getLogger(__file__).warning(
                "Be careful you do not have any indexes set up, the queries will take longer than expected!"
            )

    def get_instance(self):
        """Returns the graph stored in Memgraph as a NetworkX graph.

        The node IDs are the internal Memgraph IDs. Properties become node and edge attributes, the labels of a
        node are joined with `:` into the `label` attribute (`NODE` if it has none), and the relationship type
        is stored in the `type` attribute. Isolated nodes are included.

        Returns:
            (networkx.DiGraph): The graph.
        """
        # Get all nodes and edges from the database (connected nodes)
        rel_results = self.get_all_edges_from_db()
        # Data structures
        graph_data = []  # List[Tuple[source_node_id, dest_node_id]]
        node_info = dict()  # Dict[id, Dict[prop: value]]
        edge_info = dict()  # Dict[(source_node_id, dest_node_id), Dict[prop: value]]

        # Parse each row from query results
        for row in rel_results:
            row_values = row.values()
            for entity in row_values:
                entity_properties = entity._properties
                if isinstance(entity, Node) and entity._id not in node_info:
                    entity_properties[LABEL] = Translator.merge_labels(entity._labels, DEFAULT_NODE_LABEL)
                    node_info[entity._id] = entity_properties
                elif isinstance(entity, Relationship):
                    entity_properties[EDGE_TYPE] = entity._type if entity._type else DEFAULT_EDGE_TYPE
                    edge_info[(entity._start_node_id, entity._end_node_id)] = entity_properties
                    graph_data.append((entity._start_node_id, entity._end_node_id))

        # Create Nx graph
        graph = nx.DiGraph(graph_data)
        nx.set_node_attributes(graph, node_info)
        nx.set_edge_attributes(graph, edge_info)
        # Process all isolated nodes
        isolated_nodes_results = self.get_all_isolated_nodes_from_db()
        for isolated_node in isolated_nodes_results:
            isolated_node = isolated_node["n"]  #
            entity_properties = isolated_node._properties
            entity_properties[LABEL] = Translator.merge_labels(isolated_node._labels, DEFAULT_NODE_LABEL)
            graph.add_node(isolated_node._id, **entity_properties)  # unpack dictionary

        return graph
