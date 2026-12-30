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

"""Import of table data (Parquet, CSV, ORC and Feather files) from the local file system, Amazon S3 or
Azure Blob Storage into Memgraph as a graph.

Rows become nodes, and foreign keys and associative tables become relationships, as described by a data
configuration. See [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter]
for its format. Reading the files needs the `arrow` extra (PyArrow).
"""

import platform
from abc import ABC, abstractmethod
from enum import Enum
from dataclasses import dataclass, field
from string import Template
from typing import List, Dict, Any, Optional, Union

import adlfs

try:
    import pyarrow.dataset as ds
except ModuleNotFoundError:
    ds = None
try:
    from pyarrow import fs
except ModuleNotFoundError:
    fs = None
from dacite import from_dict

from gqlalchemy import Memgraph
from gqlalchemy.models import (
    MemgraphIndex,
    MemgraphTrigger,
    TriggerEventObject,
    TriggerEventType,
    TriggerExecutionPhase,
)
from gqlalchemy.query_builders.memgraph_query_builder import Operator, QueryBuilder, Unwind
from gqlalchemy.transformations.importing.importer import Importer

NAME_MAPPINGS_KEY = "name_mappings"
ONE_TO_MANY_RELATIONS_KEY = "one_to_many_relations"
INDICES_KEY = "indices"
MANY_TO_MANY_RELATIONS_KEY = "many_to_many_relations"

FROM_NODE_VARIABLE_NAME = "from_node"
TO_NODE_VARIABLE_NAME = "to_node"

NODE_A = "a"
NODE_B = "b"

PARQUET_EXTENSION = "parquet"
CSV_EXTENSION = "csv"
ORC_EXTENSION = "orc"
IPC_EXTENSION = "ipc"
FEATHER_EXTENSION = "feather"
ARROW_EXTENSION = "arrow"

BLOB_ACCOUNT_NAME = "account_name"
BLOB_ACCOUNT_KEY = "account_key"
BLOB_SAS_TOKEN = "sas_token"
BLOB_CONTAINER_NAME_KEY = "container_name"

S3_REGION = "region"
S3_ACCESS_KEY = "access_key"
S3_SECRET_KEY = "secret_key"
S3_SESSION_TOKEN = "session_token"
S3_BUCKET_NAME_KEY = "bucket_name"

LOCAL_STORAGE_PATH = "local_storage_path"


@dataclass(frozen=True)
class ForeignKeyMapping:
    """Class that contains the full description of a single foreign key in a table.

    Attributes:
        column_name: Column name that holds the foreign key.
        reference_table: Name of a table from which the foreign key is taken.
        reference_key: Column name in the referenced table from which the foreign key is taken.
    """

    column_name: str
    reference_table: str
    reference_key: str


@dataclass(frozen=True)
class OneToManyMapping:
    """A foreign key in a table that becomes a relationship.

    Attributes:
        foreign_key: The foreign key.
        label: The type of the relationship.
        from_entity: Whether the relationship goes from the node of the referenced table to the node of this
            table. By default it goes from this table's node to the referenced table's node.
    """

    foreign_key: ForeignKeyMapping
    label: str
    from_entity: bool = False


@dataclass(frozen=True)
class ManyToManyMapping:
    """An associative table whose rows become relationships.

    Attributes:
        foreign_key_from: The foreign key of the relationship's start node.
        foreign_key_to: The foreign key of the relationship's end node.
        label: The type of the relationship.
        properties: The columns of the associative table to add to the relationship as properties.
    """

    foreign_key_from: ForeignKeyMapping
    foreign_key_to: ForeignKeyMapping
    label: str
    properties: Optional[List[str]] = None


Mapping = Union[List[OneToManyMapping], ManyToManyMapping]


@dataclass
class TableMapping:
    """All mappings of a single table.

    Attributes:
        table_name: The table name.
        mapping: A list of one-to-many mappings, or a many-to-many mapping for an associative table.
        indices: The columns to create indexes on.
    """

    table_name: str
    mapping: Optional[Mapping] = None
    indices: Optional[List[str]] = None


@dataclass(frozen=True)
class NameMappings:
    """The node label and property names for a table.

    Attributes:
        label: The label of the nodes created from the table. Defaults to the table name.
        column_names_mapping: Property names by column name, for columns whose property should be named
            differently.
    """

    label: Optional[str] = None
    column_names_mapping: Dict[str, str] = field(default_factory=dict)

    def get_property_name(self, column_name: str):
        """Returns the property name for a column.

        Args:
            column_name: The column name.

        Returns:
            (str): The mapped property name, or `column_name` if it isn't mapped.
        """
        return self.column_names_mapping.get(column_name, column_name)


