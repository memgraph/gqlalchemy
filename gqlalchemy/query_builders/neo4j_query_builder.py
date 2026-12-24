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

"""The Neo4j query builder."""

from gqlalchemy.query_builders.declarative_base import (  # noqa F401
    DeclarativeBase,
    Call,
    Create,
    Foreach,
    Match,
    Merge,
    Return,
    Unwind,
    With,
)
from gqlalchemy.vendors.neo4j import Neo4j


class Neo4jQueryBuilder(DeclarativeBase):
    """The query builder for Neo4j.

    It has the methods of [`DeclarativeBase`][gqlalchemy.query_builders.declarative_base.DeclarativeBase].

    Args:
        connection: The [`Neo4j`][gqlalchemy.vendors.neo4j.Neo4j] client that runs the query.

    Example:
        ```python
        from gqlalchemy import Neo4j, Neo4jQueryBuilder

        db = Neo4j(host="localhost", port=7687, username="neo4j", password="test")
        Neo4jQueryBuilder(connection=db).match().node(labels="Person", variable="p").return_(results="p").execute()
        # MATCH (p:Person) RETURN p;
        ```
    """

    def __init__(self, connection: Neo4j):
        super().__init__(connection)
