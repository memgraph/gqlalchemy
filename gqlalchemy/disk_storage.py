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

"""On-disk storage for node and relationship properties defined with `Field(on_disk=True)`."""

import sqlite3
import contextlib
from abc import ABC
from typing import Any, List, Optional, Sequence


class OnDiskPropertyDatabase(ABC):
    """Base class for databases that store node and relationship properties on disk.

    Attach one to a [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client with `Memgraph.init_disk_storage` to
    store the properties defined with `Field(on_disk=True)` in it. The methods of this class do nothing; subclasses
    implement them.
    """

    def save_node_property(self, node_id: int, property_name: str, property_value: str) -> None:
        """Saves a node property to the on-disk database.

        Args:
            node_id: The internal ID of the node.
            property_name: The name of the property.
            property_value: The value of the property.
        """
        pass

    def load_node_property(self, node_id: int, property_name: str, property_value: str) -> Optional[str]:
        """Loads a node property from the on-disk database.

        Args:
            node_id: The internal ID of the node.
            property_name: The name of the property.
            property_value: Unused.

        Returns:
            The value of the property, or `None` if it isn't stored.
        """
        pass

    def delete_node_property(self, node_id: int, property_name: str, property_value: str) -> None:
        """Deletes a node property from the on-disk database.

        Args:
            node_id: The internal ID of the node.
            property_name: The name of the property.
            property_value: Unused.
        """
        pass

    def save_relationship_property(self, relationship_id: int, property_name: str, property_value: str) -> None:
        """Saves a relationship property to the on-disk database.

        Args:
            relationship_id: The internal ID of the relationship.
            property_name: The name of the property.
            property_value: The value of the property.
        """
        pass

    def load_relationship_property(
        self, relationship_id: int, property_name: str, property_value: str
    ) -> Optional[str]:
        """Loads a relationship property from the on-disk database.

        Args:
            relationship_id: The internal ID of the relationship.
            property_name: The name of the property.
            property_value: Unused.

        Returns:
            The value of the property, or `None` if it isn't stored.
        """
        pass

    def delete_relationship_property(self, node_id: int, property_name: str, property_value: str) -> None:
        """Deletes a relationship property from the on-disk database.

        Args:
            node_id: The internal ID of the relationship.
            property_name: The name of the property.
            property_value: Unused.
        """
        pass

    def drop_database(self) -> None:
        """Deletes all properties from the on-disk database."""
        pass


