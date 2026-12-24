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
    def __init__(self, username: str, transaction_id: str, query: list, metadata: dict):
        self.username = (username,)
        self.transaction_id = transaction_id
        self.query = query
        self.metadata = metadata

    def __repr__(self):
        return f"MemgraphTransaction(username={self.username}, transaction_id={self.transaction_id}, query={self.query}, metadata={self.metadata})"


class MemgraphTerminatedTransaction:
    def __init__(self, transaction_id: str, killed: bool):
        self.transaction_id = transaction_id
        self.killed = killed

    def __repr__(self):
        return f"MemgraphTerminatedTransaction(transaction_id={self.transaction_id}, killed={self.killed})"


class MemgraphConstants:
    CONSTRAINT_TYPE = "constraint type"
    EXISTS = "exists"
    LABEL = "label"
    PROPERTY = "property"
    PROPERTIES = "properties"
    UNIQUE = "unique"
    INDEX_TYPE = "index type"


class MemgraphStorageMode(Enum):
    IN_MEMORY_TRANSACTIONAL = "IN_MEMORY_TRANSACTIONAL"
    IN_MEMORY_ANALYTICAL = "IN_MEMORY_ANALYTICAL"
    ON_DISK_TRANSACTIONAL = "ON_DISK_TRANSACTIONAL"

    def __str__(self):
        return self.value


def create_transaction(transaction_data) -> MemgraphTransaction:
    """Create a MemgraphTransaction object from transaction data.
    Args:
        transaction_data (dict): A dictionary containing transaction data.
    Returns:
        MemgraphTransaction: A MemgraphTransaction object.
    """
    return MemgraphTransaction(
        username=transaction_data["username"],
        transaction_id=transaction_data["transaction_id"],
        query=transaction_data["query"],
        metadata=transaction_data["metadata"],
    )


def create_terminated_transaction(transaction_data) -> MemgraphTerminatedTransaction:
    """Create a MemgraphTerminatedTransaction object from transaction data.
    Args:
        transaction_data (dict): A dictionary containing transaction data.
    Returns:
        MemgraphTerminatedTransaction: A MemgraphTerminatedTransaction object.
    """
    return MemgraphTerminatedTransaction(
        transaction_id=transaction_data["transaction_id"],
        killed=transaction_data["killed"],
    )


