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

"""The Memgraph query builder, with Memgraph-specific clauses such as LOAD CSV and procedure calls on subgraphs."""

from typing import Optional, Union, Tuple, List
from string import ascii_lowercase

from gqlalchemy.query_builders.declarative_base import (  # noqa F401
    Call,
    Create,
    DeclarativeBase,
    DeclarativeBaseTypes,
    Foreach,
    Match,
    Merge,
    Operator,
    Order,
    PartialQuery,
    Return,
    Unwind,
    With,
)
from gqlalchemy.vendors.database_client import DatabaseClient
from gqlalchemy.vendors.memgraph import Memgraph
from gqlalchemy.utilities import CypherVariable, CypherNode, CypherRelationship, RelationshipDirection


class MemgraphQueryBuilderTypes(DeclarativeBaseTypes):
    """Names of the partial query types, including the Memgraph-only `LOAD_CSV`."""

    LOAD_CSV = "LOAD_CSV"


class LoadCsvPartialQuery(PartialQuery):
    """A LOAD CSV clause.

    Args:
        path: The path or URL of the CSV file.
        header: Whether the CSV file starts with a header row.
        row: The variable that holds each row.
    """

    def __init__(self, path: str, header: bool, row: str):
        super().__init__(DeclarativeBaseTypes.LOAD_CSV)
        self.path = path
        self.header = header
        self.row = row

    def construct_query(self) -> str:
        """Returns the LOAD CSV clause, for example `LOAD CSV FROM 'file.csv' WITH HEADER AS row`."""
        return f" LOAD CSV FROM '{self.path}' " + ("WITH" if self.header else "NO") + f" HEADER AS {self.row} "


class QueryBuilder(DeclarativeBase):
    """The query builder for Memgraph.

    It has all the methods of [`DeclarativeBase`][gqlalchemy.query_builders.declarative_base.DeclarativeBase], plus
    `load_csv()` and a `call()` that can run a procedure on a subgraph. `gqlalchemy` also exports it as
    `MemgraphQueryBuilder`.

    Args:
        connection: The Memgraph client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client with the default connection settings.

    Example:
        ```python
        from gqlalchemy import Memgraph, QueryBuilder

        db = Memgraph(host="127.0.0.1", port=7687)
        QueryBuilder(connection=db).match().node(labels="Person", variable="p").return_(results="p").execute()
        # MATCH (p:Person) RETURN p;
        ```
    """

    def __init__(self, connection: Optional[Memgraph] = None):
        super().__init__(connection)

    def load_csv(self, path: str, header: bool, row: str) -> "DeclarativeBase":
        """Adds a LOAD CSV clause, which reads a CSV file and runs the rest of the query for each row.

        Args:
            path: The path to the CSV file, as seen by the Memgraph server. A path that starts with `http://`,
                `https://` or `ftp://` is fetched over the network.
            header: Whether the CSV file starts with a header row. With a header, each row is a map keyed by column
                name; without one, each row is a list.
            row: The variable that holds each row.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Examples:
            Load a CSV file with a header:

            ```python
            QueryBuilder().load_csv(path="path/to/my/file.csv", header=True, row="row").return_().execute()
            # LOAD CSV FROM 'path/to/my/file.csv' WITH HEADER AS row RETURN *;
            ```

            Load a CSV file without a header:

            ```python
            QueryBuilder().load_csv(path="path/to/my/file.csv", header=False, row="row").return_().execute()
            # LOAD CSV FROM 'path/to/my/file.csv' NO HEADER AS row RETURN *;
            ```
        """
        self._query.append(LoadCsvPartialQuery(path, header, row))

        return self

    def _construct_subgraph_path(
        self,
        relationship_types: Optional[Union[str, List[List[str]]]] = None,
        relationship_directions: Optional[
            Union[RelationshipDirection, List[RelationshipDirection]]
        ] = RelationshipDirection.RIGHT,
    ) -> str:
        """Constructs a MATCH query defining a subgraph using node labels and relationship types.

        Args:
            relationship_types: A string or list of lists of types of relationships used in the subgraph.
            relationship_directions: Enums representing directions.

        Returns:
            a string representing a MATCH query for a path with given node labels and relationship types.
        """

        query = f"{CypherNode(variable=ascii_lowercase[0])}"
        for i in range(len(relationship_types)):
            query += f"{CypherRelationship(relationship_types[i], relationship_directions[i])}{CypherNode()}"

        return query

    def call(
        self,
        procedure: str,
        arguments: Optional[Union[str, Tuple[Union[str, int, float]]]] = None,
        node_labels: Optional[Union[str, List[List[str]]]] = None,
        relationship_types: Optional[Union[str, List[List[str]]]] = None,
        relationship_directions: Optional[
            Union[RelationshipDirection, List[RelationshipDirection]]
        ] = RelationshipDirection.RIGHT,
        subgraph_path: str = None,
    ) -> "DeclarativeBase":
        """Adds a CALL clause, optionally running the procedure on a subgraph.

        To run the procedure on a subgraph, give `node_labels` and/or `relationship_types`, or give the subgraph
        pattern in `subgraph_path`. The builder then adds `MATCH p=<pattern> WITH project(p) AS graph` before the
        CALL clause and passes `graph` to the procedure as its first argument. With none of them, this is the same as
        [`DeclarativeBase.call()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.call].

        Args:
            procedure: The procedure name in the format `query_module.procedure`.
            arguments: The procedure arguments. Without a subgraph, a string is inserted as is and a tuple of values
                is converted to Cypher values. With a subgraph, a string is also converted to a Cypher value (it gets
                quotes), because it becomes the second argument after `graph`.
            node_labels: The node labels of the subgraph: a label used for every node, or a list with one list of
                labels per node in the path. A node matches if it has any of its labels.
            relationship_types: The relationship types of the subgraph: a type used for every relationship, or a list
                with one entry per relationship in the path, each a type or a list of types.
            relationship_directions: The direction of every relationship, or a list with one direction per
                relationship.
            subgraph_path: The subgraph as a Cypher path pattern, for example `"(:LABEL)-[:TYPE]->(:LABEL)"`. It is
                used only when `node_labels` and `relationship_types` are both `None`.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            ValueError: When `node_labels` doesn't have one item more than `relationship_types`, or
                `relationship_types` and `relationship_directions` have different lengths.

        Examples:
            Run a procedure on a subgraph of `LABEL` nodes connected by `TYPE1` or `TYPE2` relationships:

            ```python
            (
                QueryBuilder()
                .call("export_util.json", "/home/user", node_labels="LABEL", relationship_types=[["TYPE1", "TYPE2"]])
                .execute()
            )
            # MATCH p=(a)-[:TYPE1 | :TYPE2]->(b) WHERE (a:LABEL) AND (b:LABEL)
            # WITH project(p) AS graph CALL export_util.json(graph, "/home/user");
            ```

            Run a procedure on a subgraph given as a path pattern:

            ```python
            QueryBuilder().call("export_util.json", "/home/user", subgraph_path="(:LABEL)-[:TYPE]->(:LABEL)").execute()
            # MATCH p=(:LABEL)-[:TYPE]->(:LABEL) WITH project(p) AS graph CALL export_util.json(graph, "/home/user");
            ```
        """

        if not (node_labels is None and relationship_types is None):
            if isinstance(relationship_types, str):
                relationship_types = [[relationship_types]] * (
                    len(node_labels) - 1 if isinstance(node_labels, list) else 1
                )

            if isinstance(node_labels, str):
                node_labels = [[node_labels]] * (len(relationship_types) + 1 if relationship_types else 2)

            if isinstance(relationship_directions, RelationshipDirection):
                relationship_directions = [relationship_directions] * (
                    len(relationship_types) if relationship_types else 1
                )

            if (
                node_labels
                and relationship_types
                and (
                    len(node_labels) != len(relationship_types) + 1
                    or len(relationship_types) != len(relationship_directions)
                )
            ):
                raise ValueError(
                    "number of items in node_labels should be one more than in relationship_types and relationship_directions"
                )

            subgraph_path = f"{CypherNode(variable=ascii_lowercase[0])}"
            for i in range(len(relationship_directions)):
                rel_types = relationship_types[i] if relationship_types else None
                subgraph_path += f"{CypherRelationship(rel_types, relationship_directions[i])}{CypherNode(variable=ascii_lowercase[i + 1])}"

        if subgraph_path is not None:
            self._query.append(ProjectPartialQuery(subgraph_path=subgraph_path, node_labels=node_labels))

            if isinstance(arguments, str):
                arguments = (CypherVariable(name="graph"), arguments)
            elif isinstance(arguments, tuple):
                arguments = (CypherVariable(name="graph"), *arguments)
            else:
                arguments = CypherVariable(name="graph")

        super().call(procedure=procedure, arguments=arguments)

        return self


