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

import pytest

from gqlalchemy import SQLitePropertyDatabase

VALUES = ["it's", "'; DELETE FROM node_properties; --", 'a "quoted" word', "", "100%", "?"]


@pytest.fixture
def database(tmp_path):
    return SQLitePropertyDatabase(str(tmp_path / "on_disk.db"))


@pytest.mark.parametrize("kind", ["node", "relationship"])
@pytest.mark.parametrize("value", VALUES)
def test_special_characters_in_values(database, kind, value):
    save = getattr(database, f"save_{kind}_property")
    load = getattr(database, f"load_{kind}_property")
    delete = getattr(database, f"delete_{kind}_property")

    save(1, "other", "kept")
    save(1, "bio", "old")
    save(1, "bio", value)
    assert load(1, "bio") == value

    delete(1, "bio")
    assert load(1, "bio") is None
    assert load(1, "other") == "kept"


@pytest.mark.parametrize("value", [5, 1.5, True, [1, 2]])
def test_values_are_stored_as_text(database, value):
    database.save_node_property(1, "value", value)
    assert database.load_node_property(1, "value") == str(value)
