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

import mgclient
import pytest

from gqlalchemy.connection import MemgraphConnection
from gqlalchemy.exceptions import GQLAlchemyDatabaseError, GQLAlchemyTransientError


@pytest.mark.parametrize(
    "query",
    [
        "THIS IS NOT CYPHER",  # fails when the query is executed
        "UNWIND [1, 0] AS x RETURN 1 / x",  # fails while the rows are fetched
    ],
)
def test_execute_and_fetch_wraps_database_errors(memgraph, query):
    with pytest.raises(GQLAlchemyDatabaseError) as exc_info:
        list(memgraph.execute_and_fetch(query))
    assert isinstance(exc_info.value.__cause__, mgclient.DatabaseError)


def test_execute_and_fetch_wraps_transient_errors_while_fetching(memgraph, monkeypatch):
    class FailingCursor:
        def execute(self, query, parameters):
            pass

        def fetchone(self):
            raise mgclient.TransientError("instance briefly unreachable during a failover")

    class FailingConnection:
        def cursor(self):
            return FailingCursor()

    connection = memgraph.new_connection()
    assert isinstance(connection, MemgraphConnection)
    monkeypatch.setattr(connection, "_connection", FailingConnection())

    with pytest.raises(GQLAlchemyTransientError):
        list(connection.execute_and_fetch("RETURN 1"))


def test_execute_and_fetch_keeps_errors_of_the_consumer(memgraph):
    with pytest.raises(KeyError):
        for _ in memgraph.execute_and_fetch("RETURN 1 AS x"):
            raise KeyError("raised by the code that reads the rows")
