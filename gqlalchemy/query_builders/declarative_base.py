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

"""The declarative query builder base class and the partial queries it is built from.

[`DeclarativeBase`][gqlalchemy.query_builders.declarative_base.DeclarativeBase] holds the methods shared by every
query builder (`match()`, `create()`, `merge()`, `node()`, `to()`, `where()`, `return_()` and so on). Each method
appends a partial query, and [`construct_query()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.construct_query]
joins them into a Cypher query. The classes `Match`, `Create`, `Merge`, `Call`, `Unwind`, `With`, `Foreach` and
`Return` start a query with the matching clause; `gqlalchemy` exports them as the functions `match()`, `create()`,
`merge()`, `call()`, `unwind()`, `with_()`, `foreach()` and `return_()`.
"""

import re
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple, Union

from gqlalchemy.exceptions import (
    GQLAlchemyExtraKeywordArguments,
    GQLAlchemyInstantiationError,
    GQLAlchemyLiteralAndExpressionMissing,
    GQLAlchemyMissingOrder,
    GQLAlchemyOperatorTypeError,
    GQLAlchemyOrderByTypeError,
    GQLAlchemyResultQueryTypeError,
    GQLAlchemyTooLargeTupleInResultQuery,
)
from gqlalchemy.graph_algorithms.integrated_algorithms import IntegratedAlgorithm
from gqlalchemy.vendors.memgraph import Memgraph
from gqlalchemy.models import Node, Relationship
from gqlalchemy.utilities import to_cypher_labels, to_cypher_properties, to_cypher_value, to_cypher_qm_arguments
from gqlalchemy.vendors.database_client import DatabaseClient


class DeclarativeBaseTypes:
    """Names of the partial query types, stored in `PartialQuery.type`."""

    CALL = "CALL"
    CREATE = "CREATE"
    DELETE = "DELETE"
    FOREACH = "FOREACH"
    LIMIT = "LIMIT"
    LOAD_CSV = "LOAD_CSV"
    MATCH = "MATCH"
    MERGE = "MERGE"
    NODE = "NODE"
    ON_CREATE = "ON CREATE"
    ON_MATCH = "ON MATCH"
    ORDER_BY = "ORDER BY"
    RELATIONSHIP = "RELATIONSHIP"
    REMOVE = "REMOVE"
    RETURN = "RETURN"
    SET = "SET"
    SKIP = "SKIP"
    UNION = "UNION"
    UNWIND = "UNWIND"
    WHERE = "WHERE"
    WITH = "WITH"
    YIELD = "YIELD"


class MatchConstants:
    """String constants used as keys when building MATCH queries."""

    DIRECTED = "directed"
    LABELS_STR = "labels_str"
    OPTIONAL = "optional"
    PROPERTIES_STR = "properties_str"
    QUERY = "query"
    TYPE = "type"
    VARIABLE = "variable"


class Result(Enum):
    """Clauses that return results: RETURN, YIELD and WITH."""

    RETURN = 1
    YIELD = 2
    WITH = 3


class Where(Enum):
    """Keywords that start a filter condition: WHERE, AND, OR, XOR and NOT."""

    WHERE = 1
    AND = 2
    OR = 3
    XOR = 4
    NOT = 5


class Operator(Enum):
    """Operators used in `where()` and `set_()` conditions.

    `LABEL_FILTER` (`:`) checks or sets a label, `IS_NOT_NULL` is a unary operator that takes no `literal` or
    `expression`, `INCREMENT` (`+=`) updates properties from a map in `set_()`, and `SIMILAR` (`=~`) matches a
    regular expression. `ASSIGNMENT` and `EQUAL` have the same value (`=`), so `ASSIGNMENT` is an alias of `EQUAL`.
    """

    ASSIGNMENT = "="
    EQUAL = "="
    GEQ_THAN = ">="
    GREATER_THAN = ">"
    IN = "IN"
    INEQUAL = "<>"
    IS_NOT_NULL = "IS NOT NULL"
    LABEL_FILTER = ":"
    LESS_THAN = "<"
    LEQ_THAN = "<="
    NOT_EQUAL = "!="
    INCREMENT = "+="
    SIMILAR = "=~"


class Order(Enum):
    """Sort orders for `order_by()`."""

    ASC = 1
    ASCENDING = 2
    DESC = 3
    DESCENDING = 4


class NoVariablesMatchedException(Exception):
    """Raised when no variables have been matched in the query."""

    def __init__(self):
        message = "No variables have been matched in the query"
        super().__init__(message)


class InvalidMatchChainException(Exception):
    """Raised when a pattern is chained incorrectly, for example two `node()` or two `to()` calls in a row."""

    def __init__(self):
        message = "Invalid match query when linking!"
        super().__init__(message)


class PartialQuery(ABC):
    """Abstract base class for one part (usually a clause) of a Cypher query.

    Args:
        type: The partial query type, one of the
            [`DeclarativeBaseTypes`][gqlalchemy.query_builders.declarative_base.DeclarativeBaseTypes] values.
    """

    def __init__(self, type: str):
        self.type = type

    @abstractmethod
    def construct_query(self) -> str:
        """Returns the Cypher text of this partial query."""
        pass


class MatchPartialQuery(PartialQuery):
    """A MATCH or OPTIONAL MATCH clause.

    Args:
        optional: Whether to build an OPTIONAL MATCH clause.
    """

    def __init__(self, optional: bool):
        super().__init__(DeclarativeBaseTypes.MATCH)

        self.optional = optional

    def construct_query(self) -> str:
        """Returns `MATCH` or `OPTIONAL MATCH`."""
        if self.optional:
            return " OPTIONAL MATCH "

        return " MATCH "


class MergePartialQuery(PartialQuery):
    """A MERGE clause."""

    def __init__(self):
        super().__init__(DeclarativeBaseTypes.MERGE)

    def construct_query(self) -> str:
        """Returns `MERGE`."""
        return " MERGE "


class CreatePartialQuery(PartialQuery):
    """A CREATE clause."""

    def __init__(self):
        super().__init__(DeclarativeBaseTypes.CREATE)

    def construct_query(self) -> str:
        """Returns `CREATE`."""
        return " CREATE "


class OnCreatePartialQuery(PartialQuery):
    """An ON CREATE clause."""

    def __init__(self):
        super().__init__(DeclarativeBaseTypes.ON_CREATE)

    def construct_query(self) -> str:
        """Returns `ON CREATE`."""
        return " ON CREATE "


class OnMatchPartialQuery(PartialQuery):
    """An ON MATCH clause."""

    def __init__(self):
        super().__init__(DeclarativeBaseTypes.ON_MATCH)

    def construct_query(self) -> str:
        """Returns `ON MATCH`."""
        return " ON MATCH "


class CallPartialQuery(PartialQuery):
    """A CALL clause that calls a query module procedure.

    Args:
        procedure: The procedure name in the format `query_module.procedure`.
        arguments: The procedure arguments, either as a Cypher string that is inserted as is or as a tuple of values
            that are converted to Cypher values.
    """

    def __init__(self, procedure: str, arguments: Optional[Union[str, Tuple[Union[str, int, float]]]]):
        super().__init__(DeclarativeBaseTypes.CALL)

        self.procedure = procedure
        self.arguments = to_cypher_qm_arguments(arguments)

    def construct_query(self) -> str:
        """Returns the CALL clause, for example `CALL pagerank.get()`."""
        return f" CALL {self.procedure}({self.arguments if self.arguments else ''}) "


