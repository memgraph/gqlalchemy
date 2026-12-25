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

from typing import Optional

import pytest

from gqlalchemy import Field, Node, Relationship
from gqlalchemy.exceptions import GQLAlchemyOnDiskPropertyDatabaseNotDefinedError


class OnDiskNode(Node):
    name: Optional[str] = Field()
    data: Optional[str] = Field(on_disk=True)


class OnDiskRelationship(Relationship, type="ON_DISK_RELATIONSHIP"):
    data: Optional[str] = Field(on_disk=True)


def test_on_disk_node_without_database(memgraph):
    with pytest.raises(GQLAlchemyOnDiskPropertyDatabaseNotDefinedError):
        memgraph.save_node(OnDiskNode(name="a", data="b"))
    with pytest.raises(GQLAlchemyOnDiskPropertyDatabaseNotDefinedError):
        memgraph.load_node(OnDiskNode(name="a"))


def test_on_disk_relationship_without_database(memgraph):
    start = memgraph.save_node(Node())
    end = memgraph.save_node(Node())
    relationship = OnDiskRelationship(_start_node_id=start._id, _end_node_id=end._id, data="b")

    with pytest.raises(GQLAlchemyOnDiskPropertyDatabaseNotDefinedError):
        memgraph.save_relationship(relationship)
    with pytest.raises(GQLAlchemyOnDiskPropertyDatabaseNotDefinedError):
        memgraph.load_relationship(OnDiskRelationship(_start_node_id=start._id, _end_node_id=end._id))
