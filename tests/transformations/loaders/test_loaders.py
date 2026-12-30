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

import platform
import pytest
import os

from gqlalchemy.transformations.importing.loaders import (
    CSVLocalFileSystemImporter,
    DataLoader,
    FeatherLocalFileSystemImporter,
    FileSystemHandler,
    NameMapper,
    ORCLocalFileSystemImporter,
    ParquetLocalFileSystemImporter,
)


path = os.path.join(os.path.dirname(__file__), "data")


class TestFileSystemHandler(FileSystemHandler):
    def __init__(self) -> None:
        super().__init__(fs=None)

    def get_path(self):
        pass


class TestDataLoader(DataLoader):
    def __init__(self, file_system_handler: FileSystemHandler) -> None:
        super().__init__(file_extension="none", file_system_handler=file_system_handler)
        self.num = 5

    def load_data(self, collection_name: str, is_cross_table: bool = False) -> None:
        self.num = 42


@pytest.fixture
def dummy_loader():
    return TestDataLoader(TestFileSystemHandler())


def test_name_mapper_get_label():
    """Test get_label from NameMapper class"""
    mappings = {"individuals": {"label": "INDIVIDUAL"}, "address": {"label": "ADDRESS"}}
    name_mapper = NameMapper(mappings)
    label = name_mapper.get_label("individuals")

    assert label == "INDIVIDUAL"


def test_name_mapper_get_property_name():
    """Test get_property_name from NameMapper class"""
    mappings = {"individuals": {"label": "INDIVIDUAL"}, "address": {"label": "ADDRESS"}}
    name_mapper = NameMapper(mappings)
    property_name = name_mapper.get_property_name("individuals", "label")
    assert property_name == "label"


def test_custom_data_loader(dummy_loader):
    """Test functionality of custom DataLoader with a custom FileSystemHandler"""
    dummy_loader.load_data("file")
    assert dummy_loader.num == 42


@pytest.mark.extras
@pytest.mark.arrow
def test_local_table_to_graph_importer_parquet(memgraph):
    """e2e test, using Local File System to import into memgraph, tests available file extensions"""

    _ = pytest.importorskip("pyarrow")

    my_configuration = {
        "indices": {"example": ["name"]},
        "name_mappings": {"example": {"label": "PERSON"}},
        "one_to_many_relations": {"example": []},
    }
    importer = ParquetLocalFileSystemImporter(path=path, data_configuration=my_configuration, memgraph=memgraph)
    importer.translate(drop_database_on_start=True)


@pytest.mark.extras
@pytest.mark.arrow
def test_local_table_to_graph_importer_csv(memgraph):
    """e2e test, using Local File System to import into memgraph, tests available file extensions"""

    _ = pytest.importorskip("pyarrow")

    my_configuration = {
        "indices": {"example": ["name"]},
        "name_mappings": {"example": {"label": "PERSON"}},
        "one_to_many_relations": {"example": []},
    }
    importer = CSVLocalFileSystemImporter(path=path, data_configuration=my_configuration, memgraph=memgraph)
    importer.translate(drop_database_on_start=True)

    conf_with_edge_params = {
        "indices": {"address": ["add_id"], "individual": ["ind_id"]},
        "name_mappings": {"individual": {"label": "INDIVIDUAL"}, "address": {"label": "ADDRESS"}},
        "one_to_many_relations": {
            "address": [],
            "individual": [
                {
                    "foreign_key": {"column_name": "add_id", "reference_table": "address", "reference_key": "add_id"},
                    "label": "LIVES_IN",
                }
            ],
        },
    }
    importer = CSVLocalFileSystemImporter(path=path, data_configuration=conf_with_edge_params, memgraph=memgraph)
    importer.translate(drop_database_on_start=True)

    conf_with_many_to_many = {
        "indices": {"address": ["add_id"], "individual": ["ind_id"]},
        "name_mappings": {
            "individual": {"label": "INDIVIDUAL"},
            "address": {"label": "ADDRESS"},
            "i2a": {
                "column_names_mapping": {"duration": "years"},
            },
        },
        "one_to_many_relations": {"address": [], "individual": []},
        "many_to_many_relations": {
            "i2a": {
                "foreign_key_from": {
                    "column_name": "ind_id",
                    "reference_table": "individual",
                    "reference_key": "ind_id",
                },
                "foreign_key_to": {"column_name": "add_id", "reference_table": "address", "reference_key": "add_id"},
                "label": "LIVES_IN",
                "properties": ["duration"],
            }
        },
    }
    importer = CSVLocalFileSystemImporter(path=path, data_configuration=conf_with_many_to_many, memgraph=memgraph)
    importer.translate(drop_database_on_start=True)


