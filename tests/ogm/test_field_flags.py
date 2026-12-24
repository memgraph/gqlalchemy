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
from unittest.mock import MagicMock

import pytest

from gqlalchemy import Field, Memgraph, Node, Relationship
from gqlalchemy.exceptions import GQLAlchemyDatabaseMissingInFieldError


@pytest.mark.parametrize("flag", ["index", "exists", "unique"])
def test_disabled_flag_does_not_need_db(flag):
    class DisabledFlagNode(Node):
        name: str = Field(**{flag: False})

    assert DisabledFlagNode(name="a").name == "a"


@pytest.mark.parametrize("flag", ["index", "exists", "unique"])
def test_enabled_flag_needs_db(flag):
    with pytest.raises(GQLAlchemyDatabaseMissingInFieldError):

        class EnabledFlagNode(Node):
            name: str = Field(**{flag: True})


def test_disabled_unique_field_is_not_unique():
    db = MagicMock(spec=Memgraph)

    class NotUniqueNode(Node):
        name: str = Field(unique=False, db=db)

    node = NotUniqueNode(name="a")

    db.create_constraint.assert_not_called()
    assert not node.has_unique_fields()
    assert node._get_cypher_unique_fields_or_block("node").strip() == ""


def test_only_enabled_unique_fields_are_matched():
    class PartlyUniqueNode(Node):
        name: str = Field(unique=False)
        email: str = Field(unique=True, db=MagicMock(spec=Memgraph))

    node = PartlyUniqueNode(name="a", email="b")

    assert node.has_unique_fields()
    assert node._get_cypher_unique_fields_or_block("node").strip() == 'node.email = "b"'


def test_disabled_on_disk_property_is_not_stored_on_disk():
    class InMemoryNode(Node):
        bio: Optional[str] = Field(default=None, on_disk=False)

    class InMemoryRelationship(Relationship, type="IN_MEMORY"):
        note: Optional[str] = Field(default=None, on_disk=False)

    memgraph = Memgraph()
    memgraph.on_disk_db = MagicMock()
    node = InMemoryNode(bio="a")
    relationship = InMemoryRelationship(note="b")

    assert memgraph._save_node_properties_on_disk(node, node).bio == "a"
    assert memgraph._load_node_properties_on_disk(node).bio == "a"
    assert memgraph._save_relationship_properties_on_disk(relationship, relationship).note == "b"
    assert memgraph._load_relationship_properties_on_disk(relationship).note == "b"
    assert memgraph.on_disk_db.mock_calls == []