class NameMapper:
    """Holds the name mappings of all tables.

    Args:
        mappings: The `name_mappings` part of the data configuration: a dictionary with the fields of
            [`NameMappings`][gqlalchemy.transformations.importing.loaders.NameMappings] for each table name.
    """

    def __init__(self, mappings: Dict[str, Any]) -> None:
        self._name_mappings: Dict[str, NameMappings] = {k: NameMappings(**v) for k, v in mappings.items()}

    def get_label(self, collection_name: str) -> str:
        """Returns the node label for a table.

        Args:
            collection_name: The table name.

        Returns:
            The mapped label, or `collection_name` if the table has no mapped label.

        Raises:
            KeyError: When the table has no entry in the name mappings.
        """
        label = self._name_mappings[collection_name].label

        return label if label is not None else collection_name

    def get_property_name(self, collection_name: str, column_name: str) -> str:
        """Returns the property name for a column of a table.

        Args:
            collection_name: The table name.
            column_name: The column name.

        Returns:
            The mapped property name, or `column_name` if it isn't mapped.

        Raises:
            KeyError: When the table has no entry in the name mappings.
        """
        return self._name_mappings[collection_name].get_property_name(column_name=column_name)


class FileSystemHandler(ABC):
    """Abstract base class for the file systems that table data is read from.

    Subclass it to read from another data source: pass a PyArrow or fsspec file system to the constructor and
    implement `get_path()`.

    Args:
        fs: The file system object.
    """

    def __init__(self, fs: Any) -> None:
        super().__init__()
        self._fs = fs

    @property
    def fs(self):
        """The file system object."""
        return self._fs

    @abstractmethod
    def get_path(self, collection_name: str) -> str:
        """Returns the full path of a file in the file system.

        Args:
            collection_name: The file name.

        Returns:
            The path of the file.
        """
        pass


class S3FileSystemHandler(FileSystemHandler):
    """Reads files from an Amazon S3 bucket with PyArrow.

    Args:
        bucket_name: The name of the S3 bucket to read from.
        **kwargs (Any): Passed to `pyarrow.fs.S3FileSystem`, for example `access_key` and `secret_key` (both
            required), `region` and `session_token`.

    Raises:
        KeyError: When `access_key` or `secret_key` is missing.
        ModuleNotFoundError: When PyArrow isn't installed.
    """

    def __init__(self, bucket_name: str, **kwargs):
        if S3_ACCESS_KEY not in kwargs:
            raise KeyError(f"{S3_ACCESS_KEY} is needed to connect to S3 storage")
        if S3_SECRET_KEY not in kwargs:
            raise KeyError(f"{S3_SECRET_KEY} is needed to connect to S3 storage")

        if fs is None:
            raise ModuleNotFoundError("No module named 'pyarrow'")

        super().__init__(fs=fs.S3FileSystem(**kwargs))
        self._bucket_name = bucket_name

    def get_path(self, collection_name: str) -> str:
        """Returns the path of a file in the bucket.

        Args:
            collection_name: The file name.

        Returns:
            The path, `<bucket_name>/<collection_name>`.
        """
        return f"{self._bucket_name}/{collection_name}"


class AzureBlobFileSystemHandler(FileSystemHandler):
    """Reads files from an Azure Blob Storage container with adlfs.

    Args:
        container_name: The name of the Blob container to read from.
        **kwargs (Any): Passed to `adlfs.AzureBlobFileSystem`, for example `account_name` (required) and
            `account_key` or `sas_token` (one of them is required).

    Raises:
        KeyError: When `account_name`, or both `account_key` and `sas_token`, are missing.
    """

    def __init__(self, container_name: str, **kwargs) -> None:
        if BLOB_ACCOUNT_KEY not in kwargs and BLOB_SAS_TOKEN not in kwargs:
            raise KeyError(f"{BLOB_ACCOUNT_KEY} or {BLOB_SAS_TOKEN} is needed to connect to Blob storage")
        if BLOB_ACCOUNT_NAME not in kwargs:
            raise KeyError(f"{BLOB_ACCOUNT_NAME} is needed to connect to Blob storage")

        super().__init__(fs=adlfs.AzureBlobFileSystem(**kwargs))
        self._container_name = container_name

    def get_path(self, collection_name: str) -> str:
        """Returns the path of a file in the container.

        Args:
            collection_name: The file name.

        Returns:
            The path, `<container_name>/<collection_name>`.
        """
        return f"{self._container_name}/{collection_name}"


