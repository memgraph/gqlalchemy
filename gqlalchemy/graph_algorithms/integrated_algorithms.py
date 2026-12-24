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

"""Memgraph's built-in path traversal algorithms (BFS, DFS, weighted shortest path and all shortest paths)
for use in the `algorithm` argument of relationship clauses in the query builder."""

from abc import ABC, abstractmethod

BFS_EXPANSION = " *BFS"
DFS_EXPANSION = " *"
WSHORTEST_EXPANSION = " *WSHORTEST"
ALLSHORTEST_EXPANSION = " *ALLSHORTEST"

DEFAULT_TOTAL_WEIGHT = "total_weight"
DEFAULT_WEIGHT_PROPERTY = "r.weight"


class IntegratedAlgorithm(ABC):
    """Abstract base class for Memgraph's built-in graph algorithms.

    These algorithms are built into Memgraph and are written inside the relationship part of a
    query, for example:

    ```cypher
    MATCH p = (:City {name: "Paris"})
              -[:Road *BFS (r, n | r.length <= 200 AND n.name != "Metz")]->
              (:City {name: "Berlin"})
    RETURN p;
    ```

    Pass an instance of a subclass as the `algorithm` argument of `to()` or `from_()` in the
    query builder. Converting the instance to a string returns the algorithm's part of the relationship.
    """

    @abstractmethod
    def __str__(self) -> str:
        """Returns the algorithm's part of the relationship pattern, for example `*BFS ..10`."""
        pass

    @staticmethod
    def to_cypher_lambda(expression: str) -> str:
        """Returns a Cypher lambda expression over the relationship `r` and the node `n`.

        For example, `expression="r.length < 200"` gives the filter lambda `(r, n | r.length < 200)`.

        Args:
            expression: The body of the lambda. If it's `None`, an empty string is returned.

        Returns:
            The lambda expression, or an empty string.
        """
        return "" if expression is None else f"(r, n | {expression})"


class BreadthFirstSearch(IntegratedAlgorithm):
    """Breadth-first search (BFS) for a relationship in a Cypher query.

    In Cypher, BFS is written inside the relationship, for example
    `MATCH (a {id: 723})-[*BFS ..10 (r, n | r.x > 12 AND n.y < 3)]-() RETURN *;`, where `*BFS` names the
    algorithm, `..10` sets the depth bounds and `(r, n | <expression>)` is a filter lambda.

    Args:
        lower_bound: The minimum path length.
        upper_bound: The maximum path length.
        condition: A filter expression over the relationship `r` and the node `n`. Only nodes and
            relationships that pass it are expanded.

    Examples:
        Find paths of at most 10 roads, each shorter than 200:

        ```python
        from gqlalchemy import match
        from gqlalchemy.graph_algorithms.integrated_algorithms import BreadthFirstSearch

        bfs = BreadthFirstSearch(upper_bound=10, condition="r.length <= 200")
        match().node(labels="City", variable="a", name="Paris").to(
            relationship_type="Road", variable="r", algorithm=bfs
        ).node(labels="City", variable="b", name="Berlin").return_().execute()
        # MATCH (a:City {name: "Paris"})-[r:Road *BFS ..10 (r, n | r.length <= 200)]->(b:City {name: "Berlin"}) RETURN *
        ```
    """

    def __init__(
        self,
        lower_bound: int = None,
        upper_bound: int = None,
        condition: str = None,
    ) -> None:
        super().__init__()
        self.lower_bound = str(lower_bound) if lower_bound is not None else ""
        self.upper_bound = str(upper_bound) if upper_bound is not None else ""
        self.condition = condition

    def __str__(self) -> str:
        """Returns the algorithm's part of the relationship pattern, for example `*BFS ..10 (r, n | r.x > 12)`."""
        algo_str = BFS_EXPANSION

        bounds = self.to_cypher_bounds()
        if bounds != "":
            algo_str = f"{algo_str} {bounds}"

        filter_lambda = super().to_cypher_lambda(self.condition)
        if filter_lambda != "":
            algo_str = f"{algo_str} {filter_lambda}"

        return algo_str

    def to_cypher_bounds(self) -> str:
        """Returns the depth bounds as `lower..upper`, or an empty string if neither bound is set."""
        if self.lower_bound == "" and self.upper_bound == "":
            return ""

        return f"{self.lower_bound}..{self.upper_bound}"


class DepthFirstSearch(IntegratedAlgorithm):
    """Depth-first search (DFS) for a relationship in a Cypher query.

    In Cypher, DFS is written inside the relationship, for example
    `MATCH (a {id: 723})-[* ..10 (r, n | r.x > 12 AND n.y < 3)]-() RETURN *;`, where `*` names the
    algorithm (openCypher's variable-length expansion, without a `DFS` keyword), `..10` sets the depth
    bounds and `(r, n | <expression>)` is a filter lambda.

    Args:
        lower_bound: The minimum path length.
        upper_bound: The maximum path length.
        condition: A filter expression over the relationship `r` and the node `n`. Only nodes and
            relationships that pass it are expanded.
    """

    def __init__(
        self,
        lower_bound: int = None,
        upper_bound: int = None,
        condition: str = None,
    ) -> None:
        super().__init__()
        self.lower_bound = str(lower_bound) if lower_bound is not None else ""
        self.upper_bound = str(upper_bound) if upper_bound is not None else ""
        self.condition = condition

    def __str__(self) -> str:
        """Returns the algorithm's part of the relationship pattern, for example `* ..10 (r, n | r.x > 12)`."""
        algo_str = DFS_EXPANSION

        bounds = self.to_cypher_bounds()
        if bounds != "":
            algo_str = f"{algo_str} {bounds}"

        filter_lambda = super().to_cypher_lambda(self.condition)
        if filter_lambda != "":
            algo_str = f"{algo_str} {filter_lambda}"

        return algo_str

    def to_cypher_bounds(self) -> str:
        """Returns the depth bounds as `lower..upper`, or an empty string if neither bound is set."""
        if self.lower_bound == "" and self.upper_bound == "":
            return ""

        return f"{self.lower_bound}..{self.upper_bound}"


