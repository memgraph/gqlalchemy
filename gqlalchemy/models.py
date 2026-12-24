# Copyright (c) 2016-2022 Memgraph Ltd. [https://memgraph.com]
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

"""Object-graph mapping (OGM) models.

Defines the base classes for nodes, relationships and paths, the `Field` function for their properties, and the
definitions of indexes, constraints, streams and triggers.
"""

import warnings
from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, date, time, timedelta
from enum import Enum
import json
import types
from typing import Annotated, Any, ClassVar, Dict, Iterable, List, Optional, Set, Tuple, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field as PydanticField, PrivateAttr  # noqa F401
from pydantic_core import PydanticUndefined

from gqlalchemy.exceptions import (
    GQLAlchemyError,
    GQLAlchemySubclassNotFoundWarning,
    GQLAlchemyDatabaseMissingInFieldError,
    GQLAlchemyDatabaseMissingInNodeClassError,
)

# Suppress the warning GQLAlchemySubclassNotFoundWarning
IGNORE_SUBCLASSNOTFOUNDWARNING = False
UNION_ORIGINS = (Union, types.UnionType) if hasattr(types, "UnionType") else (Union,)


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


def _get_model_fields(model: Any) -> Dict[str, Any]:
    model_fields = getattr(model, "model_fields", None)
    if model_fields is not None:
        return model_fields
    return getattr(model, "__fields__", {})


def _get_field_attrs(field: Any) -> Dict[str, Any]:
    attrs = getattr(field, "json_schema_extra", None)
    if isinstance(attrs, dict):
        return attrs

    field_info = getattr(field, "field_info", None)
    if field_info is not None:
        extra = getattr(field_info, "extra", None)
        if isinstance(extra, dict):
            return extra
        json_schema_extra = getattr(field_info, "json_schema_extra", None)
        if isinstance(json_schema_extra, dict):
            return json_schema_extra

    return {}


def _set_field_attrs(field: Any, attrs: Dict[str, Any]) -> None:
    copied_attrs = dict(attrs)
    if hasattr(field, "json_schema_extra"):
        field.json_schema_extra = copied_attrs
        return

    field_info = getattr(field, "field_info", None)
    if field_info is not None and hasattr(field_info, "extra"):
        field_info.extra = copied_attrs


def _get_field_type_name(field: Any) -> str:
    if hasattr(field, "type_"):
        return field.type_.__name__

    annotation = getattr(field, "annotation", None)
    return getattr(annotation, "__name__", str(annotation))


def _allows_none(annotation: Any) -> bool:
    while get_origin(annotation) is Annotated:
        annotation = get_args(annotation)[0]

    if annotation is None or annotation is Any or annotation is type(None):
        return True

    origin = get_origin(annotation)
    if origin in UNION_ORIGINS:
        return type(None) in get_args(annotation)

    return False


def Field(default=..., **kwargs):  # noqa N802
    """Defines a property of a `Node` or `Relationship` model.

    Wraps pydantic's `Field`. The GQLAlchemy-specific keyword arguments below are stored in the field's
    `json_schema_extra`; all other arguments are passed to pydantic's `Field` unchanged. Indexes and constraints are
    created in the database when the class that has the field is defined.

    Args:
        default (Any): The default value of the property. Leave it out to make the property required.

    Keyword Args:
        index (bool): If `True`, creates a label-property index on the property.
        unique (bool): If `True`, creates a uniqueness constraint on the property. `Node.save` and `Node.load`
            also use unique properties to find the node in the database.
        exists (bool): If `True`, creates an existence constraint on the property. `exist` is accepted as an alias.
        db (Memgraph): The database to create the index and constraints in. Needed for `index`, `unique` and
            `exists` unless the class is defined with `db`.
        on_disk (bool): If `True`, the property is stored as text in the on-disk property database (see
            [`SQLitePropertyDatabase`][gqlalchemy.disk_storage.SQLitePropertyDatabase]) instead of in the graph
            database.
        label (str): The label to create the index and constraints on. Defaults to the label of the class.
        **kwargs (Any): Any other argument of pydantic's `Field`.

    Returns:
        (FieldInfo): The pydantic field definition.

    Example:
        ```python
        from typing import Optional

        from gqlalchemy import Field, Memgraph, Node

        db = Memgraph()

        class User(Node):
            id: str = Field(index=True, unique=True, db=db)
            username: str = Field(exists=True, db=db)
            bio: Optional[str] = Field(default=None, on_disk=True)
        ```
    """
    json_schema_extra = kwargs.pop("json_schema_extra", None)
    extras = dict(json_schema_extra or {})

    if "exist" in kwargs and "exists" not in kwargs:
        kwargs["exists"] = kwargs.pop("exist")

    for attr in ("index", "exists", "unique", "db", "on_disk", "label"):
        if attr in kwargs:
            extras[attr] = kwargs.pop(attr)

    if extras:
        kwargs["json_schema_extra"] = extras

    return PydanticField(default, **kwargs)