class LoadCsv(DeclarativeBase):
    """A query builder that starts with a LOAD CSV clause. `gqlalchemy` exports it as `load_csv()`.

    Args:
        path: The path to the CSV file, as seen by the Memgraph server. A path that starts with `http://`,
            `https://` or `ftp://` is fetched over the network.
        header: Whether the CSV file starts with a header row.
        row: The variable that holds each row.
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import load_csv

        load_csv(path="path/to/my/file.csv", header=True, row="row").return_().execute()
        # LOAD CSV FROM 'path/to/my/file.csv' WITH HEADER AS row RETURN *;
        ```
    """

    def __init__(self, path: str, header: bool, row: str, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(LoadCsvPartialQuery(path, header, row))


class ProjectPartialQuery(PartialQuery):
    """A `MATCH p=<path> WITH project(p) AS graph` part that defines a subgraph for a procedure call.

    Args:
        subgraph_path: The subgraph as a Cypher path pattern, for example `(a)-[:TYPE]->(b)`.
        node_labels: One list of labels per node in the path. The nodes must be named `a`, `b`, `c` and so on in
            `subgraph_path`, and each must have at least one of its labels.
    """

    def __init__(self, subgraph_path: str, node_labels: Optional[List[List[str]]] = None):
        super().__init__(DeclarativeBaseTypes.MATCH)
        self._subgraph_path = subgraph_path
        self._node_labels = node_labels

    @property
    def subgraph_path(self) -> str:
        """The subgraph as a Cypher path pattern."""
        return self._subgraph_path

    @property
    def node_labels(self) -> Optional[List[List[str]]]:
        """One list of labels per node in the path, or `None`."""
        return self._node_labels

    def construct_query(self) -> str:
        """Returns the MATCH and WITH clauses that define the subgraph.

        For example, the path `(a)-[:TYPE]->(b)` with the node labels `[["A"], ["B"]]` gives
        `MATCH p=(a)-[:TYPE]->(b) WHERE (a:A) AND (b:B) WITH project(p) AS graph`.
        """

        query = f" MATCH p={self.subgraph_path}"
        if self.node_labels:
            query += f" WHERE ({ascii_lowercase[0]}:" + f" or {ascii_lowercase[0]}:".join(self.node_labels[0]) + ")"
            for i in range(1, len(self.node_labels)):
                query += f" AND ({ascii_lowercase[i]}:" + f" or {ascii_lowercase[i]}:".join(self.node_labels[i]) + ")"

        return query + " WITH project(p) AS graph "