class WeightedShortestPath(IntegratedAlgorithm):
    """Weighted shortest path (Dijkstra) for a relationship in a Cypher query.

    In Cypher, the weighted shortest path is written inside the relationship, for example:

    ```cypher
    MATCH (a {id: 723})-[r *WSHORTEST 10 (r, n | r.weight) weight_sum (r, n | r.x > 12 AND r.y < 3)]-(b {id: 882})
    RETURN *;
    ```

    Here `*WSHORTEST` names the algorithm, `10` is the maximum path length, `(r, n | r.weight)` is the
    weight lambda, `weight_sum` is the variable that holds the path's total weight and the last lambda
    filters which relationships and nodes are used.

    Args:
        upper_bound: The maximum path length.
        condition: A filter expression over the relationship `r` and the node `n`. Only nodes and
            relationships that pass it are used.
        total_weight_var: The name of the variable that holds the total weight of the returned path.
        weight_property: The relationship property used as the weight, as `r.<property>` or just
            `<property>`.

    Examples:
        Find the shortest path by `length` and return its total weight:

        ```python
        from gqlalchemy import match
        from gqlalchemy.graph_algorithms.integrated_algorithms import WeightedShortestPath

        wsp = WeightedShortestPath(weight_property="length")
        match().node(variable="a", id=1).to(variable="r", algorithm=wsp).node(variable="b", id=2).return_(
            ["a", "b", "total_weight"]
        ).execute()
        # MATCH (a {id: 1})-[r *WSHORTEST (r, n | r.length) total_weight]->(b {id: 2}) RETURN a, b, total_weight
        ```
    """

    def __init__(
        self,
        upper_bound: int = None,
        condition: str = None,
        total_weight_var: str = DEFAULT_TOTAL_WEIGHT,
        weight_property: str = DEFAULT_WEIGHT_PROPERTY,
    ) -> None:
        super().__init__()
        self.weight_property = weight_property if "." in weight_property else f"r.{weight_property}"
        self.total_weight_var = total_weight_var
        self.condition = condition
        self.upper_bound = "" if upper_bound is None else str(upper_bound)

    def __str__(self) -> str:
        algo_str = WSHORTEST_EXPANSION
        if self.upper_bound != "":
            algo_str = f"{algo_str} {self.upper_bound}"

        algo_str = f"{algo_str} {super().to_cypher_lambda(self.weight_property)} {self.total_weight_var}"

        filter_lambda = super().to_cypher_lambda(self.condition)
        if filter_lambda != "":
            algo_str = f"{algo_str} {filter_lambda}"

        return algo_str


class AllShortestPath(IntegratedAlgorithm):
    """All weighted shortest paths for a relationship in a Cypher query.

    Like [`WeightedShortestPath`][gqlalchemy.graph_algorithms.integrated_algorithms.WeightedShortestPath], but
    returns every path with the minimum total weight instead of one. In Cypher it's written inside the
    relationship, for example:

    ```cypher
    MATCH (a {id: 723})-[r *ALLSHORTEST 10 (r, n | r.weight) total_weight (r, n | r.x > 12 AND r.y < 3)]-(b {id: 882})
    RETURN *;
    ```

    Here `*ALLSHORTEST` names the algorithm, `10` is the maximum path length, `(r, n | r.weight)` is the
    weight lambda, `total_weight` is the variable that holds each path's total weight and the last lambda
    filters which relationships and nodes are used.

    Args:
        upper_bound: The maximum path length.
        condition: A filter expression over the relationship `r` and the node `n`. Only nodes and
            relationships that pass it are used.
        total_weight_var: The name of the variable that holds the total weight of each returned path.
        weight_property: The relationship property used as the weight, as `r.<property>` or just
            `<property>`.
    """

    def __init__(
        self,
        upper_bound: int = None,
        condition: str = None,
        total_weight_var: str = DEFAULT_TOTAL_WEIGHT,
        weight_property: str = DEFAULT_WEIGHT_PROPERTY,
    ) -> None:
        super().__init__()
        self.weight_property = weight_property if "." in weight_property else f"r.{weight_property}"
        self.total_weight_var = total_weight_var
        self.condition = condition
        self.upper_bound = "" if upper_bound is None else str(upper_bound)

    def __str__(self) -> str:
        algo_str = ALLSHORTEST_EXPANSION
        if self.upper_bound != "":
            algo_str = f"{algo_str} {self.upper_bound}"

        algo_str = f"{algo_str} {super().to_cypher_lambda(self.weight_property)} {self.total_weight_var}"

        filter_lambda = super().to_cypher_lambda(self.condition)
        if filter_lambda != "":
            algo_str = f"{algo_str} {filter_lambda}"

        return algo_str
