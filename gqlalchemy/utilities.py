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

"""Helpers that convert Python values, labels and graph patterns to Cypher."""

from abc import ABC, abstractmethod
from datetime import datetime, date, time, timedelta
from enum import Enum
import inspect
import math
import pytz
import json
from typing import Any, Dict, List, Optional, Tuple, Union

import numpy as np

try:
    import torch
except ModuleNotFoundError:
    torch = None

from gqlalchemy.exceptions import raise_if_not_imported


class DatetimeKeywords(Enum):
    """Names of the Cypher functions used to write temporal values in queries."""

    DURATION = "duration"
    LOCALTIME = "localTime"
    LOCALDATETIME = "localDateTime"
    DATE = "date"


datetimeKwMapping = {
    timedelta: DatetimeKeywords.DURATION.value,
    time: DatetimeKeywords.LOCALTIME.value,
    datetime: DatetimeKeywords.LOCALDATETIME.value,
    date: DatetimeKeywords.DATE.value,
}


class NanValuesHandle(Enum):
    """How [`to_cypher_value`][gqlalchemy.utilities.to_cypher_value] handles NaN float values.

    Attributes:
        THROW_EXCEPTION: Raise a [`NanException`][gqlalchemy.utilities.NanException].
        REMOVE_PROPERTY: Write `null` instead of the value.
    """

    THROW_EXCEPTION = 1
    REMOVE_PROPERTY = 2


class NetworkXCypherConfig:
    """Options for converting values to Cypher, used when importing NetworkX graphs.

    Args:
        create_index: Whether to create indexes when importing a graph.
        nan_handler: How to handle NaN float values.
    """

    def __init__(self, create_index: bool = False, nan_handler: NanValuesHandle = NanValuesHandle.THROW_EXCEPTION):
        self._create_index = create_index
        self._nan_handler = nan_handler

    @property
    def create_index(self) -> bool:
        """Whether to create indexes when importing a graph."""
        return self._create_index

    @property
    def nan_handler(self) -> NanValuesHandle:
        """How to handle NaN float values."""
        return self._nan_handler


