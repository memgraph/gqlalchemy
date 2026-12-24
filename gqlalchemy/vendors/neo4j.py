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

"""The Neo4j database client."""

import os
from typing import List, Optional, Union

from gqlalchemy.connection import Connection, Neo4jConnection
from gqlalchemy.exceptions import (
    GQLAlchemyError,
    GQLAlchemyUniquenessConstraintError,
)
from gqlalchemy.models import (
    Index,
    Neo4jConstraintExists,
    Neo4jConstraintUnique,
    Neo4jIndex,
    Node,
    Relationship,
)
from gqlalchemy.vendors.database_client import DatabaseClient

__all__ = ("Neo4j",)

NEO4J_HOST = os.getenv("NEO4J_HOST", "localhost")
NEO4J_PORT = int(os.getenv("NEO4J_PORT", "7687"))
NEO4J_USERNAME = os.getenv("NEO4J_USERNAME", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "test")
NEO4J_ENCRYPTED = os.getenv("NEO4J_ENCRYPT", "false").lower() == "true"
NEO4J_CLIENT_NAME = os.getenv("NEO4J_CLIENT_NAME", "neo4j")


class Neo4jConstants:
    """Column names and values in the results of Neo4j's `SHOW INDEX;` and `SHOW CONSTRAINTS;`."""

    CONSTRAINT_TYPE = "constraint type"
    EXISTS = "exists"
    LABEL = "labelsOrTypes"
    PROPERTY = "property"
    PROPERTIES = "properties"
    UNIQUE = "unique"
    LOOKUP = "LOOKUP"
    TYPE = "type"
    UNIQUE = "UNIQUE"
    UNIQUENESS = "uniqueness"


