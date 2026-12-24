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

"""The Memgraph database client."""

from enum import Enum
import os
import sqlite3
from typing import List, Optional, Union

import mgclient

from gqlalchemy.connection import Connection, MemgraphConnection, _RoutedTransaction
from gqlalchemy.disk_storage import OnDiskPropertyDatabase
from gqlalchemy.exceptions import (
    GQLAlchemyError,
    GQLAlchemyFileNotFoundError,
    GQLAlchemyOnDiskPropertyDatabaseNotDefinedError,
    GQLAlchemyUniquenessConstraintError,
    database_error_handler,
)
from gqlalchemy.models import (
    Index,
    IndexType,
    MemgraphConstraintExists,
    MemgraphConstraintUnique,
    MemgraphIndex,
    MemgraphStream,
    MemgraphTrigger,
    Node,
    Relationship,
    _get_field_attrs,
    _get_model_fields,
)
from gqlalchemy.vendors.database_client import DatabaseClient
from gqlalchemy.graph_algorithms.query_modules import QueryModule
import gqlalchemy.memgraph_constants as mg_consts

__all__ = ("Memgraph",)


class MemgraphTransaction:
    """A running transaction, as returned by `SHOW TRANSACTIONS;`.

    Args:
        username: The user who started the transaction.
        transaction_id: The transaction id.
        query: The queries run in the transaction.
        metadata: The transaction metadata.
    """

    def __init__(self, username: str, transaction_id: str, query: list, metadata: dict):
        self.username = (username,)
        self.transaction_id = transaction_id
        self.query = query
        self.metadata = metadata

    def __repr__(self):
        return f"MemgraphTransaction(username={self.username}, transaction_id={self.transaction_id}, query={self.query}, metadata={self.metadata})"


class MemgraphTerminatedTransaction:
    """The result of terminating a transaction with `TERMINATE TRANSACTIONS`.

    Args:
        transaction_id: The transaction id.
        killed: Whether the transaction was terminated.
    """

    def __init__(self, transaction_id: str, killed: bool):
        self.transaction_id = transaction_id
        self.killed = killed

    def __repr__(self):
        return f"MemgraphTerminatedTransaction(transaction_id={self.transaction_id}, killed={self.killed})"


class MemgraphConstants:
    """Column names and values in the results of Memgraph's `SHOW INDEX INFO;` and `SHOW CONSTRAINT INFO;`."""

    CONSTRAINT_TYPE = "constraint type"
    EXISTS = "exists"
    LABEL = "label"
    PROPERTY = "property"
    PROPERTIES = "properties"
    UNIQUE = "unique"
    INDEX_TYPE = "index type"


class MemgraphStorageMode(Enum):
    """Memgraph storage modes."""

    IN_MEMORY_TRANSACTIONAL = "IN_MEMORY_TRANSACTIONAL"
    IN_MEMORY_ANALYTICAL = "IN_MEMORY_ANALYTICAL"
    ON_DISK_TRANSACTIONAL = "ON_DISK_TRANSACTIONAL"

    def __str__(self):
        return self.value


def create_transaction(transaction_data) -> MemgraphTransaction:
    """Creates a `MemgraphTransaction` from a row of `SHOW TRANSACTIONS;`.

    Args:
        transaction_data (dict): A result row with the `username`, `transaction_id`, `query` and `metadata` keys.

    Returns:
        The transaction.
    """
    return MemgraphTransaction(
        username=transaction_data["username"],
        transaction_id=transaction_data["transaction_id"],
        query=transaction_data["query"],
        metadata=transaction_data["metadata"],
    )


def create_terminated_transaction(transaction_data) -> MemgraphTerminatedTransaction:
    """Creates a `MemgraphTerminatedTransaction` from a row of `TERMINATE TRANSACTIONS`.

    Args:
        transaction_data (dict): A result row with the `transaction_id` and `killed` keys.

    Returns:
        The terminated transaction.
    """
    return MemgraphTerminatedTransaction(
        transaction_id=transaction_data["transaction_id"],
        killed=transaction_data["killed"],
    )


