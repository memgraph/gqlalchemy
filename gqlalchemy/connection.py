# Copyright (c) 2016-2026 Memgraph Ltd. [https://memgraph.com]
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

"""Connections to Memgraph (through pymgclient) and Neo4j (through the Neo4j Python driver)."""

from abc import ABC, abstractmethod
from typing import Any, Dict, Iterator, Optional

import mgclient
from neo4j import GraphDatabase
from neo4j.graph import Node as Neo4jNode
from neo4j.graph import Path as Neo4jPath
from neo4j.graph import Relationship as Neo4jRelationship

from gqlalchemy.exceptions import database_error_handler, connection_handler
from gqlalchemy.models import Node, Path, Relationship

__all__ = ("Connection",)


class Connection(ABC):
    """Base class for database connections.

    Database clients such as [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] create and cache connections for you,
    so you rarely need to create one yourself.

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
        client_name: Optional[str] = None,
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.encrypted = encrypted
        self.client_name = client_name

    @abstractmethod
    def execute(self, query: str, parameters: Dict[str, Any] = {}) -> None:
        """Executes a Cypher query without returning any results.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.
        """
        pass

    @abstractmethod
    def execute_and_fetch(self, query: str, parameters: Dict[str, Any] = {}) -> Iterator[Dict[str, Any]]:
        """Executes a Cypher query and returns an iterator over its results.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.

        Returns:
            An iterator of result rows, each a dictionary that maps column names to values.
        """
        pass

    @abstractmethod
    def is_active(self) -> bool:
        """Returns `True` if the connection is active and can be used."""
        pass


class MemgraphConnection(Connection):
    """A connection to Memgraph through pymgclient.

    The connection is opened when the object is created, and is retried for up to 5 seconds.

    Args:
        host: The host name or IP address of Memgraph, or of a cluster coordinator when `routing` is `True`.
        port: The Bolt port of Memgraph (or of the coordinator).
        username: The username to authenticate with.
        password: The password to authenticate with.
        encrypted: Whether to use an encrypted (SSL) connection.
        client_name: The client name sent to Memgraph when connecting.
        lazy: Whether to use pymgclient's lazy connection mode, in which results are pulled only when fetched.
            Ignored when `routing` is `True`.
        routing: Whether to treat `host` and `port` as a high-availability cluster coordinator and route the
            connection to the data instance serving `access_mode`.
        access_mode: With `routing`, the instance to connect to: `"WRITE"` (the main, the default) or `"READ"`
            (a replica).

    Raises:
        GQLAlchemyWaitForConnectionError: If the connection can't be opened within the timeout.
    """

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        encrypted: bool,
        client_name: Optional[str] = None,
        lazy: bool = False,
        routing: bool = False,
        access_mode: Optional[str] = None,
    ):
        super().__init__(
            host=host, port=port, username=username, password=password, encrypted=encrypted, client_name=client_name
        )
        self.lazy = lazy
        self.routing = routing
        self.access_mode = access_mode
        self._connection = self._create_connection()

    @database_error_handler
    def execute(self, query: str, parameters: Dict[str, Any] = {}) -> None:
        """Executes a Cypher query without returning any results.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.

        Raises:
            GQLAlchemyTransientError: If the query fails with a transient error.
            GQLAlchemyDatabaseError: If the query fails with any other error.
        """
        cursor = self._connection.cursor()
        cursor.execute(query, parameters)
        cursor.fetchall()

    def execute_and_fetch(self, query: str, parameters: Dict[str, Any] = {}) -> Iterator[Dict[str, Any]]:
        """Executes a Cypher query and returns an iterator over its results.

        The query runs when you start iterating. Nodes, relationships and paths are converted to GQLAlchemy
        [`Node`][gqlalchemy.models.Node], [`Relationship`][gqlalchemy.models.Relationship] and
        [`Path`][gqlalchemy.models.Path] objects.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.

        Returns:
            An iterator of result rows, each a dictionary that maps column names to values.

        Raises:
            GQLAlchemyTransientError: If the query fails with a transient error, also while fetching the rows.
            GQLAlchemyDatabaseError: If the query fails with any other error, also while fetching the rows.
        """
        # Decorating this method would only guard the creation of the generator, not the calls made while iterating.
        cursor = database_error_handler(self._connection.cursor)()
        database_error_handler(cursor.execute)(query, parameters)
        fetchone = database_error_handler(cursor.fetchone)
        while True:
            row = fetchone()
            if row is None:
                break
            yield {dsc.name: _convert_memgraph_value(row[index]) for index, dsc in enumerate(cursor.description)}

    def is_active(self) -> bool:
        """Returns `True` if the connection is open and ready for a query."""
        return self._connection is not None and self._connection.status == mgclient.CONN_STATUS_READY

    @connection_handler
    def _create_connection(self) -> Connection:
        """Creates and returns a connection with Memgraph.

        When `routing` is enabled, `host` and `port` are treated as a
        cluster coordinator and the connection is routed to a data instance
        serving `access_mode` (writes to the main, reads to a replica); see
        pymgclient's `connect(routing=True, ...)`.
        """
        sslmode = mgclient.MG_SSLMODE_REQUIRE if self.encrypted else mgclient.MG_SSLMODE_DISABLE
        kwargs = dict(
            host=self.host,
            port=self.port,
            username=self.username,
            password=self.password,
            sslmode=sslmode,
            client_name=self.client_name,
        )

        if self.routing:
            kwargs["routing"] = True
            if self.access_mode is not None:
                kwargs["access_mode"] = self.access_mode
        else:
            kwargs["lazy"] = self.lazy
        connection = mgclient.connect(**kwargs)
        connection.autocommit = True
        return connection


class _RoutedTransaction:
    """The object handed to an `execute_read` / `execute_write` work function.

    Wraps the pymgclient cursor of a managed transaction and exposes the same
    `execute` / `execute_and_fetch` methods as `MemgraphConnection`,
    converting rows to gqlalchemy values. The surrounding transaction is managed
    by the router (begun, committed and retried around the work), so the work
    must not commit or roll back itself.
    """

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, query: str, parameters: Dict[str, Any] = {}) -> None:
        """Executes Cypher query without returning any results."""
        self._cursor.execute(query, parameters)

    def execute_and_fetch(self, query: str, parameters: Dict[str, Any] = {}) -> Iterator[Dict[str, Any]]:
        """Executes Cypher query and returns iterator of results."""
        self._cursor.execute(query, parameters)
        while True:
            row = self._cursor.fetchone()
            if row is None:
                break
            yield {dsc.name: _convert_memgraph_value(row[index]) for index, dsc in enumerate(self._cursor.description)}


def _convert_memgraph_value(value: Any) -> Any:
    """Converts Memgraph objects to custom Node/Relationship objects."""
    if isinstance(value, mgclient.Relationship):
        return Relationship.model_validate(
            {
                "_type": value.type,
                "_id": value.id,
                "_start_node_id": value.start_id,
                "_end_node_id": value.end_id,
                **value.properties,
            }
        )

    if isinstance(value, mgclient.Node):
        return Node.model_validate(
            {
                "_id": value.id,
                "_labels": set(value.labels),
                **value.properties,
            }
        )

    if isinstance(value, mgclient.Path):
        return Path.model_validate(
            {
                "_nodes": list([_convert_memgraph_value(node) for node in value.nodes]),
                "_relationships": list([_convert_memgraph_value(rel) for rel in value.relationships]),
            }
        )

    return value


class Neo4jConnection(Connection):
    """A connection to Neo4j through the Neo4j Python driver.

    Each query runs in its own driver session.

    Args:
        host: The host name or IP address of Neo4j.
        port: The Bolt port of Neo4j.
        username: The username to authenticate with.
        password: The password to authenticate with.
        encrypted: Whether to use an encrypted connection.
        client_name: The client name. It isn't sent to Neo4j.
        lazy: Stored on the connection, but not used.
    """

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        encrypted: bool,
        client_name: Optional[str] = None,
        lazy: bool = True,
    ):
        super().__init__(
            host=host, port=port, username=username, password=password, encrypted=encrypted, client_name=client_name
        )
        self.lazy = lazy
        self._connection = self._create_connection()

    def execute(self, query: str, parameters: Dict[str, Any] = {}) -> None:
        """Executes a Cypher query without returning any results.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.
        """
        with self._connection.session() as session:
            session.run(query, parameters)

    def execute_and_fetch(self, query: str, parameters: Dict[str, Any] = {}) -> Iterator[Dict[str, Any]]:
        """Executes a Cypher query and returns an iterator over its results.

        The query runs when you start iterating. Nodes, relationships and paths are converted to GQLAlchemy
        [`Node`][gqlalchemy.models.Node], [`Relationship`][gqlalchemy.models.Relationship] and
        [`Path`][gqlalchemy.models.Path] objects.

        Args:
            query: The Cypher query to execute.
            parameters: The query parameters, referenced in the query as `$name`.

        Returns:
            An iterator of result rows, each a dictionary that maps column names to values.
        """
        with self._connection.session() as session:
            results = session.run(query, parameters)
            columns = results.keys()
            for result in results:
                yield {column: _convert_neo4j_value(result[column]) for column in columns}

    def is_active(self) -> bool:
        """Returns `True` if the connection's driver exists."""
        return self._connection is not None

    def _create_connection(self):
        return GraphDatabase.driver(
            f"bolt://{self.host}:{self.port}", auth=(self.username, self.password), encrypted=self.encrypted
        )


def _convert_neo4j_value(value: Any) -> Any:
    """Converts Neo4j objects to custom Node/Relationship objects."""
    if isinstance(value, Neo4jRelationship):
        return Relationship.model_validate(
            {
                "_type": value.type,
                "_id": value.id,
                "_start_node_id": value.start_node.id,
                "_end_node_id": value.end_node.id,
                **dict(value.items()),
            }
        )

    if isinstance(value, Neo4jNode):
        return Node.model_validate(
            {
                "_id": value.id,
                "_labels": set(value.labels),
                **dict(value.items()),
            }
        )

    if isinstance(value, Neo4jPath):
        return Path.model_validate(
            {
                "_nodes": list([_convert_neo4j_value(node) for node in value.nodes]),
                "_relationships": list([_convert_neo4j_value(rel) for rel in value.relationships]),
            }
        )

    return value