class LocalFileSystemHandler(FileSystemHandler):
    """Reads files from the local file system with PyArrow.

    Args:
        path: The path to the directory with the files.

    Raises:
        ModuleNotFoundError: When PyArrow isn't installed.
    """

    def __init__(self, path: str) -> None:
        if fs is None:
            raise ModuleNotFoundError("No module named 'pyarrow'")

        super().__init__(fs=fs.LocalFileSystem())
        self._path = path

    def get_path(self, collection_name: str) -> str:
        """Returns the path of a file in the directory.

        Args:
            collection_name: The file name.

        Returns:
            The path, `<path>/<collection_name>`.
        """
        return f"{self._path}/{collection_name}"


class DataLoader(ABC):
    """Abstract base class for reading table rows from a file system for
    [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].

    Args:
        file_extension: The file format and extension to read, for example `parquet`.
        file_system_handler: The file system to read from.
    """

    def __init__(self, file_extension: str, file_system_handler: FileSystemHandler) -> None:
        super().__init__()
        self._file_extension = file_extension
        self._file_system_handler = file_system_handler

    @abstractmethod
    def load_data(self, collection_name: str, is_cross_table: bool = False) -> None:
        """Reads the rows of a table. Subclasses implement it.

        Args:
            collection_name: The table name.
            is_cross_table: Whether the table is an associative table.

        Raises:
            NotImplementedError: When a subclass doesn't override it.
        """
        raise NotImplementedError("Subclasses must override load_data() for use in TableToGraphImporter")


class PyArrowFileTypeEnum(Enum):
    """The file types that PyArrow can read. The lowercase name is used as the file format and extension.

    `Default` isn't a format PyArrow reads; use one of the others.
    """

    Default = 1
    Parquet = 2
    CSV = 3
    ORC = 4
    Feather = 5


class PyArrowDataLoader(DataLoader):
    """Reads table rows with PyArrow datasets.

    A table named `<collection_name>` is read from the file `<collection_name>.<extension>`, where the
    extension is the lowercase name of the file type (`parquet`, `csv`, `orc` or `feather`).

    Args:
        file_extension_enum: The file type to read.
        file_system_handler: The file system to read from.
    """

    def __init__(
        self,
        file_extension_enum: PyArrowFileTypeEnum,
        file_system_handler: FileSystemHandler,
    ) -> None:
        super().__init__(file_extension=file_extension_enum.name.lower(), file_system_handler=file_system_handler)

    def load_data(
        self, collection_name: str, is_cross_table: bool = False, columns: Optional[List[str]] = None
    ) -> None:
        """Reads the rows of a table, one at a time.

        Prints a message before and after reading.

        Args:
            collection_name: The table name, without the file extension.
            is_cross_table: Whether the table is an associative table. Only changes the printed message.
            columns: The columns to read. Defaults to all columns.

        Yields:
            (dict[str, Any]): The rows, as dictionaries of column values by column name.

        Raises:
            ModuleNotFoundError: When PyArrow isn't installed.
        """
        source = self._file_system_handler.get_path(f"{collection_name}.{self._file_extension}")
        print("Loading data from " + ("cross " if is_cross_table else "") + f"table {source}...")

        if ds is None:
            raise ModuleNotFoundError("No module named 'pyarrow'")

        dataset = ds.dataset(source=source, format=self._file_extension, filesystem=self._file_system_handler.fs)

        for batch in dataset.to_batches(
            columns=columns,
        ):
            for batch_item in batch.to_pylist():
                yield batch_item

        print("Data loaded.")