class SQLitePropertyDatabase(OnDiskPropertyDatabase):
    """An on-disk property database stored in an SQLite file.

    Creates the `node_properties` and `relationship_properties` tables if they don't exist. Property values are
    stored as text.

    Args:
        database_path: The path of the SQLite database file. It's created if it doesn't exist.
        memgraph: A [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client to attach the database to with
            `Memgraph.init_disk_storage`.

    Example:
        ```python
        from typing import Optional

        from gqlalchemy import Field, Memgraph, Node, SQLitePropertyDatabase

        db = Memgraph()
        SQLitePropertyDatabase("on_disk.db", db)

        class User(Node):
            id: int = Field(unique=True, db=db)
            bio: Optional[str] = Field(default=None, on_disk=True)
        ```
    """

    def __init__(self, database_path: str, memgraph: "Memgraph" = None):  # noqa F821
        self.database_name = database_path
        self._create_node_property_table()
        self._create_relationship_property_table()
        if memgraph is not None:
            memgraph.init_disk_storage(self)

    def execute_query(self, query: str, parameters: Sequence[Any] = ()) -> List[str]:
        """Executes an SQL query on the SQLite database and commits it.

        Args:
            query: The SQL query.
            parameters: The values of the `?` placeholders in the query.

        Returns:
            The rows of the result, as returned by `sqlite3`'s `fetchall` (a list of tuples).
        """
        with contextlib.closing(sqlite3.connect(self.database_name)) as conn:
            with conn:  # autocommit changes
                with contextlib.closing(conn.cursor()) as cursor:
                    cursor.execute(query, parameters)
                    return cursor.fetchall()

    def _create_node_property_table(self) -> None:
        """Creates a node property SQL table."""
        self.execute_query(
            "CREATE TABLE IF NOT EXISTS node_properties ("
            "node_id integer NOT NULL,"
            "property_name text NOT NULL,"
            "property_value text NOT NULL,"
            "PRIMARY KEY (node_id, property_name)"
            ");"
        )

    def _create_relationship_property_table(self) -> None:
        """Creates a relationship property SQL table."""
        self.execute_query(
            "CREATE TABLE IF NOT EXISTS relationship_properties ("
            "relationship_id integer NOT NULL,"
            "property_name text NOT NULL,"
            "property_value text NOT NULL,"
            "PRIMARY KEY (relationship_id, property_name)"
            ");"
        )

    def drop_database(self) -> None:
        """Deletes all node and relationship properties."""
        self.execute_query("DELETE FROM node_properties;")
        self.execute_query("DELETE FROM relationship_properties;")

    def save_node_property(self, node_id: int, property_name: str, property_value: str) -> None:
        """Saves a node property, replacing the stored value if there is one.

        Args:
            node_id: The internal ID of the node.
            property_name: The name of the property.
            property_value: The value of the property.
        """
        self.execute_query(
            "INSERT INTO node_properties (node_id, property_name, property_value) "
            "VALUES(?, ?, ?) "
            "ON CONFLICT(node_id, property_name) "
            "DO UPDATE SET property_value=excluded.property_value;",
            (node_id, property_name, str(property_value)),
        )

    def load_node_property(self, node_id: int, property_name: str) -> Optional[str]:
        """Loads a node property.

        Args:
            node_id: The internal ID of the node.
            property_name: The name of the property.

        Returns:
            The value of the property, or `None` if it isn't stored.
        """
        result = self.execute_query(
            "SELECT property_value FROM node_properties AS db WHERE db.node_id = ? AND db.property_name = ?",
            (node_id, property_name),
        )

        if len(result) == 0:
            return None

        # primary key is unique
        assert len(result) == 1 and len(result[0]) == 1

        return result[0][0]

    def delete_node_property(self, node_id: int, property_name: str) -> None:
        """Deletes a node property.

        Args:
            node_id: The internal ID of the node.
            property_name: The name of the property.
        """
        self.execute_query(
            "DELETE FROM node_properties AS db WHERE db.node_id = ? AND db.property_name = ?",
            (node_id, property_name),
        )

    def save_relationship_property(self, relationship_id: int, property_name: str, property_value: str) -> None:
        """Saves a relationship property, replacing the stored value if there is one.

        Args:
            relationship_id: The internal ID of the relationship.
            property_name: The name of the property.
            property_value: The value of the property.
        """
        self.execute_query(
            "INSERT INTO relationship_properties (relationship_id, property_name, property_value) "
            "VALUES(?, ?, ?) "
            "ON CONFLICT(relationship_id, property_name) "
            "DO UPDATE SET property_value=excluded.property_value;",
            (relationship_id, property_name, str(property_value)),
        )

    def load_relationship_property(self, relationship_id: int, property_name: str) -> Optional[str]:
        """Loads a relationship property.

        Args:
            relationship_id: The internal ID of the relationship.
            property_name: The name of the property.

        Returns:
            The value of the property, or `None` if it isn't stored.
        """
        result = self.execute_query(
            "SELECT property_value "
            "FROM relationship_properties AS db "
            "WHERE db.relationship_id = ? "
            "AND db.property_name = ?",
            (relationship_id, property_name),
        )

        if len(result) == 0:
            return None

        # primary key is unique
        assert len(result) == 1 and len(result[0]) == 1

        return result[0][0]

    def delete_relationship_property(self, relationship_id: int, property_name: str) -> None:
        """Deletes a relationship property.

        Args:
            relationship_id: The internal ID of the relationship.
            property_name: The name of the property.
        """
        self.execute_query(
            "DELETE FROM relationship_properties AS db WHERE db.relationship_id = ? AND db.property_name = ?",
            (relationship_id, property_name),
        )
