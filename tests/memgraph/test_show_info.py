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

from unittest.mock import patch

from gqlalchemy.vendors.memgraph import Memgraph


# Memgraph 3.10 and older: one command returns everything.
SINGLE_COMMAND_INFO = [
    {"storage info": "name", "value": "memgraph"},
    {"storage info": "vertex_count", "value": 100},
    {"storage info": "edge_count", "value": 200},
    {"storage info": "average_degree", "value": 4.0},
    {"storage info": "memory_res", "value": "94.00MiB"},
    {"storage info": "storage_mode", "value": "IN_MEMORY_ANALYTICAL"},
]

# Memgraph 3.11 and newer: instance and database rows come from separate commands.
INSTANCE_INFO = [
    {"storage info": "memory_res", "value": "86.46MiB"},
    {"storage info": "disk_usage", "value": "201.53KiB"},
    {"storage info": "global_storage_mode", "value": "IN_MEMORY_TRANSACTIONAL"},
]
DATABASE_INFO = [
    {"storage info": "name", "value": "memgraph"},
    {"storage info": "storage_mode", "value": "IN_MEMORY_ANALYTICAL"},
    {"storage info": "vertex_count", "value": 100},
    {"storage info": "edge_count", "value": 200},
    {"storage info": "average_degree", "value": 4.0},
    {"storage info": "disk_usage", "value": "76.08KiB"},
]


def execute_split_storage_info(query):
    """Answer the storage info queries like Memgraph 3.11 and newer."""
    return iter({"SHOW STORAGE INFO;": INSTANCE_INFO, "SHOW STORAGE INFO ON CURRENT DATABASE;": DATABASE_INFO}[query])


def test_get_storage_info_single_command():
    """Older servers cannot parse ON CURRENT DATABASE, so only the unscoped command is sent."""
    memgraph = Memgraph()

    with patch.object(Memgraph, "execute_and_fetch", return_value=iter(SINGLE_COMMAND_INFO)) as mock:
        result = memgraph.get_storage_info()

    mock.assert_called_once_with("SHOW STORAGE INFO;")
    assert result == SINGLE_COMMAND_INFO


def test_get_storage_info_split_commands():
    """Database rows are added to the instance rows; disk_usage stays the instance-wide value."""
    memgraph = Memgraph()

    with patch.object(Memgraph, "execute_and_fetch", side_effect=execute_split_storage_info):
        result = memgraph.get_storage_info()

    assert result == DATABASE_INFO[:-1] + INSTANCE_INFO


def test_get_storage_mode_split_commands():
    """The storage mode is the current database's, not the instance default."""
    memgraph = Memgraph()

    with patch.object(Memgraph, "execute_and_fetch", side_effect=execute_split_storage_info):
        assert memgraph.get_storage_mode() == "IN_MEMORY_ANALYTICAL"


def test_get_storage_info_from_server(memgraph):
    """Counts and instance-wide rows both come back from the running server."""
    memgraph.execute("CREATE (:Node)-[:TO]->(:Node)")

    info = {row["storage info"]: row["value"] for row in memgraph.get_storage_info()}

    assert info["name"] == "memgraph"
    # Deleted nodes and edges are counted until they are garbage collected.
    assert info["vertex_count"] >= 2
    assert info["edge_count"] >= 1
    assert "average_degree" in info
    assert "memory_res" in info


def test_get_build_info():
    """Test get_build_info returns build information."""
    memgraph = Memgraph()
    mock_result = [
        {"build info": "build_type", "value": "Release"},
    ]

    with patch.object(Memgraph, "execute_and_fetch", return_value=iter(mock_result)) as mock:
        result = memgraph.get_build_info()

    mock.assert_called_with("SHOW BUILD INFO;")
    assert result == mock_result
