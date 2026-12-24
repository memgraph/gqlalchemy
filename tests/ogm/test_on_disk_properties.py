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

from typing import Optional
from unittest.mock import patch

import pytest

from gqlalchemy import Field, Memgraph, Neo4j, Node, Relationship


@pytest.mark.parametrize("client_class", [Memgraph, Neo4j])
def test_load_node_with_all_properties_excludes_on_disk_properties(client_class):
    class TestNode(Node):
        table: int = Field(0)
        table2: Optional[int] = Field(default=None, on_disk=True)

    node = TestNode(table=7, table2=17235)
    client = client_class()

    with patch.object(client_class, "execute_and_fetch", return_value=iter([{"node": node}])) as mock:
        loaded_node = client.load_node_with_all_properties(node)

    query = mock.call_args.args[0]
    assert "MATCH (node: TestNode)" in query
    assert "node.table = 7" in query
    assert "table2" not in query
    assert loaded_node is node


@pytest.mark.parametrize("client_class", [Memgraph, Neo4j])
def test_load_node_with_all_properties_only_on_disk_properties(client_class):
    class DiskOnlyNode(Node):
        table2: Optional[int] = Field(default=None, on_disk=True)

    node = DiskOnlyNode(table2=17235)
    client = client_class()

    with patch.object(client_class, "execute_and_fetch", return_value=iter([{"node": node}])) as mock:
        loaded_node = client.load_node_with_all_properties(node)

    query = mock.call_args.args[0]
    assert query == "MATCH (node: DiskOnlyNode) RETURN node;"
    assert loaded_node is node


@pytest.mark.parametrize("client_class", [Memgraph, Neo4j])
def test_load_relationship_with_node_ids_excludes_on_disk_properties(client_class):
    class Knows(Relationship, type="KNOWS"):
        since: int
        note: Optional[str] = Field(default=None, on_disk=True)

    relationship = Knows(_start_node_id=1, _end_node_id=2, since=2020, note="friends")
    client = client_class()

    with patch.object(client_class, "execute_and_fetch", return_value=iter([{"relationship": relationship}])) as mock:
        loaded_relationship = client.load_relationship_with_start_node_id_and_end_node_id(relationship)

    query = mock.call_args.args[0]
    assert "relationship.since = 2020" in query
    assert "relationship.note" not in query
    assert loaded_relationship is relationship
