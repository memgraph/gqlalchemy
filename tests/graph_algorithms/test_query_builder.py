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

import inspect

import pytest

from gqlalchemy import Memgraph
from gqlalchemy.graph_algorithms.query_builder import MageQueryBuilder, MemgraphQueryBuilder
from gqlalchemy.query_builders.memgraph_query_builder import QueryBuilder
from gqlalchemy.utilities import CypherVariable

PROCEDURE_WRAPPERS = [
    pytest.param(builder, name, id=f"{builder.__name__}.{name}")
    for builder in (MemgraphQueryBuilder, MageQueryBuilder)
    for name, member in vars(builder).items()
    if inspect.isfunction(member) and not name.startswith("_")
]


@pytest.mark.parametrize("builder, name", PROCEDURE_WRAPPERS)
def test_procedure_wrapper_calls_its_procedure(builder, name):
    """Every wrapper calls the procedure it is named after and converts each argument to a Cypher value."""
    parameters = list(inspect.signature(getattr(builder, name)).parameters)[1:]

    query = getattr(builder(), name)(*parameters).construct_query()

    procedure, _, arguments = query.strip().removeprefix("CALL ").removesuffix(";").strip().partition("(")
    assert procedure.replace(".", "_") == name
    assert arguments == ", ".join(f'"{parameter}"' for parameter in parameters) + ")"


@pytest.mark.parametrize(
    "query_builder, expected",
    [
        (MageQueryBuilder().mg_kafka_stream_info("my_stream"), 'CALL mg.kafka_stream_info("my_stream")'),
        (MageQueryBuilder().meta_util_schema(False), "CALL meta_util.schema(False)"),
        (MemgraphQueryBuilder().nxalg_ancestors(CypherVariable("n")), "CALL nxalg.ancestors(n)"),
        (MemgraphQueryBuilder().graph_analyzer_analyze(["nodes"]), 'CALL graph_analyzer.analyze(["nodes"])'),
        (MemgraphQueryBuilder().nxalg_wiener_index(), "CALL nxalg.wiener_index(null)"),
    ],
)
def test_procedure_wrapper_single_argument(query_builder, expected):
    """A single argument is converted like the arguments of the wrappers that take several."""
    assert query_builder.construct_query().strip().removesuffix(";").strip() == expected


@pytest.mark.skip(reason="we are not keeping signatures up to date.")
def test_memgraph_query_builder_methods_exist(memgraph: Memgraph):
    """
    Tests functionality if all the procedures that are defined
    in the Memgraph extended query builder are present in the code.
    """

    mg_qb = MemgraphQueryBuilder()
    simple_qb = QueryBuilder()

    mg_qb_methods = set([method_name for method_name in dir(mg_qb) if callable(getattr(mg_qb, method_name))])

    simple_qb_methods = set(
        [method_name for method_name in dir(simple_qb) if callable(getattr(simple_qb, method_name))]
    )

    query_module_names = mg_qb_methods - simple_qb_methods
    actual_query_module_names = [procedure.name.replace(".", "_", 1) for procedure in memgraph.get_procedures()]

    print(f"Query module names: {query_module_names}\n\n")
    print(f"Actual: {actual_query_module_names}")

    for qm_name in query_module_names:
        assert qm_name in actual_query_module_names

    for qm_name in actual_query_module_names:
        assert qm_name in query_module_names