class TableToGraphImporter(Importer):
    """Translates table data to a graph and imports it into Memgraph.

    Each row of a table in `one_to_many_relations` becomes a node, and each row of a table in
    `many_to_many_relations` (an associative table) becomes a relationship. The relationships for foreign keys
    in `one_to_many_relations` are created by triggers when the nodes are created, so tables can be imported
    in any order.

    The data configuration is a dictionary, usually loaded from a YAML file, with these keys:

    - `one_to_many_relations` (required): for each table, a list of foreign keys to turn into relationships,
      with the fields of [`OneToManyMapping`][gqlalchemy.transformations.importing.loaders.OneToManyMapping].
      List every table whose rows should become nodes, with `[]` if it has no foreign keys.
    - `many_to_many_relations`: for each associative table, the fields of
      [`ManyToManyMapping`][gqlalchemy.transformations.importing.loaders.ManyToManyMapping].
    - `indices`: for each table, the columns to create label-property indexes on.
    - `name_mappings`: for each table, the fields of
      [`NameMappings`][gqlalchemy.transformations.importing.loaders.NameMappings] (the node label and
      property names to use). Give every table an entry, even an empty one, because a missing table raises a
      `KeyError` during the import.

    Args:
        data_loader: The loader that reads the table rows.
        data_configuration: The data configuration described above.
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.

    Examples:
        Import `individual.csv` and `address.csv` from a local directory, with a `LIVES_IN` relationship for
        the `add_id` foreign key:

        ```python
        from gqlalchemy.transformations.importing.loaders import CSVLocalFileSystemImporter

        data_configuration = {
            "indices": {"address": ["add_id"], "individual": ["ind_id"]},
            "name_mappings": {"individual": {"label": "INDIVIDUAL"}, "address": {"label": "ADDRESS"}},
            "one_to_many_relations": {
                "address": [],
                "individual": [
                    {
                        "foreign_key": {
                            "column_name": "add_id",
                            "reference_table": "address",
                            "reference_key": "add_id",
                        },
                        "label": "LIVES_IN",
                    }
                ],
            },
        }
        importer = CSVLocalFileSystemImporter(path="/home/user/table_data", data_configuration=data_configuration)
        importer.translate(drop_database_on_start=True)
        ```
    """

    _DIRECTION = {
        True: (NODE_A, NODE_B),
        False: (NODE_B, NODE_A),
    }

    _TriggerQueryTemplate = Template(
        Unwind(list_expression="createdVertices", variable="$node_a")
        .with_(results={"$node_a": ""})
        .where(item="$node_a", operator=Operator.LABEL_FILTER, expression="$label_2")
        .match()
        .node(labels="$label_1", variable="$node_b")
        .where(item="$node_b.$property_1", operator=Operator.EQUAL, expression="$node_a.$property_2")
        .create()
        .node(variable="$from_node")
        .to(relationship_type="$relationship_type")
        .node(variable="$to_node")
        .construct_query()
    )

    @staticmethod
    def _create_trigger_cypher_query(
        label1: str, label2: str, property1: str, property2: str, relationship_type: str, from_entity: bool
    ) -> str:
        """Creates a Cypher query for the translation trigger.

        Args:
            label1: Label of the first node.
            label2: Label of the second node.
            property1: Property of the first node.
            property2: Property of the second node.
            relationship_type: Label for the relationship that the trigger creates.
            from_entity: Indicate whether the relationship goes from or to the first entity.
        """
        from_node, to_node = TableToGraphImporter._DIRECTION[from_entity]

        return TableToGraphImporter._TriggerQueryTemplate.substitute(
            node_a=NODE_A,
            node_b=NODE_B,
            label_1=label1,
            label_2=label2,
            property_1=property1,
            property_2=property2,
            from_node=from_node,
            to_node=to_node,
            relationship_type=relationship_type,
        )

    def __init__(
        self,
        data_loader: DataLoader,
        data_configuration: Dict[str, Any],
        memgraph: Optional[Memgraph] = None,
    ) -> None:
        self._data_loader: DataLoader = data_loader
        self._memgraph: Memgraph = memgraph if memgraph is not None else Memgraph()

        self.__load_configuration(data_configuration=data_configuration)

    def translate(self, drop_database_on_start: bool = True) -> None:
        """Imports the tables into Memgraph.

        Creates the indexes and triggers, then the nodes, and then the relationships from associative tables.

        Args:
            drop_database_on_start: Whether to delete all data, indexes and triggers in Memgraph first.
        """
        if drop_database_on_start:
            self._memgraph.drop_database()
            self._memgraph.drop_indexes()
            self._memgraph.drop_triggers()

        self._create_indexes()
        self._create_triggers()

        self._load_nodes()
        self._load_cross_relationships()

    def _load_nodes(self) -> None:
        """Reads all of the data from the single table in the data source, translates it, and writes it to Memgraph."""
        for one_to_many_mapping in self._one_to_many_mappings:
            collection_name = one_to_many_mapping.table_name
            for row in self._data_loader.load_data(collection_name=collection_name):
                self._save_row_as_node(label=collection_name, row=row)

    def _load_cross_relationships(self) -> None:
        """Reads all of the data from the single associative table in the data source, translates it, and writes it to Memgraph."""
        for many_to_many_mapping in self._many_to_many_mappings:
            mapping_from = many_to_many_mapping.mapping.foreign_key_from
            mapping_to = many_to_many_mapping.mapping.foreign_key_to

            for row in self._data_loader.load_data(
                collection_name=many_to_many_mapping.table_name, is_cross_table=True
            ):
                self._save_row_as_relationship(
                    collection_name_from=mapping_from.reference_table,
                    collection_name_to=mapping_to.reference_table,
                    property_from=mapping_from.reference_key,
                    property_to=mapping_to.reference_key,
                    column_from=mapping_from.column_name,
                    column_to=mapping_to.column_name,
                    relation_label=many_to_many_mapping.mapping.label,
                    table_name=many_to_many_mapping.table_name,
                    properties=many_to_many_mapping.mapping.properties,
                    row=row,
                )

    def _create_triggers(self) -> None:
        """Creates all of the Triggers in Memgraph.

        Triggers are used as a part of speeding up the translation. Since nodes
        and relationships are written in one go, foreign keys that are represented
        as relationships might not yet be present in memgraph. When they do appear,
        triggers make sure to create the relationship at that point in time, rather
        than having hanging relationship.
        """
        for one_to_many_mapping in self._one_to_many_mappings:
            label1 = self._name_mapper.get_label(collection_name=one_to_many_mapping.table_name)
            for mapping in one_to_many_mapping.mapping:
                property1 = self._name_mapper.get_property_name(
                    collection_name=one_to_many_mapping.table_name, column_name=mapping.foreign_key.column_name
                )
                label2 = self._name_mapper.get_label(collection_name=mapping.foreign_key.reference_table)
                property2 = self._name_mapper.get_property_name(
                    collection_name=mapping.foreign_key.reference_table, column_name=mapping.foreign_key.reference_key
                )
                relationship_type = mapping.label
                from_entity = mapping.from_entity

                self._create_trigger(
                    label1=label1,
                    label2=label2,
                    property1=property1,
                    property2=property2,
                    relationship_type=relationship_type,
                    from_entity=from_entity,
                )
                self._create_trigger(
                    label1=label2,
                    label2=label1,
                    property1=property2,
                    property2=property1,
                    relationship_type=relationship_type,
                    from_entity=not from_entity,
                )

    def _create_trigger(
        self, label1: str, label2: str, property1: str, property2: str, relationship_type: str, from_entity: bool
    ) -> None:
        """Creates a translation trigger in Memgraph.

        Args:
            label1: Label of the first node.
            label2: Label of the second node.
            property1: Property of the first node.
            property2: Property of the second node.
            relationship_type: Label for the relationship that the trigger creates.
            from_entity: Indicate whether the relationship goes from or to the first entity.
        """
        trigger_name = "__".join([label1, property1, label2, property2])

        trigger = MemgraphTrigger(
            name=trigger_name,
            event_type=TriggerEventType.CREATE,
            event_object=TriggerEventObject.NODE,
            execution_phase=TriggerExecutionPhase.BEFORE,
            statement=TableToGraphImporter._create_trigger_cypher_query(
                label1, label2, property1, property2, relationship_type, from_entity
            ),
        )

        self._memgraph.create_trigger(trigger)

        print(f"Created trigger {trigger_name}")

    def _create_indexes(self) -> None:
        """Creates indices in Memgraph."""
        for one_to_many_mapping in self._one_to_many_mappings:
            collection_name = self._name_mapper.get_label(collection_name=one_to_many_mapping.table_name)
            for index in one_to_many_mapping.indices:
                new_index = self._name_mapper.get_property_name(
                    collection_name=one_to_many_mapping.table_name, column_name=index
                )
                self._memgraph.create_index(index=MemgraphIndex(collection_name, new_index))
                print(f"Created index for {collection_name} on {new_index}")

    def _save_row_as_node(
        self,
        label: str,
        row: Dict[str, Any],
    ) -> None:
        """Translates a row to a node and writes it to Memgraph.

        Args:
            label: Original label of the new node.
            row: The row that should be saved to Memgraph as a node.
        """
        (
            QueryBuilder(connection=self._memgraph)
            .create()
            .node(
                labels=self._name_mapper.get_label(collection_name=label),
                **{
                    self._name_mapper.get_property_name(collection_name=label, column_name=k): v for k, v in row.items()
                },
            )
            .execute()
        )

    def _save_row_as_relationship(
        self,
        collection_name_from: str,
        collection_name_to: str,
        property_from: str,
        property_to: str,
        column_from: str,
        column_to: str,
        relation_label: str,
        table_name: str,
        properties: Optional[List[str]],
        row: Dict[str, Any],
    ) -> None:
        """Translates a row to a relationship and writes it to Memgraph.

        Args:
            collection_name_from: Collection name of the source node.
            collection_name_to: Collection name of the destination node.
            property_from: Property of the source node.
            property_to: Property of the destination node.
            column_from: Column of the row that holds the key of the source node.
            column_to: Column of the row that holds the key of the destination node.
            relation_label: Label for the relationship.
            table_name: Name of the table used to read properties
            properties: Relationship properties to be added
            row: The row to be translated.
        """
        (
            QueryBuilder(connection=self._memgraph)
            .match()
            .node(
                labels=self._name_mapper.get_label(collection_name=collection_name_from),
                variable=NODE_A,
                **{
                    self._name_mapper.get_property_name(
                        collection_name=collection_name_from, column_name=property_from
                    ): row[column_from]
                },
            )
            .match()
            .node(
                labels=self._name_mapper.get_label(collection_name=collection_name_to),
                variable=NODE_B,
                **{
                    self._name_mapper.get_property_name(
                        collection_name=collection_name_to, column_name=property_to
                    ): row[column_to]
                },
            )
            .create()
            .node(variable=NODE_A)
            .to(
                relationship_type=relation_label,
                **{
                    self._name_mapper.get_property_name(collection_name=table_name, column_name=prop): row[prop]
                    for prop in properties or []
                },
            )
            .node(variable=NODE_B)
            .execute()
        )

    def __load_configuration(self, data_configuration: Dict[str, Any]) -> None:
        """Loads all of the configuration.

        Args:
            data_configuration: instructions to translate table to graph.
        """
        self.__load_name_mappings(data_configuration.get(NAME_MAPPINGS_KEY, {}))
        self.__load_one_to_many_mappings_and_indices(
            data_configuration[ONE_TO_MANY_RELATIONS_KEY], data_configuration.get(INDICES_KEY, {})
        )
        self.__load_many_to_many_mappings(data_configuration.get(MANY_TO_MANY_RELATIONS_KEY, {}))

    def __load_name_mappings(self, name_mappings: Dict[str, Any]) -> None:
        """Loads name mappings from the configuration."""
        self._name_mapper = NameMapper(mappings=name_mappings)

    def __load_one_to_many_mappings_and_indices(
        self, one_to_many_configuration: Dict[str, List[str]], indices: Dict[str, List[str]]
    ) -> None:
        """Loads One To Many Mappings and indices from the configuration."""
        self._one_to_many_mappings = [
            TableMapping(
                table_name=table_name,
                mapping=[from_dict(data_class=OneToManyMapping, data=relation) for relation in relations],
                indices=indices.get(table_name, {}),
            )
            for table_name, relations in one_to_many_configuration.items()
        ]

    def __load_many_to_many_mappings(self, many_to_many_configuration: Dict[str, Any]) -> None:
        """Loads Many To Many Mappings from the configuration."""
        self._many_to_many_mappings = [
            TableMapping(table_name=table_name, mapping=from_dict(data_class=ManyToManyMapping, data=relations))
            for table_name, relations in many_to_many_configuration.items()
        ]