def _format_timedelta(duration: timedelta) -> str:
    days = int(duration.total_seconds() // 86400)
    remainder_sec = duration.total_seconds() - days * 86400
    hours = int(remainder_sec // 3600)
    remainder_sec -= hours * 3600
    minutes = int(remainder_sec // 60)
    remainder_sec -= minutes * 60

    return f"P{days}DT{hours}H{minutes}M{remainder_sec}S"


class TriggerEventType:
    """Events that can fire a trigger.

    Attributes:
        CREATE: Fires when objects are created.
        UPDATE: Fires when objects are updated.
        DELETE: Fires when objects are deleted.
    """

    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"

    @classmethod
    def list(cls):
        """Returns all trigger event types."""
        return [cls.CREATE, cls.UPDATE, cls.DELETE]


class TriggerEventObject:
    """Objects whose events can fire a trigger.

    Attributes:
        NODE: Nodes, written `()` in the trigger query.
        RELATIONSHIP: Relationships, written `-->` in the trigger query.
    """

    NODE = "()"
    RELATIONSHIP = "-->"

    @classmethod
    def list(cls):
        """Returns all trigger event objects."""
        return [cls.NODE, cls.RELATIONSHIP]


class TriggerExecutionPhase:
    """Phases in which a trigger runs, relative to the commit of the transaction that fired it.

    Attributes:
        BEFORE: Runs before the transaction is committed.
        AFTER: Runs after the transaction is committed.
    """

    BEFORE = "BEFORE"
    AFTER = "AFTER"


class FieldAttrsConstants:
    """Names of the `Field` arguments that create an index or a constraint."""

    INDEX = "index"
    EXISTS = "exists"
    UNIQUE = "unique"

    @classmethod
    def list(cls):
        """Returns the names of all `Field` arguments that create an index or a constraint."""
        return [cls.INDEX, cls.EXISTS, cls.UNIQUE]


class IndexType:
    """Types of Memgraph indexes.

    Attributes:
        LABEL_INDEX_TYPE: A label or label-property index, created with `CREATE INDEX ON`.
        EDGE_INDEX_TYPE: An edge-type or edge-type-property index, created with `CREATE EDGE INDEX ON`.
        EDGE_GLOBAL_INDEX_TYPE: A global edge-property index, created with `CREATE GLOBAL EDGE INDEX ON`.
        POINT_INDEX_TYPE: A point index, created with `CREATE POINT INDEX ON`.
    """

    LABEL_INDEX_TYPE = "LABEL_INDEX_TYPE"
    EDGE_INDEX_TYPE = "EDGE_INDEX_TYPE"
    EDGE_GLOBAL_INDEX_TYPE = "EDGE_GLOBAL_INDEX_TYPE"
    POINT_INDEX_TYPE = "POINT_INDEX_TYPE"


@dataclass(frozen=True, eq=True)
class Index(ABC):
    """Base class for index definitions.

    Attributes:
        label: The label (or edge type) the index is on.
        property: The property, or a tuple of properties for a composite index. `None` for a label index.
    """

    label: Optional[str] = None
    property: Optional[Union[str, Tuple[str, ...]]] = None

    @abstractmethod
    def to_cypher(self) -> str:
        """Returns the part of the index query that follows `ON`."""
        pass


@dataclass(frozen=True, eq=True)
class MemgraphIndex(Index):
    """An index in Memgraph.

    For a label index, a `property` given as a list is converted to a string (one property) or a tuple.

    Attributes:
        index_type: The type of the index, one of the [`IndexType`][gqlalchemy.models.IndexType] values.

    Example:
        ```python
        from gqlalchemy import Memgraph
        from gqlalchemy.models import MemgraphIndex

        db = Memgraph()
        db.create_index(MemgraphIndex("Person", "name"))
        # CREATE INDEX ON :Person(name);
        ```
    """

    index_type: Optional[IndexType] = IndexType.LABEL_INDEX_TYPE

    def __post_init__(self):
        if self.index_type == IndexType.LABEL_INDEX_TYPE:
            normalized_property = self._normalize_property(self.property)
            object.__setattr__(self, "property", normalized_property)

    def to_cypher(self) -> str:
        """Returns the part of the index query that follows `ON`, for example `:Person(name)` or `:Person`."""
        # Memgraph will throw Cypher syntaxt error if self.property and self.label are both None
        # Memgraph will throw Cypher syntaxt error if self.property is None and self.index_type is POINT
        # Memgraph will throw Cypher syntaxt error if label is None and self.index_type is not EDGE_GLOBAL
        if self.property is None:
            return f":{self.label}"

        if self.label is None and self.index_type == IndexType.EDGE_GLOBAL_INDEX_TYPE:
            return f":({self.property})"

        if isinstance(self.property, (list, tuple)):
            properties_str = ", ".join(self.property)
        else:
            properties_str = self.property
        return f":{self.label}({properties_str})"

    @staticmethod
    def _normalize_property(value: Optional[Union[str, list]]) -> Optional[Union[str, Tuple[str, ...]]]:
        if value is None:
            return None
        if isinstance(value, list):
            return value[0] if len(value) == 1 else tuple(value)
        return value


@dataclass(frozen=True, eq=True)
class Neo4jIndex(Index):
    """An index in Neo4j.

    Attributes:
        type: The index type, as reported by Neo4j.
        uniqueness: The uniqueness of the index, as reported by Neo4j.
    """

    type: Optional[str] = None
    uniqueness: Optional[str] = None

    def to_cypher(self) -> str:
        """Returns the part of the index query that follows `ON`, for example `:Person(name)` or `:Person`."""
        return f":{self.label}{f'({self.property})' if self.property else ''}"


@dataclass(frozen=True, eq=True)
class Constraint(ABC):
    """Base class for constraint definitions.

    Attributes:
        label: The label the constraint is on.
    """

    label: str

    @abstractmethod
    def to_cypher(self) -> str:
        """Returns the part of the constraint query that follows `ON`."""
        pass


@dataclass(frozen=True, eq=True)
class MemgraphConstraintUnique(Constraint):
    """A uniqueness constraint in Memgraph.

    Attributes:
        property: The property, or a tuple of properties for a composite constraint.
    """

    property: Union[str, Tuple]

    def to_cypher(self) -> str:
        """Returns the constraint query part after `ON`, for example `(n:Person) ASSERT n.id IS UNIQUE`."""
        properties_str = ""
        if isinstance(self.property, (tuple, set, list)):
            properties_str = ", ".join([f"n.{prop}" for prop in self.property])
        else:
            properties_str = f"n.{self.property}"
        return f"(n:{self.label}) ASSERT {properties_str} IS UNIQUE"


@dataclass(frozen=True, eq=True)
class MemgraphConstraintExists(Constraint):
    """An existence constraint in Memgraph.

    Attributes:
        property: The property that must exist.
    """

    property: str

    def to_cypher(self) -> str:
        """Returns the constraint query part after `ON`, for example `(n:Person) ASSERT EXISTS (n.id)`."""
        return f"(n:{self.label}) ASSERT EXISTS (n.{self.property})"


@dataclass(frozen=True, eq=True)
class Neo4jConstraintUnique(Constraint):
    """A uniqueness constraint in Neo4j.

    Attributes:
        property: The property, or a tuple of properties for a composite constraint.
    """

    property: Union[str, Tuple]

    def to_cypher(self) -> str:
        """Returns the constraint query part after `ON`, for example `(n:Person) ASSERT n.id IS UNIQUE`."""
        properties_str = ""
        if isinstance(self.property, (tuple, set, list)):
            properties_str = ", ".join([f"n.{prop}" for prop in self.property])
        else:
            properties_str = f"n.{self.property}"
        return f"(n:{self.label}) ASSERT {properties_str} IS UNIQUE"


@dataclass(frozen=True, eq=True)
class Neo4jConstraintExists(Constraint):
    """An existence constraint in Neo4j.

    Attributes:
        property: The property that must exist.
    """

    property: str

    def to_cypher(self) -> str:
        """Returns the constraint query part after `ON`, for example `(n:Person) ASSERT EXISTS (n.id)`."""
        return f"(n:{self.label}) ASSERT EXISTS (n.{self.property})"


@dataclass(frozen=True, eq=True)
class MemgraphStream(ABC):
    """Base class for stream definitions in Memgraph.

    Attributes:
        name: The name of the stream.
        topics: The topics to consume from.
        transform: The transformation procedure, as `module.procedure`.
    """

    name: str
    topics: List[str]
    transform: str

    @abstractmethod
    def to_cypher(self) -> str:
        """Returns the Cypher query that creates the stream."""
        pass


class MemgraphKafkaStream(MemgraphStream):
    """A Kafka stream in Memgraph.

    Args:
        name: The name of the stream.
        topics: The Kafka topics to consume from.
        transform: The transformation procedure, as `module.procedure`.
        consumer_group: The Kafka consumer group. If `None`, Memgraph's default is used.
        batch_interval: The maximum time in milliseconds to wait for a batch. If `None`, Memgraph's default is used.
        batch_size: The maximum number of messages in a batch. If `None`, Memgraph's default is used.
        bootstrap_servers: The address of a Kafka bootstrap server, or a list of addresses. If `None`, Memgraph's
            default is used.

    Example:
        ```python
        from gqlalchemy import Memgraph, MemgraphKafkaStream

        db = Memgraph()
        stream = MemgraphKafkaStream(name="ratings", topics=["ratings"], transform="movielens.rating")
        db.create_stream(stream)
        # CREATE KAFKA STREAM ratings TOPICS ratings TRANSFORM movielens.rating;
        ```
    """

    def __init__(
        self,
        name: str,
        topics: List[str],
        transform: str,
        consumer_group: str = None,
        batch_interval: str = None,
        batch_size: str = None,
        bootstrap_servers: Union[str, List[str]] = None,
    ):
        super().__init__(name, topics, transform)
        self.consumer_group = consumer_group
        self.batch_interval = batch_interval
        self.batch_size = batch_size
        self.bootstrap_servers = bootstrap_servers

    def to_cypher(self) -> str:
        """Returns the `CREATE KAFKA STREAM` query that creates the stream."""
        topics = ",".join(self.topics)
        query = f"CREATE KAFKA STREAM {self.name} TOPICS {topics} TRANSFORM {self.transform}"
        if self.consumer_group is not None:
            query += f" CONSUMER_GROUP {self.consumer_group}"
        if self.batch_interval is not None:
            query += f" BATCH_INTERVAL {self.batch_interval}"
        if self.batch_size is not None:
            query += f" BATCH_SIZE {self.batch_size}"
        if self.bootstrap_servers is not None:
            if isinstance(self.bootstrap_servers, str):
                servers_field = f"'{self.bootstrap_servers}'"
            else:
                servers_field = str(self.bootstrap_servers)[1:-1]
            query += f" BOOTSTRAP_SERVERS {servers_field}"
        query += ";"
        return query


class MemgraphPulsarStream(MemgraphStream):
    """A Pulsar stream in Memgraph.

    Args:
        name: The name of the stream.
        topics: The Pulsar topics to consume from.
        transform: The transformation procedure, as `module.procedure`.
        batch_interval: The maximum time in milliseconds to wait for a batch. If `None`, Memgraph's default is used.
        batch_size: The maximum number of messages in a batch. If `None`, Memgraph's default is used.
        service_url: The URL of the Pulsar service. If `None`, Memgraph's default is used.
    """

    def __init__(
        self,
        name: str,
        topics: List[str],
        transform: str,
        batch_interval: str = None,
        batch_size: str = None,
        service_url: str = None,
    ):
        super().__init__(name, topics, transform)
        self.batch_interval = batch_interval
        self.batch_size = batch_size
        self.service_url = service_url

    def to_cypher(self) -> str:
        """Returns the `CREATE PULSAR STREAM` query that creates the stream."""
        topics = ",".join(self.topics)
        query = f"CREATE PULSAR STREAM {self.name} TOPICS {topics} TRANSFORM {self.transform}"
        if self.batch_interval is not None:
            query += f" BATCH_INTERVAL {self.batch_interval}"
        if self.batch_size is not None:
            query += f" BATCH_SIZE {self.batch_size}"
        if self.service_url is not None:
            query += f" SERVICE_URL {self.service_url}"
        query += ";"
        return query


@dataclass(frozen=True, eq=True)
class MemgraphTrigger:
    """A trigger in Memgraph.

    Attributes:
        name: The name of the trigger.
        execution_phase: When the trigger runs, a [`TriggerExecutionPhase`][gqlalchemy.models.TriggerExecutionPhase]
            value.
        statement: The Cypher statement the trigger executes.
        event_type: The event that fires the trigger, a [`TriggerEventType`][gqlalchemy.models.TriggerEventType] value.
            If `None`, any event fires the trigger.
        event_object: The objects whose events fire the trigger, a
            [`TriggerEventObject`][gqlalchemy.models.TriggerEventObject] value. Used only together with `event_type`.
            If `None`, events on both nodes and relationships fire the trigger.

    Example:
        ```python
        from gqlalchemy import Memgraph, MemgraphTrigger
        from gqlalchemy.models import TriggerEventObject, TriggerEventType, TriggerExecutionPhase

        db = Memgraph()
        trigger = MemgraphTrigger(
            name="log_new_nodes",
            event_type=TriggerEventType.CREATE,
            event_object=TriggerEventObject.NODE,
            execution_phase=TriggerExecutionPhase.AFTER,
            statement="UNWIND createdVertices AS node SET node.created_at = timestamp()",
        )
        db.create_trigger(trigger)
        # CREATE TRIGGER log_new_nodes ON () CREATE AFTER COMMIT EXECUTE
        #     UNWIND createdVertices AS node SET node.created_at = timestamp();
        ```
    """

    name: str
    execution_phase: TriggerExecutionPhase
    statement: str
    event_type: Optional[TriggerEventType] = None
    event_object: Optional[TriggerEventObject] = None

    def to_cypher(self) -> str:
        """Returns the `CREATE TRIGGER` query that creates the trigger."""
        query = f"CREATE TRIGGER {self.name} "
        if self.event_type in TriggerEventType.list():
            query += f"ON " + (
                f"{self.event_object} {self.event_type} "
                if self.event_object in TriggerEventObject.list()
                else f"{self.event_type} "
            )
        query += f"{self.execution_phase} COMMIT EXECUTE "
        query += f"{self.statement};"
        return query


class GraphObject(BaseModel):
    """Base class for the objects in a graph: nodes, relationships and paths.

    A pydantic model that accepts extra fields. Each subclass is registered by its relationship type, its node label or
    its class name, so that query results are loaded as instances of the matching subclass.
    """

    _subtypes_: ClassVar[Dict[str, Any]] = {}
    model_config = ConfigDict(extra="allow", coerce_numbers_to_str=True)

    def __init__(self, **data):
        model_fields = _get_model_fields(type(self))
        for field_name, field_definition in model_fields.items():
            if field_name in data:
                continue
            if not _allows_none(getattr(field_definition, "annotation", None)):
                continue
            if not getattr(field_definition, "is_required", lambda: False)():
                continue
            if getattr(field_definition, "default", PydanticUndefined) is not PydanticUndefined:
                continue
            if getattr(field_definition, "default_factory", None) is not None:
                continue
            data[field_name] = None

        # Preserve explicitly provided underscore-prefixed attributes.
        private_data = {key: value for key, value in data.items() if key.startswith("_")}
        super().__init__(**data)
        for key, value in private_data.items():
            if key in self.__private_attributes__:
                setattr(self, key, value)

    def __init_subclass__(cls, type=None, label=None, labels=None, index=None, db=None):
        """Registers the subclass by its relationship type, its node label or its class name."""
        if type is not None:  # Relationship
            cls._subtypes_[type] = cls
        elif label is not None:  # Node
            cls._subtypes_[label] = cls
        else:
            cls._subtypes_[cls.__name__] = cls

    @classmethod
    def __get_validators__(cls):
        yield cls._convert_to_real_type_

    @classmethod
    def _convert_to_real_type_(cls, data):
        """Creates an instance of the subclass that matches the type or labels in `data`.

        Used when loading an object from a JSON representation or from a database result.
        """
        sub = None
        if "_type" in data:  # Relationship
            sub = cls._subtypes_.get(data.get("_type"))

        if "_labels" in data:  # Node
            # Find class that has the most super classes
            labels = data["_labels"]
            classes = [cls._subtypes_[label] for label in labels if label in cls._subtypes_]
            counter = defaultdict(int)
            for class1 in classes:
                counter[class1] += sum(issubclass(class1, class2) for class2 in classes)
            if counter:
                sub = max(counter, key=counter.get)

        if sub is None:
            types = data.get("_type", data.get("_labels"))
            if not IGNORE_SUBCLASSNOTFOUNDWARNING:
                warnings.warn(GQLAlchemySubclassNotFoundWarning(types, cls))

            sub = cls

        return sub(**data)

    @classmethod
    def model_validate(cls, obj, *args, **kwargs):
        """Validates `obj` and returns it as an instance of the matching subclass.

        A dictionary is loaded as the subclass that matches its `_type` or `_labels` key. If no subclass matches, a
        [`GQLAlchemySubclassNotFoundWarning`][gqlalchemy.exceptions.GQLAlchemySubclassNotFoundWarning] is issued
        and `cls` is used.

        Args:
            obj (Any): The object to validate, usually a dictionary.
            *args (Any): Passed to pydantic's `model_validate`.
            **kwargs (Any): Passed to pydantic's `model_validate`.

        Returns:
            (GraphObject): The validated object.
        """
        if isinstance(obj, cls):
            return obj
        if isinstance(obj, dict):
            return cls._convert_to_real_type_(obj)
        return super().model_validate(obj, *args, **kwargs)

    @classmethod
    def parse_obj(cls, obj):
        """Validates `obj` and returns it as an instance of the matching subclass.

        Kept for backward compatibility; use `model_validate` instead.

        Args:
            obj (Any): The object to validate, usually a dictionary.

        Returns:
            (GraphObject): The validated object.
        """
        return cls.model_validate(obj)

    def escape_value(
        self, value: Union[None, bool, int, float, str, list, dict, datetime, timedelta, date, time]
    ) -> str:
        """Converts a Python value to a Cypher literal.

        Strings are JSON-escaped, `None` becomes `Null`, and temporal values become calls of `localDateTime`,
        `datetime`, `date`, `localTime` or `duration`.

        Args:
            value: The value to convert.

        Returns:
            The Cypher literal, for example `"Alice"`, `[1, 2]` or `{name: "Alice"}`.

        Raises:
            GQLAlchemyError: If the type of `value` isn't supported.
        """
        value_type = type(value)

        if value is None:
            return "Null"
        elif value_type is bool:
            return repr(value)
        elif value_type is int:
            return repr(value)
        elif value_type is float:
            return repr(value)
        elif isinstance(value, str):
            return json.dumps(value)
        elif isinstance(value, list):
            return "[" + ", ".join(self.escape_value(val) for val in value) + "]"
        elif value_type is dict:
            return "{" + ", ".join(f"{key}: {self.escape_value(val)}" for key, val in value.items()) + "}"

        if isinstance(value, datetime):
            if value.tzinfo is not None:
                tz_offset = value.strftime("%z")
                tz_name = value.tzinfo.zone
                return f"datetime('{value.strftime('%Y-%m-%dT%H:%M:%S')}{tz_offset}[{tz_name}]')"
            keyword = datetimeKwMapping[datetime]
            formatted_value = value.isoformat()
            return f"{keyword}('{formatted_value}')"
        elif isinstance(value, timedelta):
            formatted_value = _format_timedelta(value)
            keyword = datetimeKwMapping[timedelta]
            return f"{keyword}('{formatted_value}')"
        elif isinstance(value, (time, date)):
            formatted_value = value.isoformat()
            keyword = datetimeKwMapping[type(value)]
            return f"{keyword}('{formatted_value}')"
        else:
            raise GQLAlchemyError(
                f"Unsupported value data type: {type(value)}."
                + " Memgraph supports the following data types:"
                + " None, bool, int, float, str, list, dict, datetime."
            )

    def _get_cypher_field_assignment_block(self, variable_name: str, operator: str) -> str:
        """Creates a cypher field assignment block joined using the `operator`
        argument.
        Example:
            self = {"name": "John", "age": 34}
            variable_name = "user"
            operator = " AND "

            returns:
                "user.name = 'John' AND user.age = 34"
        """
        cypher_fields = []
        for field, field_definition in _get_model_fields(type(self)).items():
            value = getattr(self, field)
            attributes = _get_field_attrs(field_definition)
            if value is not None and not attributes.get("on_disk", False):
                cypher_fields.append(f"{variable_name}.{field} = {self.escape_value(value)}")

        return " " + operator.join(cypher_fields) + " "

    def _get_cypher_fields_or_block(self, variable_name: str) -> str:
        """Returns a cypher field assignment block separated by an OR
        statement.
        """
        return self._get_cypher_field_assignment_block(variable_name, " OR ")

    def _get_cypher_fields_and_block(self, variable_name: str) -> str:
        """Returns a cypher field assignment block separated by an AND
        statement.
        """
        return self._get_cypher_field_assignment_block(variable_name, " AND ")

    def _get_cypher_fields_xor_block(self, variable_name: str) -> str:
        """Returns a cypher field assignment block separated by an XOR
        statement.
        """
        return self._get_cypher_field_assignment_block(variable_name, " XOR ")

    # TODO: add NOT

    def _get_cypher_set_properties(self, variable_name: str) -> str:
        """Returns a cypher set properties block."""
        cypher_set_properties = []
        for field, field_definition in _get_model_fields(type(self)).items():
            attributes = _get_field_attrs(field_definition)
            value = getattr(self, field)
            if value is not None and not attributes.get("on_disk", False):
                cypher_set_properties.append(f" SET {variable_name}.{field} = {self.escape_value(value)}")

        return " " + " ".join(cypher_set_properties) + " "

    def __str__(self) -> str:
        return "<GraphObject>"

    def __repr__(self) -> str:
        return str(self)


class UniqueGraphObject(GraphObject):
    """Base class for graph objects that have a database ID: nodes and relationships."""

    _id: Optional[Any] = PrivateAttr()
    _properties: Optional[Dict[str, Any]] = PrivateAttr()  # noqa: F811
    # TODO: Fix this name collision

    def __init__(self, **data):
        super().__init__(**data)
        self._id = data.get("_id")
        self._type = data.get("_type")

    @property
    def _properties(self) -> Dict[str, Any]:  # noqa: F811
        return {k: v for k, v in self.model_dump().items() if not k.startswith("_") and k != "labels"}

    def __str__(self) -> str:
        return f"<GraphObject id={self._id} properties={self._properties}>"

    def __repr__(self) -> str:
        return str(self)


class NodeMetaclass(BaseModel.__class__):
    """Metaclass of [`Node`][gqlalchemy.models.Node].

    When a `Node` subclass is defined, it sets the class attributes `label` and `labels`, and creates the label index
    and the indexes and constraints requested with `Field`.
    """

    def __new__(mcs, name, bases, namespace, **kwargs):  # noqa C901
        """Creates `Node` or a subclass of it, with its indexes and constraints.

        Raises:
            GQLAlchemyDatabaseMissingInNodeClassError: If the class is defined with `index=True` but without `db`.
            GQLAlchemyDatabaseMissingInFieldError: If a field asks for an index or constraint and neither the class
                nor the field has `db`.
        """

        def field_in_superclass(field, constraint):
            nonlocal bases
            for base in bases:
                base_fields = _get_model_fields(base)
                if field in base_fields:
                    attrs = _get_field_attrs(base_fields[field])
                    if constraint in attrs:
                        return base

            return None

        def get_base_labels() -> Set[str]:
            base_labels = set()
            nonlocal bases
            for base in bases:
                if hasattr(base, "labels"):
                    base_labels = base_labels.union(base.labels)

            return base_labels

        cls = super().__new__(mcs, name, bases, namespace, **kwargs)
        cls.index = kwargs.get("index")
        cls.label = kwargs.get("label", name)
        if name != "Node":
            cls.labels = get_base_labels().union({cls.label}, kwargs.get("labels", set()))

        db = kwargs.get("db")
        if cls.index is True:
            if db is None:
                raise GQLAlchemyDatabaseMissingInNodeClassError(cls=cls)

            index = MemgraphIndex(cls.label)
            db.create_index(index)

        cls_fields = _get_model_fields(cls)
        for field, field_definition in cls_fields.items():
            attrs = _get_field_attrs(field_definition)
            field_type = _get_field_type_name(field_definition)
            label = attrs.get("label", cls.label)
            skip_constraints = False

            if db is None:
                db = attrs.get("db")

            for constraint in FieldAttrsConstants.list():
                if constraint in attrs and db is None:
                    base = field_in_superclass(field, constraint)
                    if base is not None:
                        base_fields = _get_model_fields(base)
                        _set_field_attrs(field_definition, _get_field_attrs(base_fields[field]))
                        skip_constraints = True
                        break

                    raise GQLAlchemyDatabaseMissingInFieldError(
                        constraint=constraint,
                        field=field,
                        field_type=field_type,
                    )

            if skip_constraints:
                continue

            if FieldAttrsConstants.INDEX in attrs and attrs[FieldAttrsConstants.INDEX] is True:
                index = MemgraphIndex(label, field)
                db.create_index(index)

            if FieldAttrsConstants.EXISTS in attrs and attrs[FieldAttrsConstants.EXISTS] is True:
                constraint = MemgraphConstraintExists(label, field)
                db.create_constraint(constraint)

            if FieldAttrsConstants.UNIQUE in attrs and attrs[FieldAttrsConstants.UNIQUE] is True:
                constraint = MemgraphConstraintUnique(label, field)
                db.create_constraint(constraint)

            if attrs and "db" in attrs:
                del attrs["db"]

        return cls


class Node(UniqueGraphObject, metaclass=NodeMetaclass):
    """Base class for node models.

    Subclass it to define a node label and its properties as pydantic fields. The class definition accepts these
    keyword arguments:

    - `label`: The label of the class. Defaults to the class name.
    - `labels`: Extra labels of the class. The labels of base classes are inherited.
    - `index`: If `True`, creates a label index on the class label. Needs `db`.
    - `db`: The [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] database to create the class's indexes and
        constraints in.

    Attributes:
        label: The label of the class.
        labels: All labels of the class, including inherited ones.

    Example:
        ```python
        from gqlalchemy import Field, Memgraph, Node

        db = Memgraph()

        class User(Node, index=True, db=db):
            id: str = Field(unique=True)
            name: str

        class Admin(User):
            level: int

        admin = Admin(id="1", name="Alice", level=3).save(db)
        print(Admin.labels)  # {'Admin', 'User'}
        ```
    """

    _labels: Set[str] = PrivateAttr()

    def __init__(self, **data):
        super().__init__(**data)
        self._labels = data.get("_labels", getattr(type(self), "labels", {"Node"}))

    def __str__(self) -> str:
        return "".join(
            (
                f"<{type(self).__name__}",
                f" id={self._id}",
                f" labels={self._labels}",
                f" properties={self._properties}",
                ">",
            )
        )

    def _get_cypher_unique_fields_or_block(self, variable_name: str) -> str:
        """Returns a Cypher condition that matches any of the node's unique fields."""
        cypher_unique_fields = []
        for field, field_definition in _get_model_fields(type(self)).items():
            attrs = _get_field_attrs(field_definition)
            if "unique" in attrs:
                value = getattr(self, field)
                if value is not None:
                    cypher_unique_fields.append(f"{variable_name}.{field} = {self.escape_value(value)}")

        return " " + " OR ".join(cypher_unique_fields) + " "

    def has_unique_fields(self) -> bool:
        """Returns `True` if the node has a unique field whose value isn't `None`."""
        for field, field_definition in _get_model_fields(type(self)).items():
            if "unique" in _get_field_attrs(field_definition):
                if getattr(self, field) is not None:
                    return True
        return False

    @property
    def _label(self) -> str:
        return ":".join(sorted(self._labels))

    def save(self, db: "Database") -> "Node":  # noqa F821
        """Saves the node to the database.

        If the node has an ID, updates the node with that ID. Otherwise, if the node has unique fields set, updates
        the node whose unique fields match, or creates a new node if none does. Otherwise, creates a new node.
        Properties set to `None` aren't written.

        Args:
            db: The database to save the node to.

        Returns:
            The node itself, updated with the saved properties and ID.

        Raises:
            GQLAlchemyUniquenessConstraintError: If the unique fields match more than one node.
            GQLAlchemyOnDiskPropertyDatabaseNotDefinedError: If the node has an `on_disk` property set and no
                on-disk property database is set.
        """
        node = db.save_node(self)
        for field in _get_model_fields(type(self)):
            setattr(self, field, getattr(node, field))
        self._id = node._id
        return self

    def load(self, db: "Database") -> "Node":  # noqa F821
        """Loads the node from the database.

        If the node has an ID, loads the node with that ID. Otherwise, if the node has unique fields set, loads the
        node whose unique fields match. Otherwise, loads the node whose properties all match the node's properties
        that aren't `None`.

        Args:
            db: The database to load the node from.

        Returns:
            The node itself, updated with the loaded properties and ID.

        Raises:
            GQLAlchemyError: If no node or more than one node matches.
        """
        node = db.load_node(self)
        for field in _get_model_fields(type(self)):
            setattr(self, field, getattr(node, field))
        self._id = node._id
        return self

    def get_or_create(self, db: "Database") -> Tuple["Node", bool]:  # noqa F821
        """Loads the node from the database, or saves it if it can't be loaded.

        Args:
            db: The database to load the node from or save it to.

        Returns:
            The node and `True` if it was created, or the node and `False` if it was loaded.
        """
        try:
            return self.load(db=db), False
        except GQLAlchemyError:
            return self.save(db=db), True


class RelationshipMetaclass(BaseModel.__class__):
    """Metaclass of [`Relationship`][gqlalchemy.models.Relationship].

    When a `Relationship` subclass is defined, it sets the class attribute `type`.
    """

    def __new__(mcs, name, bases, namespace, **kwargs):  # noqa C901
        """Creates `Relationship` or a subclass of it."""
        cls = super().__new__(mcs, name, bases, namespace, **kwargs)
        if name != "Relationship":
            cls.type = kwargs.get("type", name)

        return cls


class Relationship(UniqueGraphObject, metaclass=RelationshipMetaclass):
    """Base class for relationship models.

    Subclass it to define a relationship type and its properties as pydantic fields. The class definition accepts the
    keyword argument `type`, the relationship type, which defaults to the class name.

    Pass `_start_node_id` and `_end_node_id`, the IDs of the start and end nodes, when you create a relationship.

    Attributes:
        type: The relationship type of the class.

    Example:
        ```python
        from gqlalchemy import Memgraph, Node, Relationship

        db = Memgraph()

        class User(Node):
            name: str

        class Follows(Relationship, type="FOLLOWS"):
            since: int

        alice = User(name="Alice").save(db)
        bob = User(name="Bob").save(db)
        Follows(_start_node_id=alice._id, _end_node_id=bob._id, since=2024).save(db)
        ```
    """

    _end_node_id: int = PrivateAttr()
    _start_node_id: int = PrivateAttr()
    _type: str = PrivateAttr()

    def __init__(self, **data):
        super().__init__(**data)
        self._start_node_id = data.get("_start_node_id")
        self._end_node_id = data.get("_end_node_id")
        self._type = data.get("_type", getattr(type(self), "type", "Relationship"))

    @property
    def _nodes(self) -> Tuple[int, int]:
        return (self._start_node_id, self._end_node_id)

    def __str__(self) -> str:
        return "".join(
            (
                f"<{type(self).__name__}",
                f" id={self._id}",
                f" start_node_id={self._start_node_id}",
                f" end_node_id={self._end_node_id}",
                f" nodes={self._nodes}",
                f" type={self._type}",
                f" properties={self._properties}",
                ">",
            )
        )

    def save(self, db: "Database") -> "Relationship":  # noqa F821
        """Saves the relationship to the database.

        If the relationship has an ID, updates the relationship with that ID. Otherwise, creates a new relationship
        between the start and end nodes. To update an existing relationship whose ID you don't know, call `load`
        first.

        Args:
            db: The database to save the relationship to.

        Returns:
            The relationship itself, updated with the saved properties and ID.

        Raises:
            GQLAlchemyError: If the relationship has no ID and no start or end node ID.
        """
        relationship = db.save_relationship(self)
        for field in _get_model_fields(type(self)):
            setattr(self, field, getattr(relationship, field))
        self._id = relationship._id
        return self

    def load(self, db: "Database") -> "Relationship":  # noqa F821
        """Loads the relationship from the database.

        If the relationship has an ID, loads the relationship with that ID. Otherwise, loads the relationship between
        the start and end nodes whose properties match the relationship's properties that aren't `None`.

        Args:
            db: The database to load the relationship from.

        Returns:
            The relationship itself, updated with the loaded properties and ID.

        Raises:
            GQLAlchemyError: If no relationship or more than one relationship matches, or if the relationship has no
                ID and no start or end node ID.
        """
        relationship = db.load_relationship(self)
        for field in _get_model_fields(type(self)):
            setattr(self, field, getattr(relationship, field))
        self._id = relationship._id
        return self

    def get_or_create(self, db: "Database") -> Tuple["Relationship", bool]:  # noqa F821
        """Loads the relationship from the database, or saves it if it can't be loaded.

        Args:
            db: The database to load the relationship from or save it to.

        Returns:
            The relationship and `True` if it was created, or the relationship and `False` if it was loaded.
        """
        try:
            return self.load(db=db), False
        except GQLAlchemyError:
            return self.save(db=db), True


class Path(GraphObject):
    """A path returned by a query: a sequence of nodes and the relationships between them."""

    _nodes: Iterable[Node] = PrivateAttr()
    _relationships: Iterable[Relationship] = PrivateAttr()

    def __init__(self, **data):
        super().__init__(**data)
        self._nodes = data.get("_nodes")
        self._relationships = data.get("_relationships")

    def __str__(self) -> str:
        return "".join(
            (
                f"<{type(self).__name__}",
                f" nodes={self._nodes}",
                f" relationships={self._relationships}>",
            )
        )
