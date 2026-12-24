"""NxTranslator bugs reported in #426. These tests don't need a running Memgraph."""

import copy
from unittest.mock import patch

import networkx as nx
import pytest

from gqlalchemy.memgraph_constants import MG_ENCRYPTED, MG_HOST, MG_PASSWORD, MG_PORT, MG_USERNAME
from gqlalchemy.transformations.translators.nx_translator import NxTranslator
from gqlalchemy.utilities import NetworkXCypherConfig


def _graph_with_edge_type() -> nx.Graph:
    graph = nx.Graph()
    graph.add_node(1, labels=["Person", "User"], name="a")
    graph.add_node(2, labels="Person", id="custom-2", name="b")
    graph.add_edge(1, 2, type="KNOWS", since=2020)
    return graph


def _snapshot(graph: nx.Graph):
    return (
        [(n, copy.deepcopy(d)) for n, d in graph.nodes(data=True)],
        [(u, v, copy.deepcopy(d)) for u, v, d in graph.edges(data=True)],
    )


@pytest.mark.parametrize(
    "config",
    [None, NetworkXCypherConfig(create_index=True)],
    ids=["without_index", "with_index"],
)
def test_to_cypher_queries_leaves_the_caller_graph_unchanged(config):
    graph = _graph_with_edge_type()
    before = _snapshot(graph)

    list(NxTranslator().to_cypher_queries(graph, config))

    assert _snapshot(graph) == before
    assert "id" not in graph.nodes[1]
    assert graph.nodes[1]["labels"] == ["Person", "User"]
    assert graph.nodes[2]["id"] == "custom-2"
    assert graph.edges[1, 2]["type"] == "KNOWS"


def test_to_cypher_queries_gives_the_same_queries_when_called_twice():
    graph = _graph_with_edge_type()
    translator = NxTranslator()

    first = list(translator.to_cypher_queries(graph))
    second = list(translator.to_cypher_queries(graph))

    assert first == second
    assert any("[:KNOWS " in q for q in second)
    assert not any("[:TO " in q for q in second)


def test_parallel_import_leaves_the_caller_graph_unchanged():
    graph = _graph_with_edge_type()
    before = _snapshot(graph)

    with (
        patch.object(NxTranslator, "_check_for_index_hint", lambda *a, **k: None),
        patch.object(NxTranslator, "_start_parallel_execution", lambda self, queries: list(queries)),
    ):
        NxTranslator().nx_graph_to_memgraph_parallel(graph)

    assert _snapshot(graph) == before


def test_parallel_import_runs_node_and_relationship_queries():
    ran = []
    hint_calls = []
    translator = NxTranslator(host="example.invalid", port=1234, username="u", password="p", encrypted=True)

    with (
        patch.object(NxTranslator, "_check_for_index_hint", lambda self, *args: hint_calls.append(args)),
        patch.object(NxTranslator, "_start_parallel_execution", lambda self, queries: ran.append(list(queries))),
    ):
        translator.nx_graph_to_memgraph_parallel(nx.Graph([(1, 2)]))

    assert hint_calls == [("example.invalid", 1234, "u", "p", True)]
    assert ran == [
        ["CREATE ( {id: 1});", "CREATE ( {id: 2});"],
        ["MATCH (n {id: 1}), (m {id: 2}) CREATE (n)-[:TO ]->(m);"],
    ]


def test_translator_keeps_its_default_connection_settings():
    translator = NxTranslator()

    assert (translator.host, translator.port) == (MG_HOST, MG_PORT)
    assert (translator.username, translator.password, translator.encrypted) == (MG_USERNAME, MG_PASSWORD, MG_ENCRYPTED)


def test_translator_keeps_its_custom_connection_settings():
    translator = NxTranslator(host="example.invalid", port=1234, username="u", password="p", encrypted=True)

    assert (translator.host, translator.port) == ("example.invalid", 1234)
    assert (translator.username, translator.password, translator.encrypted) == ("u", "p", True)