class PyArrowImporter(TableToGraphImporter):
    """Imports table data read with PyArrow into Memgraph.

    Args:
        file_system_handler: The file system to read from.
        file_extension_enum: The file type to read.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.

    Raises:
        ValueError: When the file type is ORC on Windows, where PyArrow doesn't support it.
    """

    def __init__(
        self,
        file_system_handler: str,
        file_extension_enum: PyArrowFileTypeEnum,
        data_configuration: Dict[str, Any],
        memgraph: Optional[Memgraph] = None,
    ) -> None:
        if file_extension_enum == PyArrowFileTypeEnum.ORC and platform.system() == "Windows":
            raise ValueError("ORC filetype is currently not supported by PyArrow on Windows")

        super().__init__(
            data_loader=PyArrowDataLoader(
                file_extension_enum=file_extension_enum, file_system_handler=file_system_handler
            ),
            data_configuration=data_configuration,
            memgraph=memgraph,
        )


class PyArrowS3Importer(PyArrowImporter):
    """Imports table data from Amazon S3 into Memgraph, read with PyArrow.

    Args:
        bucket_name: The name of the S3 bucket to read from.
        file_extension_enum: The file type to read.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `pyarrow.fs.S3FileSystem`; see
            [`S3FileSystemHandler`][gqlalchemy.transformations.importing.loaders.S3FileSystemHandler].

    Raises:
        ValueError: When the file type is ORC on Windows, where PyArrow doesn't support it.
    """

    def __init__(
        self,
        bucket_name: str,
        file_extension_enum: PyArrowFileTypeEnum,
        data_configuration: Dict[str, Any],
        memgraph: Optional[Memgraph] = None,
        **kwargs,
    ) -> None:
        super().__init__(
            file_system_handler=S3FileSystemHandler(bucket_name=bucket_name, **kwargs),
            file_extension_enum=file_extension_enum,
            data_configuration=data_configuration,
            memgraph=memgraph,
        )