class WhereConditionPartialQuery(PartialQuery):
    """A filter condition that starts with WHERE, AND, OR or XOR, optionally followed by NOT.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator] or
            its string value.
        keyword: The keyword that starts the condition.
        is_negated: Whether to add NOT after the keyword.
        **kwargs (Any): The right-hand side, given as either `literal` (converted to a Cypher value) or `expression`
            (inserted as is). Unary operators such as `Operator.IS_NOT_NULL` take neither.

    Raises:
        GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
        GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary operator.
        GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with a
            unary operator.
    """

    _LITERAL = "literal"
    _EXPRESSION = "expression"
    # Postfix operators that take no right-hand side (no literal or expression).
    _UNARY_OPERATORS = (Operator.IS_NOT_NULL.value,)

    def __init__(self, item: str, operator: Operator, keyword: Where = Where.WHERE, is_negated: bool = False, **kwargs):
        super().__init__(type=keyword.name if not is_negated else f"{keyword.name} {Where.NOT.name}")
        self.query = self._build_where_query(item=item, operator=operator, **kwargs)

    def construct_query(self) -> str:
        """Returns the condition, for example `WHERE n.age > 18`."""
        return f" {self.type} {self.query} "

    def _build_where_query(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Builds parts of a WHERE Cypher query divided by the boolean operators."""
        literal = kwargs.get(WhereConditionPartialQuery._LITERAL)
        value = kwargs.get(WhereConditionPartialQuery._EXPRESSION)

        operator_str = operator.value if isinstance(operator, Operator) else operator

        if operator_str not in Operator._value2member_map_:
            raise GQLAlchemyOperatorTypeError(clause=self.type)

        if operator_str in WhereConditionPartialQuery._UNARY_OPERATORS:
            if literal is not None or value is not None:
                raise GQLAlchemyExtraKeywordArguments(clause=self.type)

            return " ".join([item, operator_str])

        if value is None:
            if literal is None:
                raise GQLAlchemyLiteralAndExpressionMissing(clause=self.type)

            value = to_cypher_value(literal)
        elif literal is not None:
            raise GQLAlchemyExtraKeywordArguments(clause=self.type)

        return ("" if operator_str == Operator.LABEL_FILTER.value else " ").join(
            [
                item,
                operator_str,
                value,
            ]
        )


class WhereNotConditionPartialQuery(WhereConditionPartialQuery):
    """A negated filter condition, for example `WHERE NOT n.age > 18`.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator.
        keyword: The keyword that starts the condition.
        **kwargs (Any): The right-hand side, given as either `literal` or `expression`.
    """

    def __init__(self, item: str, operator: Operator, keyword: Where = Where.WHERE, **kwargs):
        super().__init__(item=item, operator=operator, keyword=keyword, is_negated=True, **kwargs)


class AndWhereConditionPartialQuery(WhereConditionPartialQuery):
    """A filter condition that starts with AND.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator.
        **kwargs (Any): The right-hand side, given as either `literal` or `expression`.
    """

    def __init__(self, item: str, operator: Operator, **kwargs):
        super().__init__(item=item, operator=operator, keyword=Where.AND, **kwargs)


class AndNotWhereConditionPartialQuery(WhereNotConditionPartialQuery):
    """A filter condition that starts with AND NOT.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator.
        **kwargs (Any): The right-hand side, given as either `literal` or `expression`.
    """

    def __init__(self, item: str, operator: Operator, **kwargs):
        super().__init__(item=item, operator=operator, keyword=Where.AND, **kwargs)


class OrWhereConditionPartialQuery(WhereConditionPartialQuery):
    """A filter condition that starts with OR.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator.
        **kwargs (Any): The right-hand side, given as either `literal` or `expression`.
    """

    def __init__(self, item: str, operator: Operator, **kwargs):
        super().__init__(item=item, operator=operator, keyword=Where.OR, **kwargs)


class OrNotWhereConditionPartialQuery(WhereNotConditionPartialQuery):
    """A filter condition that starts with OR NOT.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator.
        **kwargs (Any): The right-hand side, given as either `literal` or `expression`.
    """

    def __init__(self, item: str, operator: Operator, **kwargs):
        super().__init__(item=item, operator=operator, keyword=Where.OR, **kwargs)


class XorWhereConditionPartialQuery(WhereConditionPartialQuery):
    """A filter condition that starts with XOR.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator.
        **kwargs (Any): The right-hand side, given as either `literal` or `expression`.
    """

    def __init__(self, item: str, operator: Operator, **kwargs):
        super().__init__(item=item, operator=operator, keyword=Where.XOR, **kwargs)


class XorNotWhereConditionPartialQuery(WhereNotConditionPartialQuery):
    """A filter condition that starts with XOR NOT.

    Args:
        item: The variable or property on the left-hand side of the condition.
        operator: The comparison operator.
        **kwargs (Any): The right-hand side, given as either `literal` or `expression`.
    """

    def __init__(self, item: str, operator: Operator, **kwargs):
        super().__init__(item=item, operator=operator, keyword=Where.XOR, **kwargs)


class NodePartialQuery(PartialQuery):
    """A node pattern, for example `(n:Person {name: "Kate"})`.

    Args:
        variable: The node variable, or `None` for an anonymous node.
        labels: The labels as Cypher text, for example `:Person`.
        properties: The properties as a Cypher map, for example `{name: "Kate"}`.
    """

    def __init__(self, variable: Optional[str], labels: str, properties: str):
        super().__init__(DeclarativeBaseTypes.NODE)

        self._variable = "" if variable is None else variable
        self._labels = labels
        self._properties = properties

    @property
    def variable(self) -> str:
        """The node variable, or an empty string for an anonymous node."""
        return self._variable

    @property
    def labels(self) -> str:
        """The labels as Cypher text."""
        return self._labels

    @property
    def properties(self) -> str:
        """The properties as a Cypher map."""
        return self._properties

    def construct_query(self) -> str:
        """Returns the node pattern."""
        return f"({self.variable}{self.labels}{' ' + self.properties if self.properties else ''})"


class RelationshipPartialQuery(PartialQuery):
    """A relationship pattern, for example `-[r:KNOWS]->`.

    Args:
        variable: The relationship variable, or `None` for an anonymous relationship.
        relationship_type: The relationship type as Cypher text, for example `:KNOWS`.
        algorithm: An integrated algorithm (such as BFS) as Cypher text, or an empty string.
        properties: The properties as a Cypher map.
        directed: Whether the relationship is directed.
        from_: Whether the relationship points to the left (`<-[]-`) instead of to the right (`-[]->`).
    """

    def __init__(
        self,
        variable: Optional[str],
        relationship_type: str,
        algorithm: str,
        properties: str,
        directed: bool,
        from_: bool,
    ):
        super().__init__(DeclarativeBaseTypes.RELATIONSHIP)

        self.directed = directed
        self._variable = "" if variable is None else variable
        self._relationship_type = relationship_type
        self._algorithm = algorithm
        self._properties = properties
        self._from = from_

    @property
    def variable(self) -> str:
        """The relationship variable, or an empty string for an anonymous relationship."""
        return self._variable

    @property
    def relationship_type(self) -> str:
        """The relationship type as Cypher text."""
        return self._relationship_type

    @property
    def algorithm(self) -> str:
        """The integrated algorithm as Cypher text, or an empty string."""
        return self._algorithm

    @property
    def properties(self) -> str:
        """The properties as a Cypher map."""
        return self._properties

    def construct_query(self) -> str:
        """Returns the relationship pattern."""
        relationship_query = f"{self.variable}{self.relationship_type}{self.algorithm}{self.properties}"

        if not self.directed:
            relationship_query = f"-[{relationship_query}]-"
            return relationship_query

        if self._from:
            relationship_query = f"<-[{relationship_query}]-"
        else:
            relationship_query = f"-[{relationship_query}]->"

        return relationship_query


class UnwindPartialQuery(PartialQuery):
    """An UNWIND clause.

    Args:
        list_expression: A Cypher expression that evaluates to a list, for example `[1, 2, 3]`.
        variable: The variable that holds each list element.
    """

    def __init__(self, list_expression: str, variable: str):
        super().__init__(DeclarativeBaseTypes.UNWIND)

        self.list_expression = list_expression
        self.variable = variable

    def construct_query(self) -> str:
        """Returns the UNWIND clause, for example `UNWIND [1, 2, 3] AS x`."""
        return f" UNWIND {self.list_expression} AS {self.variable} "


def dict_to_alias_statement(alias_dict: Dict[str, str]) -> str:
    """Returns a Cypher alias list built from a dictionary that maps expressions to aliases.

    An entry whose alias is empty or equal to the expression is written without `AS`.

    Args:
        alias_dict: A dictionary that maps expressions to alias names.

    Returns:
        The alias list, for example `n.name AS name, m`.
    """
    return ", ".join(
        f"{key} AS {value}" if value != "" and key != value else f"{key}" for (key, value) in alias_dict.items()
    )


class _ResultPartialQuery(PartialQuery):
    def __init__(
        self,
        keyword: Result,
        results: Optional[
            Union[
                str,
                Tuple[str, str],
                Dict[str, str],
                List[Union[str, Tuple[str, str]]],
                Set[Union[str, Tuple[str, str]]],
            ]
        ] = None,
    ):
        if type(self) is _ResultPartialQuery:
            raise GQLAlchemyInstantiationError(class_name=type(self).__name__)

        super().__init__(type=keyword.name)

        if results is None:
            self.query = None
        elif isinstance(results, str):
            self.query = results
        elif isinstance(results, dict):
            self.query = self._return_read_dict(results)
        elif isinstance(results, tuple):
            self.query = self._return_read_tuple(results)
        elif isinstance(results, (list, set)):
            self.query = self._return_read_iterable(results)
        else:
            raise GQLAlchemyResultQueryTypeError(clause=self.type)

    def construct_query(self) -> str:
        """Returns the RETURN, YIELD or WITH clause, with `*` when no results were given."""
        if self.query is None:
            return f" {self.type} * "

        return f" {self.type} {self.query} "

    def _return_read_iterable(
        self, iterable: Union[List[Union[str, Tuple[str, str]]], Set[Union[str, Tuple[str, str]]]]
    ):
        return ", ".join(self._return_read_item(item=item) for item in iterable)

    def _return_read_item(self, item: Union[str, Tuple]) -> str:
        if isinstance(item, str):
            return item

        if isinstance(item, tuple):
            return f"{self._return_read_tuple(item)}"

        raise GQLAlchemyResultQueryTypeError(clause=self.type)

    def _return_read_tuple(self, tuple: Tuple[str, str]) -> str:
        if len(tuple) > 2:
            raise GQLAlchemyTooLargeTupleInResultQuery(clause=self.type)

        if not isinstance(tuple[0], str) or not isinstance(tuple[1], str):
            raise GQLAlchemyResultQueryTypeError(clause=self.type)

        if tuple[0] == tuple[1] or tuple[1] == "":
            return f"{tuple[0]}"

        return f"{tuple[0]} AS {tuple[1]}"

    def _return_read_dict(self, results: Dict[str, str]):
        return f"{dict_to_alias_statement(results)}"


class WithPartialQuery(_ResultPartialQuery):
    """A WITH clause.

    Args:
        results: The expressions to pass on: a string, an `(expression, alias)` tuple, a dictionary that maps
            expressions to aliases, or a list or set of strings and tuples. `None` passes on everything (`WITH *`).

    Raises:
        GQLAlchemyResultQueryTypeError: When `results` or one of its items is of the wrong type.
        GQLAlchemyTooLargeTupleInResultQuery: When a tuple has more than two items.
    """

    def __init__(
        self,
        results: Optional[
            Union[
                str,
                Tuple[str, str],
                Dict[str, str],
                List[Union[str, Tuple[str, str]]],
                Set[Union[str, Tuple[str, str]]],
            ]
        ] = None,
    ):
        super().__init__(keyword=Result.WITH, results=results)


class UnionPartialQuery(PartialQuery):
    """A UNION or UNION ALL clause.

    Args:
        include_duplicates: Whether to keep duplicate rows (`UNION ALL`).
    """

    def __init__(self, include_duplicates: bool):
        super().__init__(DeclarativeBaseTypes.UNION)

        self.include_duplicates = include_duplicates

    def construct_query(self) -> str:
        """Returns `UNION` or `UNION ALL`."""
        return f" UNION{f' ALL' if self.include_duplicates else ''} "


class DeletePartialQuery(PartialQuery):
    """A DELETE or DETACH DELETE clause.

    Args:
        variable_expressions: The variable or list of variables of the nodes and relationships to delete.
        detach: Whether to also delete the relationships of deleted nodes (`DETACH DELETE`).
    """

    def __init__(self, variable_expressions: Union[str, List[str]], detach: bool):
        super().__init__(DeclarativeBaseTypes.DELETE)

        self._variable_expressions = variable_expressions
        self.detach = detach

    @property
    def variable_expressions(self) -> str:
        """The variable or list of variables to delete."""
        return self._variable_expressions

    def construct_query(self) -> str:
        """Returns the DELETE clause, for example `DETACH DELETE n`."""
        return f" {'DETACH' if self.detach else ''} DELETE {', '.join(self.variable_expressions) if isinstance(self.variable_expressions, list) else self.variable_expressions} "


class RemovePartialQuery(PartialQuery):
    """A REMOVE clause.

    Args:
        items: The label or property, or a list of them, to remove, for example `n.name` or `n:Person`.
    """

    def __init__(self, items: Union[str, List[str]]):
        super().__init__(DeclarativeBaseTypes.REMOVE)

        self._items = items

    @property
    def items(self) -> str:
        """The label or property, or list of them, to remove."""
        return self._items

    def construct_query(self) -> str:
        """Returns the REMOVE clause, for example `REMOVE n.name`."""
        return f" REMOVE {', '.join(self.items) if isinstance(self.items, list) else self.items} "


class YieldPartialQuery(_ResultPartialQuery):
    """A YIELD clause.

    Args:
        results: The procedure results to yield: a string, an `(expression, alias)` tuple, a dictionary that maps
            results to aliases, or a list or set of strings and tuples. `None` yields everything (`YIELD *`).

    Raises:
        GQLAlchemyResultQueryTypeError: When `results` or one of its items is of the wrong type.
        GQLAlchemyTooLargeTupleInResultQuery: When a tuple has more than two items.
    """

    def __init__(
        self,
        results: Optional[
            Union[
                str,
                Tuple[str, str],
                Dict[str, str],
                List[Union[str, Tuple[str, str]]],
                Set[Union[str, Tuple[str, str]]],
            ]
        ] = None,
    ):
        super().__init__(keyword=Result.YIELD, results=results)


class ReturnPartialQuery(_ResultPartialQuery):
    """A RETURN clause.

    Args:
        results: The expressions to return: a string, an `(expression, alias)` tuple, a dictionary that maps
            expressions to aliases, or a list or set of strings and tuples. `None` returns everything (`RETURN *`).

    Raises:
        GQLAlchemyResultQueryTypeError: When `results` or one of its items is of the wrong type.
        GQLAlchemyTooLargeTupleInResultQuery: When a tuple has more than two items.
    """

    def __init__(
        self,
        results: Optional[
            Union[
                str,
                Tuple[str, str],
                Dict[str, str],
                List[Union[str, Tuple[str, str]]],
                Set[Union[str, Tuple[str, str]]],
            ]
        ] = None,
    ):
        super().__init__(keyword=Result.RETURN, results=results)


class OrderByPartialQuery(PartialQuery):
    """An ORDER BY clause.

    Args:
        properties: A property, a `(property, Order)` tuple, or a list of them.

    Raises:
        GQLAlchemyOrderByTypeError: When an item is neither a string nor a tuple.
        GQLAlchemyMissingOrder: When the second item of a tuple is not an
            [`Order`][gqlalchemy.query_builders.declarative_base.Order].
    """

    def __init__(self, properties: Union[str, Tuple[str, Order], List[Union[str, Tuple[str, Order]]]]):
        super().__init__(DeclarativeBaseTypes.ORDER_BY)

        self.query = (
            self._order_by_read_list(properties)
            if isinstance(properties, list)
            else self._order_by_read_item(properties)
        )

    def construct_query(self) -> str:
        """Returns the ORDER BY clause, for example `ORDER BY n.name DESC`."""
        return f" {self.type} {self.query} "

    def _order_by_read_item(self, item: Union[str, Tuple[str, Order]]) -> str:
        if isinstance(item, str):
            return item
        elif isinstance(item, tuple):
            return f"{self._order_by_read_tuple(item)}"
        else:
            raise GQLAlchemyOrderByTypeError

    def _order_by_read_list(self, property: List[Union[str, Tuple[str, Order]]]):
        return ", ".join(self._order_by_read_item(item=item) for item in property)

    def _order_by_read_tuple(self, tuple: Tuple[str, Order]) -> str:
        if not isinstance(tuple[1], Order):
            raise GQLAlchemyMissingOrder

        return f"{tuple[0]} {tuple[1].name}"


class LimitPartialQuery(PartialQuery):
    """A LIMIT clause.

    Args:
        integer_expression: The maximum number of rows, as an integer or a Cypher expression.
    """

    def __init__(self, integer_expression: Union[str, int]):
        super().__init__(DeclarativeBaseTypes.LIMIT)

        self.integer_expression = integer_expression

    def construct_query(self) -> str:
        """Returns the LIMIT clause."""
        return f" LIMIT {self.integer_expression} "


class SkipPartialQuery(PartialQuery):
    """A SKIP clause.

    Args:
        integer_expression: The number of rows to skip, as an integer or a Cypher expression.
    """

    def __init__(self, integer_expression: Union[str, int]):
        super().__init__(DeclarativeBaseTypes.SKIP)

        self.integer_expression = integer_expression

    def construct_query(self) -> str:
        """Returns the SKIP clause."""
        return f" SKIP {self.integer_expression} "


class AddStringPartialQuery(PartialQuery):
    """Custom Cypher text added to the query as is.

    Args:
        custom_cypher: The Cypher text.
    """

    def __init__(self, custom_cypher: str):
        super().__init__(DeclarativeBaseTypes.SKIP)

        self.custom_cypher = custom_cypher

    def construct_query(self) -> str:
        """Returns the custom Cypher text unchanged."""
        return f"{self.custom_cypher}"


class ForeachPartialQuery(PartialQuery):
    """A FOREACH clause.

    Args:
        variable: The variable that holds each list element.
        expression: A Cypher expression that evaluates to a list.
        update_clauses: The update clauses (SET, REMOVE, CREATE, MERGE, DELETE or FOREACH) to run for each element,
            as Cypher text.
    """

    def __init__(self, variable: str, expression: str, update_clauses: str):
        super().__init__(DeclarativeBaseTypes.FOREACH)
        self._variable = variable
        self._expression = expression
        self._update_clauses = update_clauses

    @property
    def variable(self) -> str:
        """The variable that holds each list element."""
        return self._variable

    @property
    def expression(self) -> str:
        """The list expression."""
        return self._expression

    @property
    def update_clauses(self) -> str:
        """The update clauses as Cypher text."""
        return self._update_clauses

    def construct_query(self) -> str:
        """Returns the FOREACH clause, for example `FOREACH ( i IN [1, 2] | CREATE (n {id: i}) )`."""
        return f" FOREACH ( {self.variable} IN {self.expression} | {self.update_clauses} ) "


class SetPartialQuery(PartialQuery):
    """A SET clause.

    Args:
        item: The variable or property to set.
        operator: `Operator.ASSIGNMENT` (`=`), `Operator.INCREMENT` (`+=`) or `Operator.LABEL_FILTER` (`:`).
        **kwargs (Any): The value, given as either `literal` (converted to a Cypher value) or `expression` (inserted as is).

    Raises:
        GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
        GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given.
        GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given.
    """

    _LITERAL = "literal"
    _EXPRESSION = "expression"

    def __init__(self, item: str, operator: Operator, **kwargs):
        super().__init__(DeclarativeBaseTypes.SET)

        self.query = self._build_set_query(item=item, operator=operator, **kwargs)

    def construct_query(self) -> str:
        """Returns the SET clause, for example `SET n.name = "Kate"`."""
        return f" {self.type} {self.query}"

    def _build_set_query(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Builds parts of a SET Cypher query divided by the boolean operators."""
        literal = kwargs.get(SetPartialQuery._LITERAL)
        value = kwargs.get(SetPartialQuery._EXPRESSION)

        operator_str = operator.value if isinstance(operator, Operator) else operator

        if operator_str not in Operator._value2member_map_:
            raise GQLAlchemyOperatorTypeError(clause=self.type)

        if value is None:
            if literal is None:
                raise GQLAlchemyLiteralAndExpressionMissing(clause=self.type)

            value = to_cypher_value(literal)
        elif literal is not None:
            raise GQLAlchemyExtraKeywordArguments(clause=self.type)

        return ("" if operator_str == Operator.LABEL_FILTER.value else " ").join(
            [
                item,
                operator_str,
                value,
            ]
        )


class DeclarativeBase(ABC):
    """Base class of the query builders, with the methods that add clauses and patterns to a query.

    Each method appends a partial query and returns the builder, so calls can be chained. Call
    [`execute()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.execute] to run the query or
    [`construct_query()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.construct_query] to get it as a
    string.

    Args:
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client with the default connection settings.

    Examples:
        Build a query and return it as a string:

        ```python
        from gqlalchemy import match
        from gqlalchemy.query_builders.memgraph_query_builder import Operator

        query = (
            match()
            .node(labels="Person", variable="p")
            .where(item="p.age", operator=Operator.GREATER_THAN, literal=18)
            .return_(results="p")
            .construct_query()
        )
        # MATCH (p:Person) WHERE p.age > 18 RETURN p;
        ```
    """

    def __init__(self, connection: Optional[DatabaseClient] = None):
        self._query: List[PartialQuery] = []
        self._connection = connection if connection is not None else Memgraph()
        self._fetch_results: bool = False

    def match(self, optional: bool = False) -> "DeclarativeBase":
        """Adds a MATCH clause, which finds data that matches the pattern that follows.

        Args:
            optional: Whether to add OPTIONAL MATCH, which fills missing parts of the pattern with null values
                instead of dropping the row.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Examples:
            Get all nodes with a certain label:

            ```python
            match().node(labels="Country", variable="c").return_(results="c").execute()
            # MATCH (c:Country) RETURN c;
            ```

            Get a relationship of a certain type that connects two nodes with certain labels:

            ```python
            (
                match()
                .node(labels="Town", variable="t")
                .to(relationship_type="BELONGS_TO", variable="b")
                .node(labels="Country", variable="c")
                .return_(results="b")
                .execute()
            )
            # MATCH (t:Town)-[b:BELONGS_TO]->(c:Country) RETURN b;
            ```

            Add an optional pattern:

            ```python
            (
                match()
                .node(labels="Person", variable="p")
                .match(optional=True)
                .node(variable="p")
                .to(relationship_type="FRIENDS_WITH")
                .node(variable="f")
                .return_(results=["p", "f"])
                .execute()
            )
            # MATCH (p:Person) OPTIONAL MATCH (p)-[:FRIENDS_WITH]->(f) RETURN p, f;
            ```
        """
        self._query.append(MatchPartialQuery(optional))

        return self

    def merge(self) -> "DeclarativeBase":
        """Adds a MERGE clause, which makes sure the pattern that follows exists in the database.

        If the pattern is not found, it is created. In a way, MERGE is a combination of MATCH and CREATE. MERGE
        doesn't take a WHERE clause: give the properties to match in the pattern instead.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Merge a node with properties:

            ```python
            merge().node(labels="City", variable="city", name="London").return_(results="city").execute()
            # MERGE (city:City {name: "London"}) RETURN city;
            ```
        """
        self._query.append(MergePartialQuery())

        return self

    def create(self) -> "DeclarativeBase":
        """Adds a CREATE clause, which creates the nodes and relationships in the pattern that follows.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Create a single node:

            ```python
            create().node(labels="Person", variable="p").return_(results="p").execute()
            # CREATE (p:Person) RETURN p;
            ```
        """
        self._query.append(CreatePartialQuery())

        return self

    def on_create(self) -> "DeclarativeBase":
        """Prefix a SET clause so it only applies when a preceding MERGE
        creates the pattern. Follow this with `set_()`.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Set a property only when the node is created:

            Python: `merge().node(variable='n', labels='Person', name='Ana').on_create().set_(item='n.created', operator=Operator.ASSIGNMENT, literal=True).return_().execute()`
            Cypher: `MERGE (n:Person {name: 'Ana'}) ON CREATE SET n.created = true RETURN *;`
        """
        self._query.append(OnCreatePartialQuery())

        return self

    def on_match(self) -> "DeclarativeBase":
        """Prefix a SET clause so it only applies when a preceding MERGE
        matches an existing pattern. Follow this with `set_()`.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Set a property only when the node already exists:

            Python: `merge().node(variable='n', labels='Person', name='Ana').on_match().set_(item='n.seen', operator=Operator.ASSIGNMENT, literal=True).return_().execute()`
            Cypher: `MERGE (n:Person {name: 'Ana'}) ON MATCH SET n.seen = true RETURN *;`
        """
        self._query.append(OnMatchPartialQuery())

        return self

    def call(
        self, procedure: str, arguments: Optional[Union[str, Tuple[Union[str, int, float]]]] = None
    ) -> "DeclarativeBase":
        """Adds a CALL clause, which calls a query module procedure.

        Args:
            procedure: The procedure name in the format `query_module.procedure`.
            arguments: The procedure arguments, either as a Cypher string that is inserted as is (so string values
                need their own quotes) or as a tuple of values that are converted to Cypher values.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Examples:
            Call a procedure with no arguments:

            ```python
            call("pagerank.get").yield_().return_().execute()
            # CALL pagerank.get() YIELD * RETURN *;
            ```

            Call a procedure with arguments given as Cypher text:

            ```python
            (
                call("json_util.load_from_url", "'https://some-url.com'")
                .yield_("objects")
                .return_(results="objects")
                .execute()
            )
            # CALL json_util.load_from_url('https://some-url.com') YIELD objects RETURN objects;
            ```

            Call a procedure with arguments given as a tuple of values:

            ```python
            (
                call("json_util.load_from_url", ("https://some-url.com",))
                .yield_("objects")
                .return_(results="objects")
                .execute()
            )
            # CALL json_util.load_from_url("https://some-url.com") YIELD objects RETURN objects;
            ```
        """
        self._query.append(CallPartialQuery(procedure, arguments))

        return self

    def node(
        self,
        labels: Union[str, List[str], None] = "",
        variable: Optional[str] = None,
        node: Optional["Node"] = None,
        **kwargs,
    ) -> "DeclarativeBase":
        """Adds a node pattern to the query.

        Args:
            labels: The label or list of labels of the node.
            variable: The variable that refers to the node in the rest of the query.
            node: A [`Node`][gqlalchemy.models.Node] object to take the labels and properties from. When given,
                `labels` and `**kwargs` are ignored.
            **kwargs (Any): The properties of the node.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            InvalidMatchChainException: When the previous part of the query is also a node pattern.

        Example:
            Create a node and return it:

            ```python
            create().node(labels="Person", variable="n", first_name="Kate").return_(results="n").execute()
            # CREATE (n:Person {first_name: "Kate"}) RETURN n;
            ```
        """
        if not self._is_linking_valid_with_query(DeclarativeBaseTypes.NODE):
            raise InvalidMatchChainException()

        if node is None:
            labels_str = to_cypher_labels(labels)
            properties_str = to_cypher_properties(kwargs)
        else:
            labels_str = to_cypher_labels(node._labels)
            properties_str = to_cypher_properties(node._properties)

        self._query.append(NodePartialQuery(variable, labels_str, properties_str))

        return self

    def to(
        self,
        relationship_type: Optional[str] = "",
        directed: Optional[bool] = True,
        variable: Optional[str] = None,
        relationship: Optional["Relationship"] = None,
        algorithm: Optional[IntegratedAlgorithm] = None,
        **kwargs,
    ) -> "DeclarativeBase":
        """Adds a relationship pattern that points from the previous node to the next one (`-[]->`).

        Args:
            relationship_type: The type of the relationship.
            directed: Whether the relationship is directed. If `False`, the pattern is `-[]-`.
            variable: The variable that refers to the relationship in the rest of the query.
            relationship: A [`Relationship`][gqlalchemy.models.Relationship] object to take the type and properties
                from. When given, `relationship_type` and `**kwargs` are ignored.
            algorithm: An integrated algorithm, such as
                [`BreadthFirstSearch`][gqlalchemy.graph_algorithms.integrated_algorithms.BreadthFirstSearch], to
                expand the relationship with.
            **kwargs (Any): The properties of the relationship.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            InvalidMatchChainException: When the previous part of the query is also a relationship pattern.

        Example:
            Match and return a relationship:

            ```python
            (
                match()
                .node(labels="Town", variable="t")
                .to(relationship_type="BELONGS_TO", variable="b")
                .node(labels="Country", variable="c")
                .return_(results="b")
                .execute()
            )
            # MATCH (t:Town)-[b:BELONGS_TO]->(c:Country) RETURN b;
            ```
        """
        if not self._is_linking_valid_with_query(DeclarativeBaseTypes.RELATIONSHIP):
            raise InvalidMatchChainException()

        if relationship is None:
            type_str = to_cypher_labels(relationship_type)
            properties_str = to_cypher_properties(kwargs)
        else:
            type_str = to_cypher_labels(relationship._type)
            properties_str = to_cypher_properties(relationship._properties)

        self._query.append(
            RelationshipPartialQuery(
                variable=variable,
                relationship_type=type_str,
                algorithm="" if algorithm is None else str(algorithm),
                properties=properties_str,
                directed=bool(directed),
                from_=False,
            )
        )

        return self

    def from_(
        self,
        relationship_type: Optional[str] = "",
        directed: Optional[bool] = True,
        variable: Optional[str] = None,
        relationship: Optional["Relationship"] = None,
        algorithm: Optional[IntegratedAlgorithm] = None,
        **kwargs,
    ) -> "Match":
        """Adds a relationship pattern that points from the next node to the previous one (`<-[]-`).

        Args:
            relationship_type: The type of the relationship.
            directed: Whether the relationship is directed. If `False`, the pattern is `-[]-`.
            variable: The variable that refers to the relationship in the rest of the query.
            relationship: A [`Relationship`][gqlalchemy.models.Relationship] object to take the type and properties
                from. When given, `relationship_type` and `**kwargs` are ignored.
            algorithm: An integrated algorithm, such as
                [`BreadthFirstSearch`][gqlalchemy.graph_algorithms.integrated_algorithms.BreadthFirstSearch], to
                expand the relationship with.
            **kwargs (Any): The properties of the relationship.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            InvalidMatchChainException: When the previous part of the query is also a relationship pattern.

        Example:
            Match and return a relationship:

            ```python
            (
                match()
                .node(labels="Country", variable="c")
                .from_(relationship_type="BELONGS_TO", variable="b")
                .node(labels="Town", variable="t")
                .return_(results="b")
                .execute()
            )
            # MATCH (c:Country)<-[b:BELONGS_TO]-(t:Town) RETURN b;
            ```
        """
        if not self._is_linking_valid_with_query(DeclarativeBaseTypes.RELATIONSHIP):
            raise InvalidMatchChainException()

        if relationship is None:
            type_str = to_cypher_labels(relationship_type)
            properties_str = to_cypher_properties(kwargs)
        else:
            type_str = to_cypher_labels(relationship._type)
            properties_str = to_cypher_properties(relationship._properties)

        self._query.append(
            RelationshipPartialQuery(
                variable=variable,
                relationship_type=type_str,
                algorithm="" if algorithm is None else str(algorithm),
                properties=properties_str,
                directed=bool(directed),
                from_=True,
            )
        )

        return self

    def where(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds a WHERE clause that filters the results by a condition.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value, such as `"="`.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given. Unary operators
                such as `Operator.IS_NOT_NULL` take neither.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter results by the equality of the `name` properties of two connected nodes:

            ```python
            (
                match()
                .node(variable="n")
                .to()
                .node(variable="m")
                .where(item="n.name", operator=Operator.EQUAL, expression="m.name")
                .return_()
            )
            # MATCH (n)-[]->(m) WHERE n.name = m.name RETURN *;
            ```

            Filter results by a node label:

            ```python
            match().node(variable="n").where(item="n", operator=Operator.LABEL_FILTER, expression="User").return_()
            # MATCH (n) WHERE n:User RETURN *;
            ```

            Filter results by comparing a node property with a literal:

            ```python
            match().node(variable="n").where(item="n.age", operator=Operator.GREATER_THAN, literal=18).return_()
            # MATCH (n) WHERE n.age > 18 RETURN *;
            ```

            Filter results by property existence, with a unary operator (no `literal` or `expression`):

            ```python
            match().node(variable="n").where(item="n.name", operator=Operator.IS_NOT_NULL).return_()
            # MATCH (n) WHERE n.name IS NOT NULL RETURN *;
            ```
        """
        # WHERE item operator (literal | expression)
        # item: variable | property
        # expression: label | property
        self._query.append(WhereConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def where_not(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds a WHERE NOT clause that filters out the results that match a condition.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value, such as `"="`.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary
                operator.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter out results where the `name` properties of two connected nodes are equal:

            ```python
            (
                match()
                .node(variable="n")
                .to()
                .node(variable="m")
                .where_not(item="n.name", operator="=", expression="m.name")
                .return_()
            )
            # MATCH (n)-[]->(m) WHERE NOT n.name = m.name RETURN *;
            ```
        """
        self._query.append(WhereNotConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def and_where(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds an AND condition to the preceding WHERE clause.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary
                operator.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter results by a node label and a property:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n", operator=Operator.LABEL_FILTER, expression="User")
                .and_where(item="n.age", operator=Operator.GREATER_THAN, literal=18)
                .return_()
            )
            # MATCH (n) WHERE n:User AND n.age > 18 RETURN *;
            ```
        """
        self._query.append(AndWhereConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def and_not_where(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds an AND NOT condition to the preceding WHERE clause.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary
                operator.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter results by a node label and the negation of a property condition:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n", operator=Operator.LABEL_FILTER, expression="User")
                .and_not_where(item="n.age", operator=Operator.GREATER_THAN, literal=18)
                .return_()
            )
            # MATCH (n) WHERE n:User AND NOT n.age > 18 RETURN *;
            ```
        """
        self._query.append(AndNotWhereConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def or_where(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds an OR condition to the preceding WHERE clause.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary
                operator.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter results by a node label or a property:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n", operator=Operator.LABEL_FILTER, expression="User")
                .or_where(item="n.age", operator=Operator.GREATER_THAN, literal=18)
                .return_()
            )
            # MATCH (n) WHERE n:User OR n.age > 18 RETURN *;
            ```
        """
        self._query.append(OrWhereConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def or_not_where(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds an OR NOT condition to the preceding WHERE clause.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary
                operator.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter results by a node label or the negation of a property condition:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n", operator=Operator.LABEL_FILTER, expression="User")
                .or_not_where(item="n.age", operator=Operator.GREATER_THAN, literal=18)
                .return_()
            )
            # MATCH (n) WHERE n:User OR NOT n.age > 18 RETURN *;
            ```
        """
        self._query.append(OrNotWhereConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def xor_where(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds an XOR condition to the preceding WHERE clause.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary
                operator.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter results by either a node label or a property, but not both:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n", operator=Operator.LABEL_FILTER, expression="User")
                .xor_where(item="n.age", operator=Operator.GREATER_THAN, literal=18)
                .return_()
            )
            # MATCH (n) WHERE n:User XOR n.age > 18 RETURN *;
            ```
        """
        self._query.append(XorWhereConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def xor_not_where(self, item: str, operator: Operator, **kwargs) -> "DeclarativeBase":
        """Adds an XOR NOT condition to the preceding WHERE clause.

        Args:
            item: The variable or property on the left-hand side of the condition.
            operator: The comparison operator, an [`Operator`][gqlalchemy.query_builders.declarative_base.Operator]
                or its string value.
            **kwargs (Any): The right-hand side of the condition, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float or string (strings get
                quotes).
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given for a binary
                operator.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given, or either is given with
                a unary operator.

        Examples:
            Filter results by a node label XOR the negation of a property condition:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n", operator=Operator.LABEL_FILTER, expression="User")
                .xor_not_where(item="n.age", operator=Operator.GREATER_THAN, literal=18)
                .return_()
            )
            # MATCH (n) WHERE n:User XOR NOT n.age > 18 RETURN *;
            ```
        """
        self._query.append(XorNotWhereConditionPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def unwind(self, list_expression: str, variable: str) -> "DeclarativeBase":
        """Adds an UNWIND clause, which turns a list into individual rows.

        Args:
            list_expression: A Cypher expression that evaluates to a list, for example `"[1, 2, 3]"`.
            variable: The variable that holds each list element.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Unwind a list and return each element:

            ```python
            unwind(list_expression="[1, 2, 3, null]", variable="x").return_(results=["x", ("'val'", "y")]).execute()
            # UNWIND [1, 2, 3, null] AS x RETURN x, 'val' AS y;
            ```
        """
        self._query.append(UnwindPartialQuery(list_expression, variable))

        return self

    def with_(
        self,
        results: Optional[
            Union[
                str,
                Tuple[str, str],
                Dict[str, str],
                List[Union[str, Tuple[str, str]]],
                Set[Union[str, Tuple[str, str]]],
            ]
        ] = None,
    ) -> "DeclarativeBase":
        """Adds a WITH clause, which passes the results of one part of the query on to the next.

        Args:
            results: The expressions to pass on: a string, an `(expression, alias)` tuple, a dictionary that maps
                expressions to aliases, or a list or set of strings and tuples. `None` passes on everything
                (`WITH *`).

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyResultQueryTypeError: When `results` or one of its items is of the wrong type.
            GQLAlchemyTooLargeTupleInResultQuery: When a tuple has more than two items.

        Examples:
            Pass a variable on to the next part of the query:

            ```python
            match().node(variable="n").with_(results="n").return_(results="n").execute()
            # MATCH (n) WITH n RETURN n;
            ```

            Pass a property on under an alias:

            ```python
            match().node(labels="Person", variable="p").with_(results={"p.name": "name"}).return_(results="name")
            # MATCH (p:Person) WITH p.name AS name RETURN name;
            ```
        """
        self._query.append(WithPartialQuery(results))

        return self

    def union(self, include_duplicates: Optional[bool] = True) -> "DeclarativeBase":
        """Adds a UNION clause, which combines the results of the queries before and after it.

        Args:
            include_duplicates: Whether to keep duplicate rows (`UNION ALL`) or remove them (`UNION`).

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Examples:
            Combine queries and keep duplicates:

            ```python
            (
                match()
                .node(variable="c", labels="Country")
                .return_(results=("c.name", "columnName"))
                .union()
                .match()
                .node(variable="p", labels="Person")
                .return_(results=("p.name", "columnName"))
                .execute()
            )
            # MATCH (c:Country) RETURN c.name AS columnName UNION ALL MATCH (p:Person) RETURN p.name AS columnName;
            ```

            Combine queries and remove duplicates:

            ```python
            (
                match()
                .node(variable="c", labels="Country")
                .return_(results=("c.name", "columnName"))
                .union(include_duplicates=False)
                .match()
                .node(variable="p", labels="Person")
                .return_(results=("p.name", "columnName"))
                .execute()
            )
            # MATCH (c:Country) RETURN c.name AS columnName UNION MATCH (p:Person) RETURN p.name AS columnName;
            ```
        """
        self._query.append(UnionPartialQuery(include_duplicates))

        return self

    def delete(self, variable_expressions: Union[str, List[str]], detach: Optional[bool] = False) -> "DeclarativeBase":
        """Adds a DELETE clause, which deletes nodes and relationships from the database.

        Args:
            variable_expressions: The variable or list of variables of the nodes and relationships to delete.
            detach: Whether to also delete the relationships of deleted nodes (`DETACH DELETE`). A node that still
                has relationships can't be deleted without it.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Examples:
            Delete a node:

            ```python
            match().node(labels="Node1", variable="n1").delete(variable_expressions="n1").execute()
            # MATCH (n1:Node1) DELETE n1;
            ```

            Delete a node and its relationships:

            ```python
            match().node(labels="Node1", variable="n1").delete(variable_expressions="n1", detach=True).execute()
            # MATCH (n1:Node1) DETACH DELETE n1;
            ```
        """
        self._query.append(DeletePartialQuery(variable_expressions, detach))

        return self

    def remove(self, items: Union[str, List[str]]) -> "DeclarativeBase":
        """Adds a REMOVE clause, which removes labels and properties from nodes and relationships.

        Args:
            items: The label or property, or a list of them, to remove, for example `"n.name"` or `"n:Person"`.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Remove a property from a node:

            ```python
            (
                match()
                .node(labels="Country", variable="n", name="United Kingdom")
                .remove(items="n.name")
                .return_(results="n")
                .execute()
            )
            # MATCH (n:Country {name: "United Kingdom"}) REMOVE n.name RETURN n;
            ```
        """
        self._query.append(RemovePartialQuery(items))

        return self

    def yield_(
        self,
        results: Optional[
            Union[
                str,
                Tuple[str, str],
                Dict[str, str],
                List[Union[str, Tuple[str, str]]],
                Set[Union[str, Tuple[str, str]]],
            ]
        ] = None,
    ) -> "DeclarativeBase":
        """Adds a YIELD clause, which selects the procedure results to use after a CALL clause.

        Args:
            results: The procedure results to yield: a string, an `(expression, alias)` tuple, a dictionary that
                maps results to aliases, or a list or set of strings and tuples. `None` yields everything
                (`YIELD *`).

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyResultQueryTypeError: When `results` or one of its items is of the wrong type.
            GQLAlchemyTooLargeTupleInResultQuery: When a tuple has more than two items.

        Examples:
            Yield all results of a procedure:

            ```python
            call(procedure="pagerank.get").yield_().return_().execute()
            # CALL pagerank.get() YIELD * RETURN *;
            ```

            Yield some results of a procedure:

            ```python
            call(procedure="pagerank.get").yield_(results=["node", "rank"]).return_(results=["node", "rank"]).execute()
            # CALL pagerank.get() YIELD node, rank RETURN node, rank;
            ```
        """
        self._query.append(YieldPartialQuery(results))

        return self

    def return_(
        self,
        results: Optional[
            Union[
                str,
                Tuple[str, str],
                Dict[str, str],
                List[Union[str, Tuple[str, str]]],
                Set[Union[str, Tuple[str, str]]],
            ]
        ] = None,
    ) -> "DeclarativeBase":
        """Adds a RETURN clause, which defines the results of the query.

        After `return_()`, [`execute()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.execute] fetches
        and returns the results.

        Args:
            results: The expressions to return: a string, an `(expression, alias)` tuple, a dictionary that maps
                expressions to aliases, or a list or set of strings and tuples. `None` returns everything
                (`RETURN *`).

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyResultQueryTypeError: When `results` or one of its items is of the wrong type.
            GQLAlchemyTooLargeTupleInResultQuery: When a tuple has more than two items.

        Examples:
            Return all variables from a query:

            ```python
            match().node(labels="Person", variable="p").return_().execute()
            # MATCH (p:Person) RETURN *;
            ```

            Return specific variables, one of them under an alias:

            ```python
            (
                match()
                .node(labels="Person", variable="p1")
                .to()
                .node(labels="Person", variable="p2")
                .return_(results=[("p1", "first"), "p2"])
                .execute()
            )
            # MATCH (p1:Person)-[]->(p2:Person) RETURN p1 AS first, p2;
            ```
        """
        self._query.append(ReturnPartialQuery(results=results))
        self._fetch_results = True

        return self

    def order_by(
        self, properties: Union[str, Tuple[str, Order], List[Union[str, Tuple[str, Order]]]]
    ) -> "DeclarativeBase":
        """Adds an ORDER BY clause, which sorts the results.

        Args:
            properties: The property to sort by, a `(property, Order)` tuple, or a list of them. A property without
                an [`Order`][gqlalchemy.query_builders.declarative_base.Order] is sorted in ascending order.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOrderByTypeError: When an item is neither a string nor a tuple.
            GQLAlchemyMissingOrder: When the second item of a tuple is not an `Order`.

        Examples:
            Sort results by `n.name` in ascending order and by `n.last_name` in descending order:

            ```python
            match().node(variable="n").return_().order_by(properties=["n.name", ("n.last_name", Order.DESC)]).execute()
            # MATCH (n) RETURN * ORDER BY n.name, n.last_name DESC;
            ```
        """
        self._query.append(OrderByPartialQuery(properties=properties))

        return self

    def limit(self, integer_expression: Union[str, int]) -> "DeclarativeBase":
        """Adds a LIMIT clause, which limits the number of returned rows.

        Args:
            integer_expression: The maximum number of rows, as an integer or a Cypher expression.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Return at most ten results:

            ```python
            match().node(labels="Person", variable="p").return_().limit(integer_expression=10).execute()
            # MATCH (p:Person) RETURN * LIMIT 10;
            ```
        """
        self._query.append(LimitPartialQuery(integer_expression))

        return self

    def skip(self, integer_expression: Union[str, int]) -> "DeclarativeBase":
        """Adds a SKIP clause, which skips a number of rows from the start of the results.

        Args:
            integer_expression: The number of rows to skip, as an integer or a Cypher expression.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Skip the first result:

            ```python
            match().node(variable="n").return_(results="n").skip(integer_expression=1).execute()
            # MATCH (n) RETURN n SKIP 1;
            ```
        """
        self._query.append(SkipPartialQuery(integer_expression))

        return self

    def add_custom_cypher(self, custom_cypher: str) -> "DeclarativeBase":
        """Adds custom Cypher text to the query as is.

        No space is added around the text, so start it with a space when it follows another part of the query. If
        the text contains ` RETURN `, [`execute()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.execute]
        fetches and returns the results.

        Args:
            custom_cypher: The Cypher text to add.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Add a condition written in Cypher:

            ```python
            match().node(variable="n").add_custom_cypher(" WHERE n.age > 18").return_(results="n").execute()
            # MATCH (n) WHERE n.age > 18 RETURN n;
            ```
        """
        self._query.append(AddStringPartialQuery(custom_cypher))
        if " RETURN " in custom_cypher:
            self._fetch_results = True

        return self

    def get_single(self, retrieve: str) -> Any:
        """Runs the query and returns one value from the first result.

        Args:
            retrieve: The name of the returned variable or alias whose value to return.

        Returns:
            The value of `retrieve` in the first result, or `None` if the query returned no results.

        Raises:
            KeyError: When the first result has no `retrieve` key.

        Example:
            Get the name of one person:

            ```python
            match().node(labels="Person", variable="p").return_(results=("p.name", "name")).limit(1).get_single("name")
            # MATCH (p:Person) RETURN p.name AS name LIMIT 1;
            ```
        """
        query = self._construct_query()

        result = next(self._connection.execute_and_fetch(query), None)

        if result:
            return result[retrieve]
        return result

    def foreach(
        self, variable: str, expression: str, update_clause: Union[str, List[str], Set[str]]
    ) -> "DeclarativeBase":
        """Adds a FOREACH clause, which runs update clauses for every element of a list.

        Args:
            variable: The variable that holds each list element.
            expression: A Cypher expression that evaluates to a list.
            update_clause: One or more Cypher update clauses (SET, REMOVE, CREATE, MERGE, DELETE or FOREACH) as
                Cypher text. A list of clauses is joined with spaces.

        Returns:
            A `DeclarativeBase` instance for constructing queries.

        Example:
            Create a node for each number in a list:

            ```python
            from gqlalchemy import QueryBuilder
            from gqlalchemy.utilities import CypherVariable

            update_clause = QueryBuilder().create().node(variable="n", id=CypherVariable("i"))
            QueryBuilder().foreach("i", "[1, 2, 3]", update_clause.construct_query()).execute()
            # FOREACH ( i IN [1, 2, 3] | CREATE (n {id: i}) );
            ```
        """
        if isinstance(update_clause, list):
            update_clause = " ".join(update_clause)

        self._query.append(ForeachPartialQuery(variable, expression, update_clause))

        return self

    def set_(self, item: str, operator: Operator, **kwargs):
        """Adds a SET clause, which sets labels and properties on nodes and relationships.

        Args:
            item: The variable or property to set.
            operator: `Operator.ASSIGNMENT` (`=`) to set a property or replace all properties with a map,
                `Operator.INCREMENT` (`+=`) to update properties from a map, or `Operator.LABEL_FILTER` (`:`) to add
                a label.
            **kwargs (Any): The value, given as one of the keyword arguments below.

        Keyword Args:
            literal (Any): A value that is converted to a Cypher value, such as an int, float, string or dictionary.
            expression (str): A label, variable or property that is inserted as is, without quotes.

        Returns:
            (DeclarativeBase): A `DeclarativeBase` instance for constructing queries.

        Raises:
            GQLAlchemyOperatorTypeError: When `operator` is not a valid operator.
            GQLAlchemyLiteralAndExpressionMissing: When neither `literal` nor `expression` is given.
            GQLAlchemyExtraKeywordArguments: When both `literal` and `expression` are given.

        Examples:
            Set or update a property:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n.name", operator=Operator.EQUAL, literal="Germany")
                .set_(item="n.population", operator=Operator.ASSIGNMENT, literal=83000001)
                .return_()
                .execute()
            )
            # MATCH (n) WHERE n.name = "Germany" SET n.population = 83000001 RETURN *;
            ```

            Set or update several properties:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n.name", operator=Operator.EQUAL, literal="Germany")
                .set_(item="n.population", operator=Operator.ASSIGNMENT, literal=83000001)
                .set_(item="n.capital", operator=Operator.ASSIGNMENT, literal="Berlin")
                .return_()
                .execute()
            )
            # MATCH (n) WHERE n.name = "Germany" SET n.population = 83000001 SET n.capital = "Berlin" RETURN *;
            ```

            Add a label to a node:

            ```python
            (
                match()
                .node(variable="n")
                .where(item="n.name", operator=Operator.EQUAL, literal="Germany")
                .set_(item="n", operator=Operator.LABEL_FILTER, expression="Land")
                .return_()
                .execute()
            )
            # MATCH (n) WHERE n.name = "Germany" SET n:Land RETURN *;
            ```

            Replace all properties with a map:

            ```python
            (
                match()
                .node(variable="c", labels="Country")
                .where(item="c.name", operator=Operator.EQUAL, literal="Germany")
                .set_(item="c", operator=Operator.ASSIGNMENT, literal={"name": "Germany", "population": "85000000"})
                .return_()
                .execute()
            )
            # MATCH (c:Country) WHERE c.name = "Germany" SET c = {name: "Germany", population: "85000000"} RETURN *;
            ```

            Update properties from a map, keeping the others:

            ```python
            (
                match()
                .node(variable="c", labels="Country")
                .where(item="c.name", operator=Operator.EQUAL, literal="Germany")
                .set_(item="c", operator=Operator.INCREMENT, literal={"name": "Germany", "population": "85000000"})
                .return_()
                .execute()
            )
            # MATCH (c:Country) WHERE c.name = "Germany" SET c += {name: "Germany", population: "85000000"} RETURN *;
            ```
        """
        self._query.append(SetPartialQuery(item=item, operator=operator, **kwargs))

        return self

    def execute(self) -> Iterator[Dict[str, Any]]:
        """Runs the query in the database.

        Returns:
            An iterator of dictionaries, one per result row, if the query has a RETURN clause (added with
            `return_()` or `add_custom_cypher()`). Otherwise the query runs without fetching results and `None` is
            returned.
        """
        query = self._construct_query()
        if self._fetch_results:
            return self._connection.execute_and_fetch(query)
        else:
            return self._connection.execute(query)

    def _construct_query(self) -> str:
        """Constructs the (partial) Cypher query so it can be executed."""
        query = [""]

        # if not self._any_variables_matched():
        #    raise NoVariablesMatchedException()

        for partial_query in self._query:
            query.append(partial_query.construct_query())

        joined_query = "".join(query)
        joined_query = re.sub("\\s\\s+", " ", joined_query)
        return joined_query

    def construct_query(self) -> str:
        """Returns the Cypher query built so far, without running it.

        Returns:
            The Cypher query.

        Example:
            ```python
            match().node(labels="Person", variable="p").return_(results="p").construct_query()
            # MATCH (p:Person) RETURN p;
            ```
        """
        return self._construct_query()

    def _any_variables_matched(self) -> bool:
        """Checks if any variables are present in the result."""
        return any(
            q.type in [DeclarativeBaseTypes.RELATIONSHIP, DeclarativeBaseTypes.NODE] and q.variable not in [None, ""]
            for q in self._query
        )

    def _is_linking_valid_with_query(self, match_type: str):
        """Checks if linking functions match the current query."""
        return len(self._query) == 0 or self._query[-1].type != match_type


class Create(DeclarativeBase):
    """A query builder that starts with a CREATE clause. `gqlalchemy` exports it as `create()`.

    Args:
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import create

        create().node(labels="Person", variable="p", name="Kate").return_(results="p").execute()
        # CREATE (p:Person {name: "Kate"}) RETURN p;
        ```
    """

    def __init__(self, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(CreatePartialQuery())


class Match(DeclarativeBase):
    """A query builder that starts with a MATCH clause. `gqlalchemy` exports it as `match()`.

    Args:
        optional: Whether to start with OPTIONAL MATCH.
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import match

        match().node(labels="Person", variable="p").return_(results="p").execute()
        # MATCH (p:Person) RETURN p;
        ```
    """

    def __init__(self, optional: bool = False, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(MatchPartialQuery(optional))


class Merge(DeclarativeBase):
    """A query builder that starts with a MERGE clause. `gqlalchemy` exports it as `merge()`.

    Args:
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import merge

        merge().node(labels="City", variable="city", name="London").return_(results="city").execute()
        # MERGE (city:City {name: "London"}) RETURN city;
        ```
    """

    def __init__(self, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(MergePartialQuery())


class Call(DeclarativeBase):
    """A query builder that starts with a CALL clause. `gqlalchemy` exports it as `call()`.

    Args:
        procedure: The procedure name in the format `query_module.procedure`.
        arguments: The procedure arguments, either as a Cypher string that is inserted as is or as a tuple of values
            that are converted to Cypher values.
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import call

        call("pagerank.get").yield_().return_().execute()
        # CALL pagerank.get() YIELD * RETURN *;
        ```
    """

    def __init__(self, procedure: str, arguments: Optional[str] = None, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(CallPartialQuery(procedure, arguments))


class Unwind(DeclarativeBase):
    """A query builder that starts with an UNWIND clause. `gqlalchemy` exports it as `unwind()`.

    Args:
        list_expression: A Cypher expression that evaluates to a list.
        variable: The variable that holds each list element.
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import unwind

        unwind(list_expression="[1, 2, 3]", variable="x").return_(results="x").execute()
        # UNWIND [1, 2, 3] AS x RETURN x;
        ```
    """

    def __init__(self, list_expression: str, variable: str, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(UnwindPartialQuery(list_expression, variable))


class With(DeclarativeBase):
    """A query builder that starts with a WITH clause. `gqlalchemy` exports it as `with_()`.

    Args:
        results: A dictionary that maps expressions to aliases. Also accepts the other types that
            [`with_()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.with_] takes.
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import with_

        with_(results={"1": "one"}).return_(results="one").execute()
        # WITH 1 AS one RETURN one;
        ```
    """

    def __init__(self, results: Optional[Dict[str, str]] = {}, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(WithPartialQuery(results))


class Foreach(DeclarativeBase):
    """A query builder that starts with a FOREACH clause. `gqlalchemy` exports it as `foreach()`.

    Args:
        variable: The variable that holds each list element.
        expression: A Cypher expression that evaluates to a list.
        update_clauses: The update clauses (SET, REMOVE, CREATE, MERGE, DELETE or FOREACH) to run for each element,
            as Cypher text.
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import foreach

        foreach("i", "[1, 2]", "CREATE (:N {id: i})").execute()
        # FOREACH ( i IN [1, 2] | CREATE (:N {id: i}) );
        ```
    """

    def __init__(
        self,
        variable: str,
        expression: str,
        update_clauses: Union[str, List[str], Set[str]],
        connection: Optional[DatabaseClient] = None,
    ):
        super().__init__(connection)
        self._query.append(ForeachPartialQuery(variable, expression, update_clauses))


class Return(DeclarativeBase):
    """A query builder that starts with a RETURN clause. `gqlalchemy` exports it as `return_()`.

    Args:
        results: A dictionary that maps expressions to aliases. Also accepts the other types that
            [`return_()`][gqlalchemy.query_builders.declarative_base.DeclarativeBase.return_] takes.
        connection: The database client that runs the query. Defaults to a new
            [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client.

    Example:
        ```python
        from gqlalchemy import return_

        return_(results={"1": "one"}).execute()
        # RETURN 1 AS one;
        ```
    """

    def __init__(self, results: Optional[Dict[str, str]] = {}, connection: Optional[DatabaseClient] = None):
        super().__init__(connection)
        self._query.append(ReturnPartialQuery(results))
        self._fetch_results = True
