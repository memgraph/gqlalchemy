# Copyright (c) 2016-2022 Memgraph Ltd. [https://memgraph.com]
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

"""The abstract database client that the Memgraph and Neo4j clients are built on."""

from abc import ABC, abstractmethod
from typing import Any, Dict, Iterator, List, Optional

from gqlalchemy.connection import Connection
from gqlalchemy.exceptions import GQLAlchemyError
from gqlalchemy.models import (
    Constraint,
    Index,
    Node,
    Relationship,
)


class DatabaseClient(ABC):
    """Base class for database clients.

    Implements the queries that work the same way on every supported database (running Cypher, constraints, and
    saving and loading nodes and relationships by internal id). Use one of its subclasses,
    [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] or [`Neo4j`][gqlalchemy.vendors.neo4j.Neo4j].

    Args:
        host: The host name or IP address of the database.
        port: The Bolt port of the database.
        username: The username to authenticate with.
        password: The password to authenticate with.
        encrypted: Whether to use an encrypted (SSL) connection.
        client_name: The client name sent to the database when connecting.
    """

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        encrypted: bool,
        client_name: str,
    ):
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._encrypted = encrypted
        self._client_name = client_name
        self._cached_connection: Optional[Connection] = None

    @property
    def host(self):
        """The host name or IP address of the database."""
        return self._host

    @property
    def port(self):
        """The Bolt port of the database."""
        return self._port

    def execute_and_fetch(
        self, query: str, parameters: Dict[str, Any] = {}, connection: Connection = None
    ) -> Iterator[Dict[str, Any]]:
        """Executes a Cypher query and returns an iterator over its results.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.
            connection: The connection to run the query on. Defaults to the client's cached connection.

        Returns:
            An iterator of result rows, each a dictionary that maps column names to values.
        """
        connection = connection or self._get_cached_connection()
        return connection.execute_and_fetch(query, parameters)

    def execute(self, query: str, parameters: Dict[str, Any] = {}, connection: Connection = None) -> None:
        """Executes a Cypher query without returning any results.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.
            connection: The connection to run the query on. Defaults to the client's cached connection.
        """
        connection = connection or self._get_cached_connection()
        connection.execute(query, parameters)

    @abstractmethod
    def create_index(self, index: Index) -> None:
        """Creates an index in the database.

        Args:
            index: The index to create.
        """
        pass

    @abstractmethod
    def drop_index(self, index: Index) -> None:
        """Drops an index from the database.

        Args:
            index: The index to drop.
        """
        pass

    @abstractmethod
    def get_indexes(self) -> List[Index]:
        """Returns a list of all database indexes (label and label-property types)."""
        pass

    @abstractmethod
    def ensure_indexes(self, indexes: List[Index]) -> None:
        """Ensures that the database indexes match the given indexes.

        Drops the indexes that aren't in `indexes` and creates the missing ones.

        Args:
            indexes: The indexes the database should have.
        """
        pass

    def drop_indexes(self) -> None:
        """Drops all indexes in the database."""
        self.ensure_indexes(indexes=[])

    def create_constraint(self, index: Constraint) -> None:
        """Creates a constraint in the database.

        Args:
            index: The constraint to create.
        """
        query = f"CREATE CONSTRAINT ON {index.to_cypher()};"
        self.execute(query)

    def drop_constraint(self, index: Constraint) -> None:
        """Drops a constraint from the database.

        Args:
            index: The constraint to drop.
        """
        query = f"DROP CONSTRAINT ON {index.to_cypher()};"
        self.execute(query)

    @abstractmethod
    def get_constraints(
        self,
    ) -> List[Constraint]:
        """Returns a list of all database constraints."""
        pass

    @abstractmethod
    def get_exists_constraints(
        self,
    ) -> List[Constraint]:
        """Returns a list of all existence constraints in the database."""
        pass

    @abstractmethod
    def get_unique_constraints(
        self,
    ) -> List[Constraint]:
        """Returns a list of all uniqueness constraints in the database."""
        pass

    def ensure_constraints(
        self,
        constraints: List[Constraint],
    ) -> None:
        """Ensures that the database constraints match the given constraints.

        Drops the constraints that aren't in `constraints` and creates the missing ones.

        Args:
            constraints: The constraints the database should have.
        """
        old_constraints = set(self.get_constraints())
        new_constraints = set(constraints)
        for obsolete_constraints in old_constraints.difference(new_constraints):
            self.drop_constraint(obsolete_constraints)
        for missing_constraint in new_constraints.difference(old_constraints):
            self.create_constraint(missing_constraint)

    def drop_database(self):
        """Deletes all nodes and relationships from the database."""
        self.execute("MATCH (n) DETACH DELETE n;")

    def _get_cached_connection(self) -> Connection:
        """Returns cached connection if it exists, creates it otherwise."""
        if self._cached_connection is None or not self._cached_connection.is_active():
            self._cached_connection = self.new_connection()

        return self._cached_connection

    @abstractmethod
    def new_connection(self) -> Connection:
        """Creates a new database connection."""
        pass

    def _get_nodes_with_unique_fields(self, node: Node) -> Optional[Node]:
        """Gets all nodes from the database that have any of the unique fields set to the values in `node`."""
        return self.execute_and_fetch(
            f"MATCH (node: {node._label}) WHERE {node._get_cypher_unique_fields_or_block('node')} RETURN node;"
        )

    def get_variable_assume_one(self, query_result: Iterator[Dict[str, Any]], variable_name: str) -> Any:
        """Returns the value of a variable from a query result that should have exactly one row.

        Args:
            query_result: The query result, usually returned by `execute_and_fetch`.
            variable_name: The name of the variable (column) to return.

        Returns:
            The value of `variable_name` in the only result row.

        Raises:
            GQLAlchemyError: If the result is empty, has more than one row, or doesn't contain `variable_name`.
        """
        result = next(query_result, None)
        next_result = next(query_result, None)
        if result is None:
            raise GQLAlchemyError("No result found. Result list is empty.")
        elif next_result is not None:
            raise GQLAlchemyError(
                f"One result expected, but more than one result found. First result: {result}, second result: {next_result}"
            )
        elif variable_name not in result:
            raise GQLAlchemyError(f"Variable name {variable_name} not present in result.")

        return result[variable_name]

    def create_node(self, node: Node) -> Optional[Node]:
        """Creates a node in the database from the `node` object.

        Args:
            node: The node to create.

        Returns:
            The created node, as returned by the database.

        Raises:
            GQLAlchemyError: If the query doesn't return exactly one node.
        """
        results = self.execute_and_fetch(
            f"CREATE (node:{node._label}) {node._get_cypher_set_properties('node')} RETURN node;"
        )
        return self.get_variable_assume_one(results, "node")

    @abstractmethod
    def save_node(self, node: Node) -> Node:
        """Saves a node to the database.

        If `node._id` is set, updates the properties of the node with that internal id. If the node has unique
        fields, updates the node that has the same unique field values. Otherwise, creates a new node with the same
        properties. Properties set to `None` are ignored.

        Args:
            node: The node to save.

        Returns:
            The saved node, as returned by the database.
        """
        pass

    def save_nodes(self, nodes: List[Node]) -> None:
        """Saves a list of nodes to the database and sets each node's `_id`.

        Args:
            nodes: The nodes to save.
        """
        for i in range(len(nodes)):
            nodes[i]._id = self.save_node(nodes[i])._id

    def save_node_with_id(self, node: Node) -> Optional[Node]:
        """Updates the properties of the node with the same internal id as `node`.

        Args:
            node: The node to save. Its `_id` must be set.

        Returns:
            The saved node, as returned by the database.

        Raises:
            GQLAlchemyError: If the query doesn't return exactly one node.
        """
        results = self.execute_and_fetch(
            f"MATCH (node: {node._label})"
            f" WHERE id(node) = {node._id}"
            f" {node._get_cypher_set_properties('node')}"
            f" RETURN node;"
        )

        return self.get_variable_assume_one(results, "node")

    @abstractmethod
    def load_node(self, node: Node) -> Optional[Node]:
        """Loads a node from the database.

        If `node._id` is set, loads the node with that internal id. If the node has unique fields, loads the node
        with the same unique field values. Otherwise, loads the node whose properties all have the same values.

        Args:
            node: The node to load.

        Returns:
            The node loaded from the database.

        Raises:
            GQLAlchemyError: If no matching node or more than one matching node is found.
        """
        pass

    def load_node_with_all_properties(self, node: Node) -> Optional[Node]:
        """Loads the node whose label and property values are all equal to those of `node`.

        Properties defined with `Field(on_disk=True)` are ignored because they aren't stored in the graph database.

        Args:
            node: The node to load.

        Returns:
            The node loaded from the database.

        Raises:
            GQLAlchemyError: If no matching node or more than one matching node is found.
        """
        properties_block = node._get_cypher_fields_and_block("node").strip()
        where_clause = f" WHERE {properties_block}" if properties_block else ""
        results = self.execute_and_fetch(f"MATCH (node: {node._label}){where_clause} RETURN node;")
        return self.get_variable_assume_one(results, "node")

    def load_node_with_id(self, node: Node) -> Optional[Node]:
        """Loads the node with the same internal id as `node`.

        Args:
            node: The node to load. Its `_id` must be set.

        Returns:
            The node loaded from the database.

        Raises:
            GQLAlchemyError: If no node with that id is found.
        """
        results = self.execute_and_fetch(f"MATCH (node: {node._label}) WHERE id(node) = {node._id} RETURN node;")

        return self.get_variable_assume_one(results, "node")

    @abstractmethod
    def load_relationship(self, relationship: Relationship) -> Optional[Relationship]:
        """Loads a relationship from the database.

        If `relationship._id` is set, loads the relationship with that internal id. Otherwise, loads the relationship
        between `relationship._start_node_id` and `relationship._end_node_id` whose properties match all properties
        of `relationship` that aren't `None`.

        Args:
            relationship: The relationship to load.

        Returns:
            The relationship loaded from the database.

        Raises:
            GQLAlchemyError: If no matching relationship or more than one matching relationship is found, or if
                neither the id nor the start and end node ids are set.
        """
        pass

    def load_relationship_with_id(self, relationship: Relationship) -> Optional[Relationship]:
        """Loads the relationship with the same internal id, type, and start and end nodes as `relationship`.

        Args:
            relationship: The relationship to load. Its `_id`, `_start_node_id` and `_end_node_id` must be set.

        Returns:
            The relationship loaded from the database.

        Raises:
            GQLAlchemyError: If no matching relationship or more than one matching relationship is found.
        """
        results = self.execute_and_fetch(
            f"MATCH (start_node)-[relationship: {relationship._type}]->(end_node)"
            f" WHERE id(start_node) = {relationship._start_node_id}"
            f" AND id(end_node) = {relationship._end_node_id}"
            f" AND id(relationship) = {relationship._id}"
            f" RETURN relationship;"
        )
        return self.get_variable_assume_one(results, "relationship")

    def load_relationship_with_start_node_id_and_end_node_id(
        self, relationship: Relationship
    ) -> Optional[Relationship]:
        """Loads a relationship by its start and end node ids and its properties.

        Args:
            relationship: The relationship to load. Its `_start_node_id` and `_end_node_id` must be set. All of its
                properties that aren't `None` must match.

        Returns:
            The relationship loaded from the database.

        Raises:
            GQLAlchemyError: If no matching relationship or more than one matching relationship is found.
        """
        and_block = relationship._get_cypher_fields_and_block("relationship")
        if and_block.strip():
            and_block = f" AND {and_block}"
        results = self.execute_and_fetch(
            f"MATCH (start_node)-[relationship:{relationship._type}]->(end_node)"
            f" WHERE id(start_node) = {relationship._start_node_id}"
            f" AND id(end_node) = {relationship._end_node_id}"
            f"{and_block} RETURN relationship;"
        )
        return self.get_variable_assume_one(results, "relationship")

    @abstractmethod
    def save_relationship(self, relationship: Relationship) -> Optional[Relationship]:
        """Saves a relationship to the database.

        If `relationship._id` is set, updates the properties of the relationship with that internal id. Otherwise,
        creates a new relationship between `relationship._start_node_id` and `relationship._end_node_id`. To update
        an existing relationship whose id you don't know, load it with `load_relationship` first.

        Args:
            relationship: The relationship to save.

        Returns:
            The saved relationship, as returned by the database.
        """
        pass

    def save_relationships(self, relationships: List[Relationship]) -> None:
        """Saves a list of relationships to the database and sets each relationship's `_id`.

        Args:
            relationships: The relationships to save.
        """
        for i in range(len(relationships)):
            relationships[i]._id = self.save_relationship(relationships[i])._id

    def save_relationship_with_id(self, relationship: Relationship) -> Optional[Relationship]:
        """Updates the properties of the relationship with the same internal id as `relationship`.

        Args:
            relationship: The relationship to save. Its `_id`, `_start_node_id` and `_end_node_id` must be set.

        Returns:
            The saved relationship, as returned by the database.

        Raises:
            GQLAlchemyError: If the query doesn't return exactly one relationship.
        """
        results = self.execute_and_fetch(
            f"MATCH (start_node)-[relationship: {relationship._type}]->(end_node)"
            f" WHERE id(start_node) = {relationship._start_node_id}"
            f" AND id(end_node) = {relationship._end_node_id}"
            f" AND id(relationship) = {relationship._id}"
            f"{relationship._get_cypher_set_properties('relationship')} RETURN relationship;"
        )

        return self.get_variable_assume_one(results, "relationship")

    def create_relationship(self, relationship: Relationship) -> Optional[Relationship]:
        """Creates a new relationship in the database.

        Args:
            relationship: The relationship to create. Its `_start_node_id` and `_end_node_id` must be set.

        Returns:
            The created relationship, as returned by the database.

        Raises:
            GQLAlchemyError: If the query doesn't return exactly one relationship.
        """
        results = self.execute_and_fetch(
            "MATCH (start_node), (end_node)"
            f" WHERE id(start_node) = {relationship._start_node_id}"
            f" AND id(end_node) = {relationship._end_node_id}"
            f" CREATE (start_node)-[relationship:{relationship._type}]->(end_node)"
            f"{relationship._get_cypher_set_properties('relationship')} RETURN relationship"
        )

        return self.get_variable_assume_one(results, "relationship")