class Neo4j(DatabaseClient):
    """A client for a Neo4j database.

    The defaults of the connection arguments are read from the `NEO4J_HOST`, `NEO4J_PORT`, `NEO4J_USERNAME`,
    `NEO4J_PASSWORD`, `NEO4J_ENCRYPT` and `NEO4J_CLIENT_NAME` environment variables, and fall back to
    `localhost:7687` with the `neo4j`/`test` credentials.

    Args:
        host: The host name or IP address of Neo4j.
        port: The Bolt port of Neo4j.
        username: The username to authenticate with.
        password: The password to authenticate with.
        encrypted: Whether to use an encrypted connection.
        client_name: The client name. It isn't sent to Neo4j.

    Examples:
        ```python
        from gqlalchemy import Neo4j

        db = Neo4j(host="localhost", port=7687, username="neo4j", password="test")
        db.execute("CREATE (:Person {name: 'Ada'});")
        ```
    """

    def __init__(
        self,
        host: str = NEO4J_HOST,
        port: int = NEO4J_PORT,
        username: str = NEO4J_USERNAME,
        password: str = NEO4J_PASSWORD,
        encrypted: bool = NEO4J_ENCRYPTED,
        client_name: str = NEO4J_CLIENT_NAME,
    ):
        super().__init__(
            host=host, port=port, username=username, password=password, encrypted=encrypted, client_name=client_name
        )
        self._cached_connection: Optional[Connection] = None

    def create_index(self, index: Index) -> None:
        """Creates an index in the database.

        Args:
            index: The index to create.
        """
        query = f"CREATE INDEX ON {index.to_cypher()};"
        self.execute(query)

    def drop_index(self, index: Index) -> None:
        """Drops an index from the database.

        Args:
            index: The index to drop.
        """
        query = f"DROP INDEX ON {index.to_cypher()};"
        self.execute(query)

    def get_indexes(self) -> List[Neo4jIndex]:
        """Returns a list of all database indexes, as listed by `SHOW INDEX;`."""
        indexes = []
        for result in self.execute_and_fetch("SHOW INDEX;"):
            indexes.append(
                Neo4jIndex(
                    (
                        result[Neo4jConstants.LABEL][0]
                        if result[Neo4jConstants.TYPE] != Neo4jConstants.LOOKUP
                        else result[Neo4jConstants.LABEL]
                    ),
                    (
                        result[Neo4jConstants.PROPERTIES][0]
                        if result[Neo4jConstants.TYPE] != Neo4jConstants.LOOKUP
                        else result[Neo4jConstants.PROPERTIES]
                    ),
                    result[Neo4jConstants.TYPE],
                    result[Neo4jConstants.UNIQUENESS],
                )
            )
        return indexes

    def ensure_indexes(self, indexes: List[Neo4jIndex]) -> None:
        """Ensures that the database indexes match the given indexes.

        Drops the indexes that aren't in `indexes` and creates the missing ones. Lookup indexes and the indexes that
        back uniqueness constraints are never dropped.

        Args:
            indexes: The indexes the database should have.
        """
        old_indexes = set(self.get_indexes())
        new_indexes = set(indexes)
        for obsolete_index in old_indexes.difference(new_indexes):
            if obsolete_index.type != Neo4jConstants.LOOKUP and obsolete_index.uniqueness != Neo4jConstants.UNIQUE:
                self.drop_index(obsolete_index)
        for missing_index in new_indexes.difference(old_indexes):
            self.create_index(missing_index)

    def get_constraints(
        self,
    ) -> List[Union[Neo4jConstraintExists, Neo4jConstraintUnique]]:
        """Returns a list of all uniqueness constraints in the database, as listed by `SHOW CONSTRAINTS;`.

        Other constraint types aren't returned.
        """
        constraints: List[Union[Neo4jConstraintExists, Neo4jConstraintUnique]] = []
        for result in self.execute_and_fetch("SHOW CONSTRAINTS;"):
            if result[Neo4jConstants.TYPE] == "UNIQUENESS":
                constraints.append(
                    Neo4jConstraintUnique(
                        result[Neo4jConstants.LABEL][0],
                        tuple(result[Neo4jConstants.PROPERTIES]),
                    )
                )
        return constraints

    def get_exists_constraints(
        self,
    ) -> List[Neo4jConstraintExists]:
        """Returns a list of all existence constraints in the database."""
        return [x for x in self.get_constraints() if isinstance(x, Neo4jConstraintExists)]

    def get_unique_constraints(
        self,
    ) -> List[Neo4jConstraintUnique]:
        """Returns a list of all uniqueness constraints in the database."""
        return [x for x in self.get_constraints() if isinstance(x, Neo4jConstraintUnique)]

    def new_connection(self) -> Connection:
        """Creates a new Neo4j connection with the client's connection settings."""
        args = dict(
            host=self._host,
            port=self._port,
            username=self._username,
            password=self._password,
            encrypted=self._encrypted,
            client_name=self._client_name,
        )
        return Neo4jConnection(**args)

    def save_node(self, node: Node) -> Node:
        """Saves a node to the database.

        If `node._id` is set, updates the properties of the node with that internal id. If the node has unique
        fields, updates the node that has the same unique field values. Otherwise, creates a new node with the same
        properties. Properties set to `None` are ignored.

        Args:
            node: The node to save.

        Returns:
            The saved node.

        Raises:
            GQLAlchemyUniquenessConstraintError: If the node's unique fields match more than one node.
        """
        result = None
        if node._id is not None:
            result = self.save_node_with_id(node)
        elif node.has_unique_fields():
            matching_nodes = list(self._get_nodes_with_unique_fields(node))
            if len(matching_nodes) > 1:
                raise GQLAlchemyUniquenessConstraintError(
                    f"Uniqueness constraints match multiple nodes: {matching_nodes}"
                )
            elif len(matching_nodes) == 1:
                node._id = matching_nodes[0]["node"]._id
                result = self.save_node_with_id(node)
            else:
                result = self.create_node(node)
        else:
            result = self.create_node(node)

        return result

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
        if node._id is not None:
            result = self.load_node_with_id(node)
        elif node.has_unique_fields():
            matching_node = self.get_variable_assume_one(
                query_result=self._get_nodes_with_unique_fields(node), variable_name="node"
            )
            result = matching_node
        else:
            result = self.load_node_with_all_properties(node)

        return result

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
        if relationship._id is not None:
            result = self.load_relationship_with_id(relationship)
        elif relationship._start_node_id is not None and relationship._end_node_id is not None:
            result = self.load_relationship_with_start_node_id_and_end_node_id(relationship)
        else:
            raise GQLAlchemyError("Can't load a relationship without a start_node_id and end_node_id.")
        return result

    def save_relationship(self, relationship: Relationship) -> Optional[Relationship]:
        """Saves a relationship to the database.

        If `relationship._id` is set, updates the properties of the relationship with that internal id. Otherwise,
        creates a new relationship between `relationship._start_node_id` and `relationship._end_node_id`. To update
        an existing relationship whose id you don't know, load it with `load_relationship` first.

        Args:
            relationship: The relationship to save.

        Returns:
            The saved relationship.

        Raises:
            GQLAlchemyError: If neither the id nor the start and end node ids are set.
        """
        if relationship._id is not None:
            result = self.save_relationship_with_id(relationship)
        elif relationship._start_node_id is not None and relationship._end_node_id is not None:
            result = self.create_relationship(relationship)
        else:
            raise GQLAlchemyError("Can't create a relationship without start_node_id and end_node_id.")

        return result