class PyArrowAzureBlobImporter(PyArrowImporter):
    """Imports table data from Azure Blob Storage into Memgraph, read with PyArrow.

    Args:
        container_name: The name of the Blob container to read from.
        file_extension_enum: The file type to read.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `adlfs.AzureBlobFileSystem`; see
            [`AzureBlobFileSystemHandler`][gqlalchemy.transformations.importing.loaders.AzureBlobFileSystemHandler].

    Raises:
        ValueError: When the file type is ORC on Windows, where PyArrow doesn't support it.
    """

    def __init__(
        self,
        container_name: str,
        file_extension_enum: PyArrowFileTypeEnum,
        data_configuration: Dict[str, Any],
        memgraph: Optional[Memgraph] = None,
        **kwargs,
    ) -> None:
        super().__init__(
            file_system_handler=AzureBlobFileSystemHandler(container_name=container_name, **kwargs),
            file_extension_enum=file_extension_enum,
            data_configuration=data_configuration,
            memgraph=memgraph,
        )


class PyArrowLocalFileSystemImporter(PyArrowImporter):
    """Imports table data from the local file system into Memgraph, read with PyArrow.

    Args:
        path: The path to the directory with the files.
        file_extension_enum: The file type to read.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.

    Raises:
        ValueError: When the file type is ORC on Windows, where PyArrow doesn't support it.
    """

    def __init__(
        self,
        path: str,
        file_extension_enum: PyArrowFileTypeEnum,
        data_configuration: Dict[str, Any],
        memgraph: Optional[Memgraph] = None,
    ) -> None:
        super().__init__(
            file_system_handler=LocalFileSystemHandler(path=path),
            file_extension_enum=file_extension_enum,
            data_configuration=data_configuration,
            memgraph=memgraph,
        )