def _format_timedelta(duration: timedelta) -> str:
    days = int(duration.total_seconds() // 86400)
    remainder_sec = duration.total_seconds() - days * 86400
    hours = int(remainder_sec // 3600)
    remainder_sec -= hours * 3600
    minutes = int(remainder_sec // 60)
    remainder_sec -= minutes * 60

    return f"P{days}DT{hours}H{minutes}M{remainder_sec}S"


def _is_torch_tensor(value):
    for cls in inspect.getmro(type(value)):
        try:
            if cls.__module__ == "torch" and cls.__name__ == "Tensor":
                return True
        except Exception:
            pass
    return False


def handle_datetime(value, config):
    """Converts a `datetime` to a Cypher temporal value.

    A `datetime` in UTC becomes `datetime('...Z')`, one with another time zone becomes `datetime('...+hh:mm[zone]')`,
    and a naive one becomes `localDateTime('...')`. A time zone other than UTC must have a `zone` attribute, as
    `pytz` time zones do.

    Args:
        value (datetime): The value to convert.
        config (NetworkXCypherConfig): Unused.

    Returns:
        (str): The Cypher temporal value.
    """
    if value.tzinfo == pytz.UTC:
        formatted_date = value.strftime("%Y-%m-%dT%H:%M:%SZ")
        return f"datetime('{formatted_date}')"
    elif value.tzinfo is not None:
        tz = value.strftime("%z")
        tz = f"{tz[:3]}:{tz[3:]}"
        tz_name = value.tzinfo.zone
        formatted_date = value.strftime(f"%Y-%m-%dT%H:%M:%S{tz}")
        return f"datetime('{formatted_date}[{tz_name}]')"
    else:
        return f"{DatetimeKeywords.LOCALDATETIME.value}('{value.isoformat()}')"


def to_cypher_value(value: Any, config: NetworkXCypherConfig = None) -> str:
    """Converts a Python value to a Cypher literal.

    Handles `None`, numbers, booleans, strings, lists, sets, tuples, dictionaries, temporal values, NumPy values,
    [`CypherVariable`][gqlalchemy.utilities.CypherVariable] objects and PyTorch tensors. The strings `"true"`, `"false"`
    and `"null"` (in any case) are written as Cypher literals without quotes. Other strings and unknown types are
    JSON-encoded.

    Args:
        value: The value to convert.
        config: Conversion options. Defaults to `NetworkXCypherConfig()`.

    Returns:
        The Cypher literal. For a PyTorch tensor, the tensor's value as a Python list or number.

    Raises:
        NanException: If `value` is NaN and `config.nan_handler` is `NanValuesHandle.THROW_EXCEPTION`.
        ModuleNotFoundError: If `value` is a PyTorch tensor and PyTorch can't be imported.

    Examples:
        ```python
        to_cypher_value("Alice")  # '"Alice"'
        to_cypher_value([1, 2.5, None])  # '[1, 2.5, null]'
        to_cypher_value({"name": "Alice"})  # '{name: "Alice"}'
        ```
    """
    if config is None:
        config = NetworkXCypherConfig()

    value_type = type(value)

    if _is_torch_tensor(value):
        raise_if_not_imported(dependency=torch, dependency_name="torch")

        if value.squeeze().size() == 1:
            return value.squeeze().item()
        else:
            return value.tolist()

    if isinstance(value_type, str) and is_numeric(value):
        return float(value)

    if value_type == CypherVariable:
        return str(value)

    if isinstance(value, datetime):
        return handle_datetime(value, config)

    if isinstance(value, timedelta):
        return f"{datetimeKwMapping[value_type]}('{_format_timedelta(value)}')"

    if isinstance(value, date):
        return f"{datetimeKwMapping[value_type]}('{value.isoformat()}')"

    if isinstance(value, time):
        return f"{datetimeKwMapping[value_type]}('{value.isoformat()}')"

    if value_type is str and value.lower() in ["true", "false", "null"]:
        return value

    if value_type is float and math.isnan(value):
        if config.nan_handler == NanValuesHandle.THROW_EXCEPTION:
            raise NanException("Nan values are not allowed!")

        return "null"

    if value_type in [int, float, bool]:
        return str(value)

    if value_type in [list, set, tuple, np.ndarray]:
        return f"[{', '.join(map(to_cypher_value, value))}]"

    if value_type is dict:
        lines = ", ".join(f"{k}: {to_cypher_value(v)}" for k, v in value.items())
        return f"{{{lines}}}"

    if isinstance(value, np.generic):
        return to_cypher_value(value.item())

    if value is None:
        return "null"

    return json.dumps(value)


def is_numeric(value):
    """Returns `True` if `float(value)` succeeds.

    Args:
        value (Any): The value to check.

    Returns:
        (bool): Whether the value can be converted to a float.
    """
    try:
        float(value)
        return True
    except ValueError:
        return False


def to_cypher_properties(properties: Optional[Dict[str, Any]] = None, config=None) -> str:
    """Converts a dictionary of properties to a Cypher property map.

    Args:
        properties: The properties to convert.
        config (NetworkXCypherConfig): Conversion options. Defaults to `NetworkXCypherConfig()`.

    Returns:
        The property map, for example `{name: "Alice", age: 30}`, or an empty string if there are no properties.

    Raises:
        NanException: If a value is NaN and `config.nan_handler` is `NanValuesHandle.THROW_EXCEPTION`.
    """
    if config is None:
        config = NetworkXCypherConfig()

    if not properties:
        return ""

    properties_str = []
    for key, value in properties.items():
        value_str = to_cypher_value(value, config)
        properties_str.append(f"{key}: {value_str}")

    return "{{{}}}".format(", ".join(properties_str))


def to_cypher_labels(labels: Union[str, List[str], None]) -> str:
    """Converts one or more labels to a Cypher label expression.

    Args:
        labels: A label or a list of labels.

    Returns:
        The label expression, for example `:Person:User`, or an empty string if there are no labels.
    """
    if labels:
        if isinstance(labels, str):
            return f":{labels}"
        return f":{':'.join(labels)}"
    return ""


def to_cypher_qm_arguments(arguments: Optional[Union[str, Tuple[Union[str, int, float]]]]) -> str:
    """Converts query module arguments to a comma-separated Cypher argument list.

    Args:
        arguments: A tuple of arguments, each converted with
            [`to_cypher_value`][gqlalchemy.utilities.to_cypher_value], or a string that is returned unchanged.

    Returns:
        The argument list, for example `"Alice", 30`.
    """
    if isinstance(arguments, tuple):
        return ", ".join([to_cypher_value(arg) for arg in arguments])

    return arguments


class CypherObject(ABC):
    """Base class for objects written in Cypher pattern syntax, such as nodes and relationships."""

    @abstractmethod
    def __str__(self) -> str:
        pass


class CypherNode(CypherObject):
    """A node in Cypher pattern syntax, for example `(n:Person)`.

    Args:
        variable: The variable of the node.
        labels: A label or a list of labels.
    """

    def __init__(self, variable: str = None, labels: Optional[Union[str, list]] = None) -> None:
        super().__init__()
        if isinstance(labels, str) and labels:
            self._labels = [labels]
        else:
            self._labels = labels
        self._variable = variable

    def __str__(self) -> str:
        s = "("

        if self._variable:
            s += self._variable

        if not self._labels:
            return s + ")"

        s += ":" + ":".join(self._labels) + ")"
        return s


class RelationshipDirection(Enum):
    """Directions of a [`CypherRelationship`][gqlalchemy.utilities.CypherRelationship].

    Attributes:
        UNDIRECTED: No direction, `--`.
        LEFT: From right to left, `<--`.
        RIGHT: From left to right, `-->`.
    """

    UNDIRECTED = 1
    LEFT = 2
    RIGHT = 3


class CypherRelationship(CypherObject):
    """A relationship in Cypher pattern syntax, for example `-[:KNOWS]->`.

    A relationship can have only one type, so more than one type is valid only in a pattern you match on.

    Args:
        types: A relationship type or a list of types.
        direction: The direction of the relationship.
    """

    def __init__(
        self,
        types: Optional[Union[str, list]] = None,
        direction: Optional[RelationshipDirection] = RelationshipDirection.UNDIRECTED,
    ) -> None:
        super().__init__()
        if isinstance(types, str):
            self.types = [types]
        else:
            self.types = types
        self.direction = direction

    def __str__(self) -> str:
        if self.types:
            cypher_relationship = "-[:" + " | :".join(self.types) + "]-"
        else:
            cypher_relationship = "--"

        if self.direction == RelationshipDirection.LEFT:
            return "<" + cypher_relationship
        elif self.direction == RelationshipDirection.RIGHT:
            return cypher_relationship + ">"
        else:
            return cypher_relationship


class CypherVariable:
    """A Cypher variable used as a value.

    [`to_cypher_value`][gqlalchemy.utilities.to_cypher_value] writes it as is, without the quotes it adds to strings.

    Args:
        name: The name of the variable.
    """

    def __init__(self, name: str) -> None:
        self._name = name

    def __str__(self) -> str:
        return self._name


class NanException(Exception):
    """Raised by [`to_cypher_value`][gqlalchemy.utilities.to_cypher_value] for a NaN value when NaN isn't allowed."""

    pass