@pytest.mark.extras
@pytest.mark.arrow
def test_local_table_to_graph_importer_orc(memgraph):
    """e2e test, using Local File System to import into memgraph, tests available file extensions"""

    _ = pytest.importorskip("pyarrow")

    if platform.system() == "Windows":
        with pytest.raises(ValueError):
            ORCLocalFileSystemImporter(path="", data_configuration=None)
    else:
        my_configuration = {
            "indices": {"example": ["name"]},
            "name_mappings": {"example": {"label": "PERSON"}},
            "one_to_many_relations": {"example": []},
        }
        importer = ORCLocalFileSystemImporter(path=path, data_configuration=my_configuration, memgraph=memgraph)
        importer.translate(drop_database_on_start=True)


@pytest.mark.extras
@pytest.mark.arrow
def test_local_table_to_graph_importer_feather(memgraph):
    """e2e test, using Local File System to import into memgraph, tests available file extensions"""

    _ = pytest.importorskip("pyarrow")

    my_configuration = {
        "indices": {"example": ["name"]},
        "name_mappings": {"example": {"label": "PERSON"}},
        "one_to_many_relations": {"example": []},
    }
    importer = FeatherLocalFileSystemImporter(path=path, data_configuration=my_configuration, memgraph=memgraph)
    importer.translate(drop_database_on_start=True)


@pytest.mark.extras
@pytest.mark.arrow
@pytest.mark.parametrize("renamed_table", ["individual", "address"])
def test_local_table_to_graph_importer_renamed_key(memgraph, renamed_table):
    """e2e test, using Local File System to import into memgraph, renames one side of a foreign key"""

    _ = pytest.importorskip("pyarrow")

    name_mappings = {"individual": {}, "address": {}}
    name_mappings[renamed_table] = {"column_names_mapping": {"add_id": "address_id"}}
    my_configuration = {
        "name_mappings": name_mappings,
        "one_to_many_relations": {
            "address": [],
            "individual": [
                {
                    "foreign_key": {"column_name": "add_id", "reference_table": "address", "reference_key": "add_id"},
                    "label": "LIVES_IN",
                }
            ],
        },
    }
    importer = CSVLocalFileSystemImporter(path=path, data_configuration=my_configuration, memgraph=memgraph)
    importer.translate(drop_database_on_start=True)

    results = memgraph.execute_and_fetch("MATCH (:individual)-[r:LIVES_IN]->(:address) RETURN count(r) AS count")
    assert next(results)["count"] == 5


@pytest.mark.extras
@pytest.mark.arrow
def test_local_table_to_graph_importer_associative_table_columns(memgraph, tmp_path):
    """e2e test, using Local File System to import into memgraph, the associative table has its own column names"""

    _ = pytest.importorskip("pyarrow")

    (tmp_path / "individual.csv").write_text("ind_id,name\n1,Ivan\n2,Marko\n")
    (tmp_path / "address.csv").write_text("add_id,street\n1,Ilica\n2,Broadway\n")
    (tmp_path / "tenant.csv").write_text("person,home\n1,2\n2,1\n")
    my_configuration = {
        "name_mappings": {"individual": {}, "address": {}, "tenant": {}},
        "one_to_many_relations": {"address": [], "individual": []},
        "many_to_many_relations": {
            "tenant": {
                "foreign_key_from": {
                    "column_name": "person",
                    "reference_table": "individual",
                    "reference_key": "ind_id",
                },
                "foreign_key_to": {"column_name": "home", "reference_table": "address", "reference_key": "add_id"},
                "label": "LIVES_IN",
            }
        },
    }
    importer = CSVLocalFileSystemImporter(path=str(tmp_path), data_configuration=my_configuration, memgraph=memgraph)
    importer.translate(drop_database_on_start=True)

    results = memgraph.execute_and_fetch(
        "MATCH (i:individual)-[:LIVES_IN]->(a:address) RETURN i.name AS name, a.street AS street ORDER BY name"
    )
    assert list(results) == [{"name": "Ivan", "street": "Broadway"}, {"name": "Marko", "street": "Ilica"}]