class ParquetS3FileSystemImporter(PyArrowS3Importer):
    """Imports Parquet files (`<table>.parquet`) from Amazon S3 into Memgraph.

    Args:
        bucket_name: The name of the S3 bucket to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `pyarrow.fs.S3FileSystem`; see
            [`S3FileSystemHandler`][gqlalchemy.transformations.importing.loaders.S3FileSystemHandler].
    """

    def __init__(
        self, bucket_name: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            bucket_name=bucket_name,
            file_extension_enum=PyArrowFileTypeEnum.Parquet,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class CSVS3FileSystemImporter(PyArrowS3Importer):
    """Imports CSV files (`<table>.csv`) from Amazon S3 into Memgraph.

    Args:
        bucket_name: The name of the S3 bucket to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `pyarrow.fs.S3FileSystem`; see
            [`S3FileSystemHandler`][gqlalchemy.transformations.importing.loaders.S3FileSystemHandler].
    """

    def __init__(
        self, bucket_name: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            bucket_name=bucket_name,
            file_extension_enum=PyArrowFileTypeEnum.CSV,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class ORCS3FileSystemImporter(PyArrowS3Importer):
    """Imports ORC files (`<table>.orc`) from Amazon S3 into Memgraph.

    Args:
        bucket_name: The name of the S3 bucket to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `pyarrow.fs.S3FileSystem`; see
            [`S3FileSystemHandler`][gqlalchemy.transformations.importing.loaders.S3FileSystemHandler].

    Raises:
        ValueError: On Windows, where PyArrow doesn't support ORC.
    """

    def __init__(
        self, bucket_name: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            bucket_name=bucket_name,
            file_extension_enum=PyArrowFileTypeEnum.ORC,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class FeatherS3FileSystemImporter(PyArrowS3Importer):
    """Imports Feather files (`<table>.feather`) from Amazon S3 into Memgraph.

    Args:
        bucket_name: The name of the S3 bucket to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `pyarrow.fs.S3FileSystem`; see
            [`S3FileSystemHandler`][gqlalchemy.transformations.importing.loaders.S3FileSystemHandler].
    """

    def __init__(
        self, bucket_name: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            bucket_name=bucket_name,
            file_extension_enum=PyArrowFileTypeEnum.Feather,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class ParquetAzureBlobFileSystemImporter(PyArrowAzureBlobImporter):
    """Imports Parquet files (`<table>.parquet`) from Azure Blob Storage into Memgraph.

    Args:
        container_name: The name of the Blob container to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `adlfs.AzureBlobFileSystem`; see
            [`AzureBlobFileSystemHandler`][gqlalchemy.transformations.importing.loaders.AzureBlobFileSystemHandler].
    """

    def __init__(
        self, container_name: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            container_name=container_name,
            file_extension_enum=PyArrowFileTypeEnum.Parquet,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class CSVAzureBlobFileSystemImporter(PyArrowAzureBlobImporter):
    """Imports CSV files (`<table>.csv`) from Azure Blob Storage into Memgraph.

    Args:
        container_name: The name of the Blob container to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `adlfs.AzureBlobFileSystem`; see
            [`AzureBlobFileSystemHandler`][gqlalchemy.transformations.importing.loaders.AzureBlobFileSystemHandler].
    """

    def __init__(
        self, container_name: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            container_name=container_name,
            file_extension_enum=PyArrowFileTypeEnum.CSV,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class ORCAzureBlobFileSystemImporter(PyArrowAzureBlobImporter):
    """Imports ORC files (`<table>.orc`) from Azure Blob Storage into Memgraph.

    Args:
        container_name (str): The name of the Blob container to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `adlfs.AzureBlobFileSystem`; see
            [`AzureBlobFileSystemHandler`][gqlalchemy.transformations.importing.loaders.AzureBlobFileSystemHandler].

    Raises:
        ValueError: On Windows, where PyArrow doesn't support ORC.
    """

    def __init__(
        self, container_name, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            container_name=container_name,
            file_extension_enum=PyArrowFileTypeEnum.ORC,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class FeatherAzureBlobFileSystemImporter(PyArrowAzureBlobImporter):
    """Imports Feather files (`<table>.feather`) from Azure Blob Storage into Memgraph.

    Args:
        container_name (str): The name of the Blob container to read from.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
        **kwargs (Any): Passed to `adlfs.AzureBlobFileSystem`; see
            [`AzureBlobFileSystemHandler`][gqlalchemy.transformations.importing.loaders.AzureBlobFileSystemHandler].
    """

    def __init__(
        self, container_name, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None, **kwargs
    ) -> None:
        super().__init__(
            container_name=container_name,
            file_extension_enum=PyArrowFileTypeEnum.Feather,
            data_configuration=data_configuration,
            memgraph=memgraph,
            **kwargs,
        )


class ParquetLocalFileSystemImporter(PyArrowLocalFileSystemImporter):
    """Imports Parquet files (`<table>.parquet`) from the local file system into Memgraph.

    Args:
        path: The path to the directory with the files.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
    """

    def __init__(self, path: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None) -> None:
        super().__init__(
            path=path,
            file_extension_enum=PyArrowFileTypeEnum.Parquet,
            data_configuration=data_configuration,
            memgraph=memgraph,
        )


class CSVLocalFileSystemImporter(PyArrowLocalFileSystemImporter):
    """Imports CSV files (`<table>.csv`) from the local file system into Memgraph.

    Args:
        path: The path to the directory with the files.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
    """

    def __init__(self, path: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None) -> None:
        super().__init__(
            path=path,
            file_extension_enum=PyArrowFileTypeEnum.CSV,
            data_configuration=data_configuration,
            memgraph=memgraph,
        )


class ORCLocalFileSystemImporter(PyArrowLocalFileSystemImporter):
    """Imports ORC files (`<table>.orc`) from the local file system into Memgraph.

    Args:
        path: The path to the directory with the files.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.

    Raises:
        ValueError: On Windows, where PyArrow doesn't support ORC.
    """

    def __init__(self, path: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None) -> None:
        super().__init__(
            path=path,
            file_extension_enum=PyArrowFileTypeEnum.ORC,
            data_configuration=data_configuration,
            memgraph=memgraph,
        )


class FeatherLocalFileSystemImporter(PyArrowLocalFileSystemImporter):
    """Imports Feather files (`<table>.feather`) from the local file system into Memgraph.

    Args:
        path: The path to the directory with the files.
        data_configuration: The data configuration; see
            [`TableToGraphImporter`][gqlalchemy.transformations.importing.loaders.TableToGraphImporter].
        memgraph: The Memgraph connection to import into. Defaults to `Memgraph()`.
    """

    def __init__(self, path: str, data_configuration: Dict[str, Any], memgraph: Optional[Memgraph] = None) -> None:
        super().__init__(
            path=path,
            file_extension_enum=PyArrowFileTypeEnum.Feather,
            data_configuration=data_configuration,
            memgraph=memgraph,
        )