class Memgraph(DatabaseClient):
    """A client for a Memgraph database.

    The defaults of the connection arguments are read from the `MG_HOST`, `MG_PORT`, `MG_USERNAME`, `MG_PASSWORD`,
    `MG_ENCRYPT`, `MG_CLIENT_NAME` and `MG_LAZY` environment variables, and fall back to `127.0.0.1:7687` with no
    authentication.

    Args:
        host: The host name or IP address of Memgraph, or of a cluster coordinator when `routing` is `True`.
        port: The Bolt port of Memgraph (or of the coordinator).
        username: The username to authenticate with.
        password: The password to authenticate with.
        encrypted: Whether to use an encrypted (SSL) connection.
        client_name: The client name sent to Memgraph when connecting.
        lazy: Meant to turn on pymgclient's lazy connection mode, in which results are pulled only when fetched.
            Not used yet: connections always use the default mode
            ([#356](https://github.com/memgraph/gqlalchemy/issues/356)).
        routing: Whether to use client-side routing in a high-availability cluster. When `True`, `host` and `port`
            point to a coordinator, and each connection is routed to the data instance serving `access_mode`.
        access_mode: With `routing`, the instance a connection is routed to: `"WRITE"` (the main, the default) or
            `"READ"` (a replica).
        max_retries: With `routing`, how many times
            [`execute_write`][gqlalchemy.vendors.memgraph.Memgraph.execute_write] and
            [`execute_read`][gqlalchemy.vendors.memgraph.Memgraph.execute_read] retry after a transient error.
            Defaults to pymgclient's default.
        retry_backoff: With `routing`, the first delay between retries in seconds. Each retry doubles it. Defaults
            to pymgclient's default.
        retry_backoff_cap: With `routing`, the longest delay between retries in seconds. Defaults to pymgclient's
            default.

    Examples:
        Connect to a local Memgraph:

        ```python
        from gqlalchemy import Memgraph

        db = Memgraph(host="127.0.0.1", port=7687)
        db.execute("CREATE (:Person {name: 'Ada'});")
        ```

        Connect to a high-availability cluster through a coordinator:

        ```python
        db = Memgraph(host="coordinator-1", port=7687, routing=True)
        ```
    """

    def __init__(
        self,
        host: str = mg_consts.MG_HOST,
        port: int = mg_consts.MG_PORT,
        username: str = mg_consts.MG_USERNAME,
        password: str = mg_consts.MG_PASSWORD,
        encrypted: bool = mg_consts.MG_ENCRYPTED,
        client_name: str = mg_consts.MG_CLIENT_NAME,
        lazy: bool = mg_consts.MG_LAZY,
        routing: bool = False,
        access_mode: Optional[str] = None,
        max_retries: Optional[int] = None,
        retry_backoff: Optional[float] = None,
        retry_backoff_cap: Optional[float] = None,
    ):
        super().__init__(
            host=host, port=port, username=username, password=password, encrypted=encrypted, client_name=client_name
        )
        self._lazy = lazy
        self._routing = routing
        self._access_mode = access_mode
        self._max_retries = max_retries
        self._retry_backoff = retry_backoff
        self._retry_backoff_cap = retry_backoff_cap
        self._router = None
        self._on_disk_db = None

    @staticmethod
    def _convert_index_type(index_type: str) -> str:
        if index_type == "point":
            return IndexType.POINT_INDEX_TYPE
        elif index_type in ("edge-type", "edge-type+property"):
            return IndexType.EDGE_INDEX_TYPE
        elif index_type == "edge-property":
            return IndexType.EDGE_GLOBAL_INDEX_TYPE
        else:
            return IndexType.LABEL_INDEX_TYPE

    def create_index(self, index: Index) -> None:
        """Creates an index in the database.

        Creates a point, global edge, edge or label (label-property) index, depending on `index.index_type`.

        Args:
            index: The index to create.
        """
        if index.index_type == IndexType.POINT_INDEX_TYPE:
            query = f"CREATE POINT INDEX ON {index.to_cypher()};"
        elif index.index_type == IndexType.EDGE_GLOBAL_INDEX_TYPE:
            query = f"CREATE GLOBAL EDGE INDEX ON {index.to_cypher()};"
        elif index.index_type == IndexType.EDGE_INDEX_TYPE:
            query = f"CREATE EDGE INDEX ON {index.to_cypher()};"
        else:
            query = f"CREATE INDEX ON {index.to_cypher()};"
        self.execute(query)

    def drop_index(self, index: Index) -> None:
        """Drops an index from the database.

        Args:
            index: The index to drop.
        """
        if index.index_type == IndexType.POINT_INDEX_TYPE:
            query = f"DROP POINT INDEX ON {index.to_cypher()};"
        elif index.index_type == IndexType.EDGE_GLOBAL_INDEX_TYPE:
            query = f"DROP GLOBAL EDGE INDEX ON {index.to_cypher()};"
        elif index.index_type == IndexType.EDGE_INDEX_TYPE:
            query = f"DROP EDGE INDEX ON {index.to_cypher()};"
        else:
            query = f"DROP INDEX ON {index.to_cypher()};"
        self.execute(query)

    def get_indexes(self) -> List[MemgraphIndex]:
        """Returns a list of all database indexes, as listed by `SHOW INDEX INFO;`."""
        indexes = []
        for result in self.execute_and_fetch("SHOW INDEX INFO;"):
            indexes.append(
                MemgraphIndex(
                    result[MemgraphConstants.LABEL],
                    result[MemgraphConstants.PROPERTY],
                    self._convert_index_type(result[MemgraphConstants.INDEX_TYPE]),
                )
            )
        return indexes

    def ensure_indexes(self, indexes: List[MemgraphIndex]) -> None:
        """Ensures that the database indexes match the given indexes.

        Drops the indexes that aren't in `indexes` and creates the missing ones.

        Args:
            indexes: The indexes the database should have.
        """
        old_indexes = set(self.get_indexes())
        new_indexes = set(indexes)

        for obsolete_index in old_indexes.difference(new_indexes):
            self.drop_index(obsolete_index)
        for missing_index in new_indexes.difference(old_indexes):
            self.create_index(missing_index)

    def get_constraints(
        self,
    ) -> List[Union[MemgraphConstraintExists, MemgraphConstraintUnique]]:
        """Returns a list of all existence and uniqueness constraints in the database."""
        constraints: List[Union[MemgraphConstraintExists, MemgraphConstraintUnique]] = []
        for result in self.execute_and_fetch("SHOW CONSTRAINT INFO;"):
            if result[MemgraphConstants.CONSTRAINT_TYPE] == MemgraphConstants.UNIQUE:
                constraints.append(
                    MemgraphConstraintUnique(
                        result[MemgraphConstants.LABEL],
                        tuple(result[MemgraphConstants.PROPERTIES]),
                    )
                )
            elif result[MemgraphConstants.CONSTRAINT_TYPE] == MemgraphConstants.EXISTS:
                constraints.append(
                    MemgraphConstraintExists(
                        result[MemgraphConstants.LABEL],
                        result[MemgraphConstants.PROPERTIES],
                    )
                )
        return constraints

    def get_exists_constraints(
        self,
    ) -> List[MemgraphConstraintExists]:
        """Returns a list of all existence constraints in the database."""
        return [x for x in self.get_constraints() if isinstance(x, MemgraphConstraintExists)]

    def get_unique_constraints(
        self,
    ) -> List[MemgraphConstraintUnique]:
        """Returns a list of all uniqueness constraints in the database."""
        return [x for x in self.get_constraints() if isinstance(x, MemgraphConstraintUnique)]

    def new_connection(self) -> Connection:
        """Creates a new Memgraph connection with the client's connection settings."""
        args = dict(
            host=self._host,
            port=self._port,
            username=self._username,
            password=self._password,
            encrypted=self._encrypted,
            client_name=self._client_name,
            routing=self._routing,
            access_mode=self._access_mode,
        )
        return MemgraphConnection(**args)

    def _get_router(self):
        """Lazily builds and caches the long-lived routing engine (a Router).

        Raises GQLAlchemyError if this client was not created with routing=True.
        """
        if not self._routing:
            raise GQLAlchemyError(
                "Managed transactions (execute_read/execute_write) and get_routing_table() require routing=True."
            )
        if self._router is None:
            sslmode = mgclient.MG_SSLMODE_REQUIRE if self._encrypted else mgclient.MG_SSLMODE_DISABLE
            kwargs = dict(
                host=self._host,
                port=self._port,
                username=self._username,
                password=self._password,
                sslmode=sslmode,
                client_name=self._client_name,
            )
            # Forward the routing options only when set; the Router applies its
            # own defaults for anything omitted.
            optional = {
                "max_retries": self._max_retries,
                "retry_backoff": self._retry_backoff,
                "retry_backoff_cap": self._retry_backoff_cap,
            }
            kwargs.update({key: value for key, value in optional.items() if value is not None})
            self._router = mgclient.Router(**kwargs)
        return self._router

    def execute_write(self, work):
        """Runs `work(tx)` as a managed write transaction on the main.

        The router runs the work in a transaction and commits it. On a transient failover error, it refreshes the
        routing table and retries the work with capped exponential backoff (see `max_retries`, `retry_backoff` and
        `retry_backoff_cap`). Because the work may run more than once, make it idempotent (for example, use `MERGE`
        rather than `CREATE`). Requires `routing=True`.

        Args:
            work (Callable): A function that takes a transaction object with `execute` and `execute_and_fetch`
                methods and runs queries with it. It must not commit or roll back the transaction. Materialize any
                results you need (for example with `list(...)`) before returning them.

        Returns:
            (Any): The value returned by `work`.

        Raises:
            GQLAlchemyError: If the client wasn't created with `routing=True`.
            GQLAlchemyTransientError: If the work still fails with a transient error after all retries.
            GQLAlchemyDatabaseError: If the work fails with any other error.

        Examples:
            ```python
            db = Memgraph(host="coordinator-1", port=7687, routing=True)

            def add_person(tx):
                tx.execute("MERGE (:Person {name: $name})", {"name": "Ada"})

            db.execute_write(add_person)
            ```
        """
        router = self._get_router()
        return self._run_managed(router.execute_write, work)

    def execute_read(self, work):
        """Runs `work(tx)` as a managed read transaction on a replica.

        Retries transient errors the same way as
        [`execute_write`][gqlalchemy.vendors.memgraph.Memgraph.execute_write]. Requires `routing=True`.

        Args:
            work (Callable): A function that takes a transaction object with `execute` and `execute_and_fetch`
                methods and runs queries with it. Materialize any results you need (for example with `list(...)`)
                before returning them.

        Returns:
            (Any): The value returned by `work`.

        Raises:
            GQLAlchemyError: If the client wasn't created with `routing=True`.
            GQLAlchemyTransientError: If the work still fails with a transient error after all retries.
            GQLAlchemyDatabaseError: If the work fails with any other error.

        Examples:
            ```python
            db = Memgraph(host="coordinator-1", port=7687, routing=True)

            def count_people(tx):
                return list(tx.execute_and_fetch("MATCH (:Person) RETURN count(*) AS count"))[0]["count"]

            total = db.execute_read(count_people)
            ```
        """
        router = self._get_router()
        return self._run_managed(router.execute_read, work)

    @database_error_handler
    def _run_managed(self, run, work):
        return run(lambda cursor: work(_RoutedTransaction(cursor)))

    def get_routing_table(self):
        """Returns a snapshot of the cluster routing table. Requires `routing=True`.

        Returns:
            (dict): The routing table, with the `ttl`, `write` (main), `read` (replicas) and `route`
                (coordinators) entries.

        Raises:
            GQLAlchemyError: If the client wasn't created with `routing=True`.
        """
        return self._get_router().routing_table

    def create_stream(self, stream: MemgraphStream) -> None:
        """Creates a stream.

        Args:
            stream: The stream to create.
        """
        query = stream.to_cypher()
        self.execute(query)

    def start_stream(self, stream: MemgraphStream) -> None:
        """Starts a stream.

        Args:
            stream: The stream to start.
        """
        query = f"START STREAM {stream.name};"
        self.execute(query)

    def get_streams(self) -> List[str]:
        """Returns a list of all streams.

        Returns:
            The rows of `SHOW STREAMS;`, one dictionary per stream.
        """
        streams = []
        for result in self.execute_and_fetch("SHOW STREAMS;"):
            streams.append(result)
        return streams

    def drop_stream(self, stream: MemgraphStream) -> None:
        """Drops a stream.

        Args:
            stream: The stream to drop.
        """
        query = f"DROP STREAM {stream.name};"
        self.execute(query)

    def create_trigger(self, trigger: MemgraphTrigger) -> None:
        """Creates a trigger.

        Args:
            trigger: The trigger to create.
        """
        query = trigger.to_cypher()
        self.execute(query)

    def get_triggers(self) -> List[MemgraphTrigger]:
        """Returns a list of all database triggers."""
        triggers_list = list(self.execute_and_fetch("SHOW TRIGGERS;"))
        memgraph_triggers_list = []
        for trigger in triggers_list:
            event_type = trigger["event type"]
            event_object = None

            if event_type == "ANY":
                event_type = None
            elif len(event_type.split()) > 1:
                [event_object, event_type] = [part for part in event_type.split()]

            memgraph_triggers_list.append(
                MemgraphTrigger(
                    name=trigger["trigger name"],
                    event_type=event_type,
                    event_object=event_object,
                    execution_phase=trigger["phase"].split()[0],
                    statement=trigger["statement"],
                )
            )
        return memgraph_triggers_list

    def drop_trigger(self, trigger: MemgraphTrigger) -> None:
        """Drops a trigger.

        Args:
            trigger: The trigger to drop.
        """
        query = f"DROP TRIGGER {trigger.name};"
        self.execute(query)

    def drop_triggers(self) -> None:
        """Drops all triggers in the database."""
        for trigger in self.get_triggers():
            self.drop_trigger(trigger)

    def _new_connection(self) -> Connection:
        """Creates new Memgraph connection."""
        args = dict(
            host=self._host,
            port=self._port,
            username=self._username,
            password=self._password,
            encrypted=self._encrypted,
            client_name=self._client_name,
            routing=self._routing,
            access_mode=self._access_mode,
        )
        return MemgraphConnection(**args)

    def init_disk_storage(self, on_disk_db: OnDiskPropertyDatabase) -> None:
        """Attaches an on-disk property database to the client.

        Properties defined with `Field(on_disk=True)` are then saved to and loaded from it.

        Args:
            on_disk_db: The on-disk property database to use.
        """
        self.on_disk_db = on_disk_db

    def remove_on_disk_storage(self) -> None:
        """Detaches the on-disk property database from the client."""
        self.on_disk_db = None

    def save_node(self, node: Node) -> Node:
        """Saves a node to the database.

        If `node._id` is set, updates the properties of the node with that internal id. If the node has unique
        fields, updates the node that has the same unique field values. Otherwise, creates a new node with the same
        properties. Properties set to `None` are ignored. Properties defined with `Field(on_disk=True)` are saved to
        the on-disk property database.

        Args:
            node: The node to save.

        Returns:
            The saved node.

        Raises:
            GQLAlchemyUniquenessConstraintError: If the node's unique fields match more than one node.
            GQLAlchemyOnDiskPropertyDatabaseNotDefinedError: If the node has an on-disk property set and no on-disk
                property database is attached.
                The client raises it after [`remove_on_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.remove_on_disk_storage].
                If [`init_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.init_disk_storage] was never called, it raises
                `AttributeError` instead.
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

        result = self._save_node_properties_on_disk(node, result)
        return result

    def _save_node_properties_on_disk(self, node: Node, result: Node) -> Node:
        """Saves all on_disk properties to the on disk database attached to
        the database.
        """
        for field, field_definition in _get_model_fields(type(node)).items():
            value = getattr(node, field, None)
            if value is not None and _get_field_attrs(field_definition).get("on_disk"):
                if self.on_disk_db is None:
                    raise GQLAlchemyOnDiskPropertyDatabaseNotDefinedError()
                self.on_disk_db.save_node_property(result._id, field, value)
                setattr(result, field, value)

        return result

    def load_node(self, node: Node) -> Optional[Node]:
        """Loads a node from the database.

        If `node._id` is set, loads the node with that internal id. If the node has unique fields, loads the node
        with the same unique field values. Otherwise, loads the node whose properties all have the same values.
        Properties defined with `Field(on_disk=True)` are loaded from the on-disk property database.

        Args:
            node: The node to load.

        Returns:
            The node loaded from the database.

        Raises:
            GQLAlchemyError: If no matching node or more than one matching node is found.
            GQLAlchemyOnDiskPropertyDatabaseNotDefinedError: If the node has on-disk properties and no on-disk
                property database is attached.
                The client raises it after [`remove_on_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.remove_on_disk_storage].
                If [`init_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.init_disk_storage] was never called, it raises
                `AttributeError` instead.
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

        result = self._load_node_properties_on_disk(result)
        return result

    def _load_node_properties_on_disk(self, result: Node) -> Node:
        """Loads all on_disk properties from the on disk database."""
        for field, field_definition in _get_model_fields(type(result)).items():
            value = getattr(result, field, None)
            if _get_field_attrs(field_definition).get("on_disk"):
                if self.on_disk_db is None:
                    raise GQLAlchemyOnDiskPropertyDatabaseNotDefinedError()
                try:
                    new_value = self.on_disk_db.load_node_property(result._id, field)
                except sqlite3.OperationalError:
                    new_value = value
                setattr(result, field, new_value)

        return result

    def load_relationship(self, relationship: Relationship) -> Optional[Relationship]:
        """Loads a relationship from the database.

        If `relationship._id` is set, loads the relationship with that internal id. Otherwise, loads the relationship
        between `relationship._start_node_id` and `relationship._end_node_id` whose properties match all properties
        of `relationship` that aren't `None`. Properties defined with `Field(on_disk=True)` are loaded from the
        on-disk property database.

        Args:
            relationship: The relationship to load.

        Returns:
            The relationship loaded from the database.

        Raises:
            GQLAlchemyError: If no matching relationship or more than one matching relationship is found, or if
                neither the id nor the start and end node ids are set.
            GQLAlchemyOnDiskPropertyDatabaseNotDefinedError: If the relationship has on-disk properties and no
                on-disk property database is attached.
                The client raises it after [`remove_on_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.remove_on_disk_storage].
                If [`init_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.init_disk_storage] was never called, it raises
                `AttributeError` instead.
        """
        if relationship._id is not None:
            result = self.load_relationship_with_id(relationship)
        elif relationship._start_node_id is not None and relationship._end_node_id is not None:
            result = self.load_relationship_with_start_node_id_and_end_node_id(relationship)
        else:
            raise GQLAlchemyError("Can't load a relationship without a start_node_id and end_node_id.")
        result = self._load_relationship_properties_on_disk(result)
        return result

    def _load_relationship_properties_on_disk(self, result: Relationship) -> Relationship:
        """Returns the relationship with all on_disk properties loaded from
        the OnDiskPropertyDatabase.
        If there is no OnDiskPropertyDatabase set with
        Memgraph().init_disk_storage() throws a
        GQLAlchemyOnDiskPropertyDatabaseNotDefinedError.
        """
        for field, field_definition in _get_model_fields(type(result)).items():
            value = getattr(result, field, None)
            if _get_field_attrs(field_definition).get("on_disk"):
                if self.on_disk_db is None:
                    raise GQLAlchemyOnDiskPropertyDatabaseNotDefinedError()
                try:
                    new_value = self.on_disk_db.load_relationship_property(result._id, field)
                except sqlite3.OperationalError:
                    new_value = value
                setattr(result, field, new_value)

        return result

    def save_relationship(self, relationship: Relationship) -> Optional[Relationship]:
        """Saves a relationship to the database.

        If `relationship._id` is set, updates the properties of the relationship with that internal id. Otherwise,
        creates a new relationship between `relationship._start_node_id` and `relationship._end_node_id`. To update
        an existing relationship whose id you don't know, load it with `load_relationship` first. Properties defined
        with `Field(on_disk=True)` are saved to the on-disk property database.

        Args:
            relationship: The relationship to save.

        Returns:
            The saved relationship.

        Raises:
            GQLAlchemyError: If neither the id nor the start and end node ids are set.
            GQLAlchemyOnDiskPropertyDatabaseNotDefinedError: If the relationship has an on-disk property set and no
                on-disk property database is attached.
                The client raises it after [`remove_on_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.remove_on_disk_storage].
                If [`init_disk_storage`][gqlalchemy.vendors.memgraph.Memgraph.init_disk_storage] was never called, it raises
                `AttributeError` instead.
        """
        if relationship._id is not None:
            result = self.save_relationship_with_id(relationship)
        elif relationship._start_node_id is not None and relationship._end_node_id is not None:
            result = self.create_relationship(relationship)
        else:
            raise GQLAlchemyError("Can't create a relationship without start_node_id and end_node_id.")

        result = self._save_relationship_properties_on_disk(relationship, result)
        return result

    def _save_relationship_properties_on_disk(self, relationship: Relationship, result: Relationship) -> Relationship:
        """Saves on_disk relationship properties on the OnDiskPropertyDatabase
        added with Memgraph().init_disk_storage(db). If OnDiskPropertyDatabase
        is not defined raises GQLAlchemyOnDiskPropertyDatabaseNotDefinedError.
        """
        for field, field_definition in _get_model_fields(type(relationship)).items():
            value = getattr(relationship, field, None)
            if value is not None and _get_field_attrs(field_definition).get("on_disk"):
                if self.on_disk_db is None:
                    raise GQLAlchemyOnDiskPropertyDatabaseNotDefinedError()
                self.on_disk_db.save_relationship_property(result._id, field, value)
                setattr(result, field, value)

        return result

    def get_procedures(self, starts_with: Optional[str] = None, update: bool = False) -> List["QueryModule"]:
        """Returns the query module procedures available in Memgraph.

        The list of procedures (from `CALL mg.procedures()`) is fetched on the first call and cached in the
        `query_modules` attribute.

        Args:
            starts_with: If set, returns only the procedures whose name starts with this string.
            update: Whether to fetch the list of procedures again instead of using the cached one.

        Returns:
            The procedures.
        """
        if not hasattr(self, "query_modules") or update:
            results = self.execute_and_fetch("CALL mg.procedures() YIELD *;")
            self.query_modules = [QueryModule(**module_dict) for module_dict in results]

        return (
            self.query_modules
            if starts_with is None
            else [q for q in self.query_modules if q.name.startswith(starts_with)]
        )

    def add_query_module(self, file_path: str, module_name: str) -> "Memgraph":
        """Adds a Python query module to Memgraph.

        Reads the module's source from `file_path` and creates it in Memgraph with `mg.create_module_file`.
        [`with_kafka_stream`][gqlalchemy.vendors.memgraph.Memgraph.with_kafka_stream] and
        [`with_power_bi`][gqlalchemy.vendors.memgraph.Memgraph.with_power_bi] use it to load their modules.

        Args:
            file_path: The path to the Python file with the module.
            module_name: The file name of the module in Memgraph, for example `"my_module.py"`.

        Returns:
            The client itself, so calls can be chained.

        Raises:
            GQLAlchemyFileNotFoundError: If `file_path` isn't a file.
        """
        if not os.path.isfile(file_path):
            raise GQLAlchemyFileNotFoundError(path=file_path)

        file_text = open(file_path, "r").read().replace("'", '"')
        query = f"CALL mg.create_module_file('{module_name}','{file_text}') YIELD *;"
        list(self.execute_and_fetch(query))

        return self

    def with_kafka_stream(self) -> "Memgraph":
        """Adds the Kafka push-stream query module to Memgraph as `kafka_stream.py`.

        The module is read from `gqlalchemy/query_modules/push_streams/kafka.py`, relative to the current working
        directory.

        Returns:
            The client itself, so calls can be chained.

        Raises:
            GQLAlchemyFileNotFoundError: If the module file isn't found.
        """
        file_path = "gqlalchemy/query_modules/push_streams/kafka.py"
        module_name = "kafka_stream.py"

        return self.add_query_module(file_path=file_path, module_name=module_name)

    def with_power_bi(self) -> "Memgraph":
        """Adds the Power BI push-stream query module to Memgraph as `power_bi_stream.py`.

        The module is read from `gqlalchemy/query_modules/push_streams/power_bi.py`, relative to the current working
        directory.

        Returns:
            The client itself, so calls can be chained.

        Raises:
            GQLAlchemyFileNotFoundError: If the module file isn't found.
        """
        file_path = "gqlalchemy/query_modules/push_streams/power_bi.py"
        module_name = "power_bi_stream.py"

        return self.add_query_module(file_path=file_path, module_name=module_name)

    def get_storage_mode(self) -> str:
        """Returns the storage mode of the current database, for example `"IN_MEMORY_TRANSACTIONAL"`."""
        result = self.get_storage_info()
        storage_mode_value = next((item["value"] for item in result if item["storage info"] == "storage_mode"), None)
        return MemgraphStorageMode(storage_mode_value).value

    def set_storage_mode(self, storage_mode: MemgraphStorageMode) -> None:
        """Sets the storage mode of the Memgraph instance.

        Args:
            storage_mode: The storage mode to switch to.
        """
        self.execute(f"STORAGE MODE {storage_mode};")

    def get_transactions(self) -> List[MemgraphTransaction]:
        """Returns all running transactions, as listed by `SHOW TRANSACTIONS;`."""

        transactions_data = self.execute_and_fetch("SHOW TRANSACTIONS;")
        transactions = list(map(create_transaction, transactions_data))

        return transactions

    def terminate_transactions(self, transaction_ids: List[str]) -> List[MemgraphTerminatedTransaction]:
        """Terminates transactions in the database.

        Args:
            transaction_ids: The ids of the transactions to terminate.

        Returns:
            The result for each transaction, saying whether it was terminated.
        """

        query = (
            "TERMINATE TRANSACTIONS " + ", ".join([f"'{transaction_id}'" for transaction_id in transaction_ids]) + ";"
        )

        transactions_data = self.execute_and_fetch(query)

        terminated_transactions = list(map(create_terminated_transaction, transactions_data))

        return terminated_transactions

    def get_storage_info(self) -> List[dict]:
        """Returns storage information about the Memgraph instance and the current database.

        Since Memgraph 3.11, `SHOW STORAGE INFO` leaves out the rows that describe a single database.
        They are then read with `SHOW STORAGE INFO ON CURRENT DATABASE`. If both commands return a row
        with the same name, the instance-wide row is kept.

        Returns:
            One dictionary per metric, with the `storage info` (metric name) and `value` keys. The metrics include
                `name` (the current database), `vertex_count`, `edge_count`, `average_degree`, `memory_res`,
                `disk_usage`, `memory_tracked` and `storage_mode`.
        """
        instance_info = list(self.execute_and_fetch("SHOW STORAGE INFO;"))
        instance_keys = {item["storage info"] for item in instance_info}
        if "vertex_count" in instance_keys:
            return instance_info

        database_info = self.execute_and_fetch("SHOW STORAGE INFO ON CURRENT DATABASE;")
        return [item for item in database_info if item["storage info"] not in instance_keys] + instance_info

    def get_build_info(self) -> List[dict]:
        """Returns build information about the Memgraph instance, as listed by `SHOW BUILD INFO;`.

        Returns:
            One dictionary per entry, with the `build info` and `value` keys, for example `build_type` (the
                optimization level Memgraph was built with).
        """
        return list(self.execute_and_fetch("SHOW BUILD INFO;"))

    def analyze_graph(self, labels: Optional[List[str]] = None) -> List[dict]:
        """Calculates graph statistics that Memgraph uses to choose indexes, with `ANALYZE GRAPH`.

        Args:
            labels: The labels to analyze. If `None` or empty, analyzes all labels.

        Returns:
            One dictionary per index, with the keys `label`, `property`, `num estimation nodes`, `num groups`,
                `avg group size`, `chi-squared value` and `avg degree`.
        """
        if labels:
            labels_str = ", ".join([f":{label}" for label in labels])
            query = f"ANALYZE GRAPH ON LABELS {labels_str};"
        else:
            query = "ANALYZE GRAPH;"

        return list(self.execute_and_fetch(query))

    def delete_graph_statistics(self, labels: Optional[List[str]] = None) -> List[dict]:
        """Deletes the graph statistics calculated by `analyze_graph`.

        See [`analyze_graph`][gqlalchemy.vendors.memgraph.Memgraph.analyze_graph].

        Args:
            labels: The labels to delete statistics for. If `None` or empty, deletes the statistics for all labels.

        Returns:
            One dictionary per index whose statistics were deleted, with the `label` and `property` keys.
        """
        if labels:
            labels_str = ", ".join([f":{label}" for label in labels])
            query = f"ANALYZE GRAPH ON LABELS {labels_str} DELETE STATISTICS;"
        else:
            query = "ANALYZE GRAPH DELETE STATISTICS;"

        return list(self.execute_and_fetch(query))