class Memgraph(DatabaseClient):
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
        """Creates an index (label or label-property type) in the database."""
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
        """Drops an index (label or label-property type) in the database."""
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
        """Returns a list of all database indexes (label and label-property types)."""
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
        """Ensures that database indexes match input indexes."""
        old_indexes = set(self.get_indexes())
        new_indexes = set(indexes)

        for obsolete_index in old_indexes.difference(new_indexes):
            self.drop_index(obsolete_index)
        for missing_index in new_indexes.difference(old_indexes):
            self.create_index(missing_index)

    def get_constraints(
        self,
    ) -> List[Union[MemgraphConstraintExists, MemgraphConstraintUnique]]:
        """Returns a list of all database constraints (label and label-property types)."""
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
        return [x for x in self.get_constraints() if isinstance(x, MemgraphConstraintExists)]

    def get_unique_constraints(
        self,
    ) -> List[MemgraphConstraintUnique]:
        return [x for x in self.get_constraints() if isinstance(x, MemgraphConstraintUnique)]

    def new_connection(self) -> Connection:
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
        """Runs ``work(tx)`` as a managed write against the main.

        The router wraps the work in a transaction, commits it, and retries
        transient failover conditions (with a routing refresh and capped
        exponential backoff). Because the work may run more than once, make it
        idempotent (e.g. ``MERGE`` rather than ``CREATE``). Requires ``routing=True``.
        """
        router = self._get_router()
        return self._run_managed(router.execute_write, work)

    def execute_read(self, work):
        """Runs ``work(tx)`` as a managed read against a replica.

        Same retry semantics as :meth:`execute_write`. Requires ``routing=True``.
        """
        router = self._get_router()
        return self._run_managed(router.execute_read, work)

    @database_error_handler
    def _run_managed(self, run, work):
        return run(lambda cursor: work(_RoutedTransaction(cursor)))

    def get_routing_table(self):
        """Returns a snapshot of the cluster routing table as a dict with
        ``ttl``, ``write``, ``read`` and ``route`` entries. Requires ``routing=True``.
        """
        return self._get_router().routing_table

    def create_stream(self, stream: MemgraphStream) -> None:
        """Create a stream."""
        query = stream.to_cypher()
        self.execute(query)

    def start_stream(self, stream: MemgraphStream) -> None:
        """Start a stream."""
        query = f"START STREAM {stream.name};"
        self.execute(query)

    def get_streams(self) -> List[str]:
        """Returns a list of all streams."""
        streams = []
        for result in self.execute_and_fetch("SHOW STREAMS;"):
            streams.append(result)
        return streams

    def drop_stream(self, stream: MemgraphStream) -> None:
        """Drop a stream."""
        query = f"DROP STREAM {stream.name};"
        self.execute(query)

    def create_trigger(self, trigger: MemgraphTrigger) -> None:
        """Creates a trigger."""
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
        """Drop a trigger."""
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
        """Adds and OnDiskPropertyDatabase to the database so that any property
        that has a Field(on_disk=True) can be stored to and loaded from
        an OnDiskPropertyDatabase.
        """
        self.on_disk_db = on_disk_db

    def remove_on_disk_storage(self) -> None:
        """Removes the OnDiskPropertyDatabase from the database."""
        self.on_disk_db = None

    def save_node(self, node: Node) -> Node:
        """Saves node to the database.
        If the node._id is not None it fetches the node with the same id from
        the database and updates it's fields.
        If the node has unique fields it fetches the nodes with the same unique
        fields from the database and updates it's fields.
        Otherwise it creates a new node with the same properties.
        Null properties are ignored.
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
            if value is not None and "on_disk" in _get_field_attrs(field_definition):
                if self.on_disk_db is None:
                    raise GQLAlchemyOnDiskPropertyDatabaseNotDefinedError()
                self.on_disk_db.save_node_property(result._id, field, value)
                setattr(result, field, value)

        return result

    def load_node(self, node: Node) -> Optional[Node]:
        """Loads a node from the database.
        If the node._id is not None it fetches the node from the database with that
        internal id.
        If the node has unique fields it fetches the node from the database with
        those unique fields set.
        Otherwise it tries to find any node in the database that has all properties
        set to exactly the same values.
        If no node is found or no properties are set it raises a GQLAlchemyError.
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
            if "on_disk" in _get_field_attrs(field_definition):
                if self.on_disk_db is None:
                    raise GQLAlchemyOnDiskPropertyDatabaseNotDefinedError()
                try:
                    new_value = self.on_disk_db.load_node_property(result._id, field)
                except sqlite3.OperationalError:
                    new_value = value
                setattr(result, field, new_value)

        return result

    def load_relationship(self, relationship: Relationship) -> Optional[Relationship]:
        """Returns a relationship loaded from the database.
        If the relationship._id is not None it fetches the relationship from
        the database that has the same internal id.
        Otherwise it returns the relationship whose relationship._start_node_id
        and relationship._end_node_id and all relationship properties that
        are not None match the relationship in the database.
        If there is no relationship like that in the database, or if there are
        multiple relationships like that in the database, throws GQLAlchemyError.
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
            if "on_disk" in _get_field_attrs(field_definition):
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
        If relationship._id is not None it finds the relationship in the database
        and updates it's properties with the values in `relationship`.
        If relationship._id is None, it creates a new relationship.
        If you want to set a relationship._id instead of creating a new
        relationship, use `load_relationship` first.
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
            if value is not None and "on_disk" in _get_field_attrs(field_definition):
                if self.on_disk_db is None:
                    raise GQLAlchemyOnDiskPropertyDatabaseNotDefinedError()
                self.on_disk_db.save_relationship_property(result._id, field, value)
                setattr(result, field, value)

        return result

    def get_procedures(self, starts_with: Optional[str] = None, update: bool = False) -> List["QueryModule"]:
        """Return query procedures.

        Maintains a list of query modules in the Memgraph object. If starts_with
        is defined then return those modules that start with starts_with string.

        Args:
            starts_with: Return those modules that start with this string.
            (Optional)
            update: Whether to update the list of modules in
            self.query_modules. (Optional)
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
        """Function for adding a query module in Python written language to Memgraph.
        Example can be found in the functions below (with_kafka_stream, with_power_bi).

        The module is synced dynamically then with the database to enable higher processing
        capabilities.

        Args:
            file_name (str): path to file containing module.
            module_name (str): name of the module.

        Returns:
            Memgraph: Memgraph object.
        """
        if not os.path.isfile(file_path):
            raise GQLAlchemyFileNotFoundError(path=file_path)

        file_text = open(file_path, "r").read().replace("'", '"')
        query = f"CALL mg.create_module_file('{module_name}','{file_text}') YIELD *;"
        list(self.execute_and_fetch(query))

        return self

    def with_kafka_stream(self) -> "Memgraph":
        """Load kafka stream query module.
        Returns:
            Memgraph: Memgraph instance
        """
        file_path = "gqlalchemy/query_modules/push_streams/kafka.py"
        module_name = "kafka_stream.py"

        return self.add_query_module(file_path=file_path, module_name=module_name)

    def with_power_bi(self) -> "Memgraph":
        """Load power_bi stream query module.
        Returns:
            Memgraph: Memgraph instance
        """
        file_path = "gqlalchemy/query_modules/push_streams/power_bi.py"
        module_name = "power_bi_stream.py"

        return self.add_query_module(file_path=file_path, module_name=module_name)

    def get_storage_mode(self) -> str:
        """Returns the storage mode of the current database."""
        result = self.get_storage_info()
        storage_mode_value = next((item["value"] for item in result if item["storage info"] == "storage_mode"), None)
        return MemgraphStorageMode(storage_mode_value).value

    def set_storage_mode(self, storage_mode: MemgraphStorageMode) -> None:
        """Sets the storage mode of the Memgraph instance."""
        self.execute(f"STORAGE MODE {storage_mode};")

    def get_transactions(self) -> List[MemgraphTransaction]:
        """Get all transactions in the database.
        Returns:
            List[MemgraphTransaction]: A list of MemgraphTransaction objects.
        """

        transactions_data = self.execute_and_fetch("SHOW TRANSACTIONS;")
        transactions = list(map(create_transaction, transactions_data))

        return transactions

    def terminate_transactions(self, transaction_ids: List[str]) -> List[MemgraphTerminatedTransaction]:
        """Terminate transactions in the database.
        Args:
            transaction_ids (List[str]): A list of transaction ids to terminate.
        Returns:
            List[MemgraphTerminatedTransaction]: A list of MemgraphTerminatedTransaction objects with info on their status.
        """

        query = (
            "TERMINATE TRANSACTIONS " + ", ".join([f"'{transaction_id}'" for transaction_id in transaction_ids]) + ";"
        )

        transactions_data = self.execute_and_fetch(query)

        terminated_transactions = list(map(create_terminated_transaction, transactions_data))

        return terminated_transactions

    def get_storage_info(self) -> List[dict]:
        """Get detailed storage information about the instance and the current database.

        Since Memgraph 3.11, `SHOW STORAGE INFO` leaves out the rows that describe a single database.
        They are then read with `SHOW STORAGE INFO ON CURRENT DATABASE`. If both commands return a row
        with the same name, the instance-wide row is kept.

        Returns:
            List[dict]: A list of dictionaries with 'storage info' and 'value' keys containing:
                - name: Current database name
                - vertex_count: Total number of stored nodes
                - edge_count: Total number of stored relationships
                - average_degree: Average number of relationships per node
                - memory_res: Non-swapped physical RAM memory used
                - disk_usage: Data directory disk space consumption
                - memory_tracked: RAM allocated and tracked by Memgraph
                - and other storage-related metrics
        """
        instance_info = list(self.execute_and_fetch("SHOW STORAGE INFO;"))
        instance_keys = {item["storage info"] for item in instance_info}
        if "vertex_count" in instance_keys:
            return instance_info

        database_info = self.execute_and_fetch("SHOW STORAGE INFO ON CURRENT DATABASE;")
        return [item for item in database_info if item["storage info"] not in instance_keys] + instance_info

    def get_build_info(self) -> List[dict]:
        """Get build information about the Memgraph instance.

        Returns:
            List[dict]: A list of dictionaries with 'build info' and 'value' keys containing:
                - build_type: The optimization level the instance was built with
        """
        return list(self.execute_and_fetch("SHOW BUILD INFO;"))

    def analyze_graph(self, labels: Optional[List[str]] = None) -> List[dict]:
        """Analyze graph to calculate statistics for better index selection.

        Calculates distribution properties of a graph to enable the database
        to select more optimal indexes and MERGE operations.

        Args:
            labels: Optional list of labels to analyze. If None, analyzes all labels.

        Returns:
            List[dict]: A list of dictionaries containing analysis results with keys:
                - label: Index's label
                - property: Index's property
                - num estimation nodes: Nodes used for estimation
                - num groups: Distinct property values
                - avg group size: Average group size per value
                - chi-squared value: Statistical distribution measure
                - avg degree: Average degree of indexed nodes
        """
        if labels:
            labels_str = ", ".join([f":{label}" for label in labels])
            query = f"ANALYZE GRAPH ON LABELS {labels_str};"
        else:
            query = "ANALYZE GRAPH;"

        return list(self.execute_and_fetch(query))

    def delete_graph_statistics(self, labels: Optional[List[str]] = None) -> List[dict]:
        """Delete graph statistics previously calculated by analyze_graph.

        Use this to reset the analysis data if you want to recalculate statistics
        after significant changes to the graph structure or data.

        Args:
            labels ``_Optional[List[str]]_``:  Optional list of labels to delete statistics for.
                If None, deletes statistics for all labels.

        Returns:
            List[dict]: A list of dictionaries containing deleted index info with keys:
                - label: The deleted index's label
                - property: The deleted index's property
        """
        if labels:
            labels_str = ", ".join([f":{label}" for label in labels])
            query = f"ANALYZE GRAPH ON LABELS {labels_str} DELETE STATISTICS;"
        else:
            query = "ANALYZE GRAPH DELETE STATISTICS;"

        return list(self.execute_and_fetch(query))
