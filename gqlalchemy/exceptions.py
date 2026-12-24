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

"""Exceptions and warnings raised by GQLAlchemy, and helpers that raise them."""

from enum import Enum
import time

import mgclient

DATABASE_MISSING_IN_FIELD_ERROR_MESSAGE = """
Can't have an index on a property without providing the database `db` object.
Define your property as:
  {field}: {field_type} = Field({constraint}=True, db=Memgraph())
"""

DATABASE_MISSING_IN_NODE_CLASS_ERROR_MESSAGE = """
Can't have an index on a label without providing the database `db` object.
Define your class as:
  {cls.__name__}(Node, index=True, db=Memgraph())
"""

SUBCLASS_NOT_FOUND_WARNING = """
GraphObject subclass(es) '{types}' not found.
'{cls.__name__}' will be used until you create a subclass.
"""

ON_DISK_PROPERTY_DATABASE_NOT_DEFINED_ERROR = """
Error: Saving a node with an on_disk property without specifying an on disk database.

Add an on_disk_db like this:

from gqlalchemy import Memgraph, SQLitePropertyDatabase

db = Memgraph()
SQLitePropertyDatabase("path-to-sqlite-db", db)
"""

MISSING_OPTIONAL_DEPENDENCY = """
No module named '{dependency_name}'
"""

MISSING_ORDER = """
The second argument of the tuple must be order: ASC, ASCENDING, DESC or DESCENDING.
"""

ORDER_BY_TYPE_ERROR = """
TypeError: The argument provided is of wrong type. Please provide str, tuple[str, str] or list[tuple[str, str]].
"""

LITERAL_AND_EXPRESSION_MISSING = """
Can't create {clause} query without providing either 'literal' or 'expression' keyword arguments,
that can be literals, labels or properties.
"""

EXTRA_KEYWORD_ARGUMENTS = """
Can't create {clause} query with extra keyword arguments:
Please provide a value to either 'literal' or 'expression' keyword arguments.
"""

RESULT_QUERY_TYPE_ERROR = """
Can't create {clause} query:
The argument provided is of wrong type. Please provide str, tuple[str, str], list[Union[tuple[str, str], str]] or set[Union[tuple[str, str], str]].
"""

INSTANTIATION_ERROR = """
{class_name} class shouldn't be instantiated!
"""

TOO_LARGE_TUPLE_IN_RESULT_QUERY = """
Tuple argument in {clause} clause only has two arguments - variable name and alias.
"""

FILE_NOT_FOUND = """
File with path {path} not found.
"""

OPERATOR_TYPE_ERROR = """
Operator argument in {clause} clause that is a string must be a valid operator.
"""

TIMEOUT_ERROR_MESSAGE = "Waited too long for the port {port} on host {host} to start accepting connections."
DOCKER_TIMEOUT_ERROR_MESSAGE = "Waited too long for the Docker container to start."
MEMGRAPH_CONNECTION_ERROR_MESSAGE = "The Memgraph process probably died."


class QueryClause(Enum):
    """Cypher clauses that take an expression, used to name the clause in error messages."""

    WHERE = "WHERE"
    SET = "SET"


class GQLAlchemyWarning(Warning):
    """Base class for all warnings issued by GQLAlchemy."""

    def __str__(self) -> str:
        """Return the `message` attribute if the instance has one, else the default text."""
        if hasattr(self, "message"):
            return str(self.message)
        return super().__str__()


class GQLAlchemySubclassNotFoundWarning(GQLAlchemyWarning):
    """Issued when a database object has a label or type with no matching `Node` or `Relationship` subclass.

    The object is loaded as an instance of the closest known class instead.

    Args:
        types (str | list[str]): The relationship type or node labels with no matching subclass.
        cls (type): The class the object is loaded as instead.
    """

    def __init__(self, types, cls):
        self.message = SUBCLASS_NOT_FOUND_WARNING.format(types=types, cls=cls)


class GQLAlchemyError(Exception):
    """Base class for all errors raised by GQLAlchemy."""

    def __str__(self) -> str:
        """Return the `message` attribute if the instance has one, else the default text."""
        if hasattr(self, "message"):
            return str(self.message)
        return super().__str__()


class GQLAlchemyUniquenessConstraintError(GQLAlchemyError):
    """Raised when saving a node whose unique fields match more than one node in the database."""

    pass


class GQLAlchemyDatabaseMissingInFieldError(GQLAlchemyError):
    """Raised when a field defines an index or constraint but no database object (`db`) is given.

    Args:
        constraint: The name of the index or constraint argument, for example `index` or `unique`.
        field: The name of the field.
        field_type: The type of the field.
    """

    def __init__(self, constraint: str, field: str, field_type: str):
        self.message = DATABASE_MISSING_IN_FIELD_ERROR_MESSAGE.format(
            constraint=constraint,
            field=field,
            field_type=field_type,
        )


class GQLAlchemyDatabaseMissingInNodeClassError(GQLAlchemyError):
    """Raised when a `Node` subclass is defined with `index=True` but no database object (`db`).

    Args:
        cls (type): The `Node` subclass that is being defined.
    """

    def __init__(self, cls):
        self.message = DATABASE_MISSING_IN_NODE_CLASS_ERROR_MESSAGE.format(cls=cls)


class GQLAlchemyOnDiskPropertyDatabaseNotDefinedError(GQLAlchemyError):
    """Raised when saving or loading an object with an `on_disk` property while no on-disk property database is set."""

    def __init__(self):
        self.message = ON_DISK_PROPERTY_DATABASE_NOT_DEFINED_ERROR


class GQLAlchemyMissingOrder(GQLAlchemyError):
    """Raised when the second element of an `ORDER BY` tuple isn't an `Order` value."""

    def __init__(self):
        self.message = MISSING_ORDER


class GQLAlchemyOrderByTypeError(GQLAlchemyError):
    """Raised when an `ORDER BY` item is neither a string nor a tuple."""

    def __init__(self):
        self.message = ORDER_BY_TYPE_ERROR


class GQLAlchemyLiteralAndExpressionMissing(GQLAlchemyError):
    """Raised when a binary condition in a `WHERE` clause gets neither `literal` nor `expression`.

    Args:
        clause: The clause that is being built.
    """

    def __init__(self, clause: str):
        self.message = LITERAL_AND_EXPRESSION_MISSING.format(clause=clause)


class GQLAlchemyExtraKeywordArguments(GQLAlchemyError):
    """Raised when a `WHERE` condition gets both `literal` and `expression`, or a unary operator gets either.

    Args:
        clause: The clause that is being built.
    """

    def __init__(self, clause: str):
        self.message = EXTRA_KEYWORD_ARGUMENTS.format(clause=clause)


class GQLAlchemyTooLargeTupleInResultQuery(GQLAlchemyError):
    """Raised when a tuple passed to `RETURN`, `WITH` or `YIELD` has more than two elements.

    Args:
        clause (str): The clause that is being built.
    """

    def __init__(self, clause) -> None:
        self.message = TOO_LARGE_TUPLE_IN_RESULT_QUERY.format(clause=clause)


class GQLAlchemyResultQueryTypeError(GQLAlchemyError):
    """Raised when an argument passed to `RETURN`, `WITH` or `YIELD` is of an unsupported type.

    Args:
        clause (str): The clause that is being built.
    """

    def __init__(self, clause):
        self.message = RESULT_QUERY_TYPE_ERROR.format(clause=clause)


class GQLAlchemyInstantiationError(GQLAlchemyError):
    """Raised when a class that is meant only as a base class is instantiated.

    Args:
        class_name (str): The name of the class.
    """

    def __init__(self, class_name) -> None:
        self.message = INSTANTIATION_ERROR.format(class_name=class_name)


class GQLAlchemyDatabaseError(GQLAlchemyError):
    """Raised when the database returns an error while a query is executed.

    Args:
        message (Exception | str): The original error or its message.
    """

    def __init__(self, message):
        self.message = message


class GQLAlchemyTransientError(GQLAlchemyDatabaseError):
    """A database error that is worth retrying."""

    pass


class GQLAlchemyOperatorTypeError(GQLAlchemyError):
    """Raised when the operator passed to a `WHERE` condition is a string that isn't a valid operator.

    Args:
        clause (str): The clause that is being built.
    """

    def __init__(self, clause) -> None:
        self.message = OPERATOR_TYPE_ERROR.format(clause=clause)


class GQLAlchemyTimeoutError(GQLAlchemyError):
    """Base class for errors raised when waiting for something takes too long.

    Args:
        message (str): The error message.
    """

    def __init__(self, message):
        self.message = message


class GQLAlchemyWaitForPortError(GQLAlchemyTimeoutError):
    """Raised when a port doesn't start accepting connections before the timeout.

    Args:
        port (int): The port that was checked.
        host (str): The host that was checked.
    """

    def __init__(self, port, host):
        super().__init__(message=TIMEOUT_ERROR_MESSAGE.format(port=port, host=host))


class GQLAlchemyWaitForDockerError(GQLAlchemyTimeoutError):
    """Raised when a Docker container isn't running before the timeout."""

    def __init__(self):
        super().__init__(message=DOCKER_TIMEOUT_ERROR_MESSAGE)


class GQLAlchemyWaitForConnectionError(GQLAlchemyTimeoutError):
    """Raised when a connection to Memgraph can't be made, for example because the Memgraph process died."""

    def __init__(self):
        super().__init__(message=MEMGRAPH_CONNECTION_ERROR_MESSAGE)


class GQLAlchemyFileNotFoundError(GQLAlchemyError):
    """Raised when a file that GQLAlchemy needs to read doesn't exist.

    Args:
        path (str): The path of the missing file.
    """

    def __init__(self, path):
        self.message = FILE_NOT_FOUND.format(path=path)


def raise_if_not_imported(dependency, dependency_name):
    """Raises an error if an optional dependency couldn't be imported.

    Args:
        dependency (Any): The imported module, or a falsy value such as `None` if the import failed.
        dependency_name (str): The name of the module, shown in the error message.

    Raises:
        ModuleNotFoundError: If `dependency` is falsy.
    """
    if not dependency:
        raise ModuleNotFoundError(MISSING_OPTIONAL_DEPENDENCY.format(dependency_name=dependency_name))


def database_error_handler(func):
    """Decorates a function so that errors it raises are wrapped in GQLAlchemy database errors.

    Args:
        func (Callable): The function to wrap.

    Returns:
        (Callable): The wrapped function. It raises
            [`GQLAlchemyTransientError`][gqlalchemy.exceptions.GQLAlchemyTransientError] when `func` raises
            `mgclient.TransientError`, and [`GQLAlchemyDatabaseError`][gqlalchemy.exceptions.GQLAlchemyDatabaseError]
            when `func` raises any other exception.
    """

    def inner_function(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except mgclient.TransientError as e:
            raise GQLAlchemyTransientError(e) from e
        except Exception as e:
            raise GQLAlchemyDatabaseError(e) from e

    return inner_function


def connection_handler(func, delay: float = 0.01, timeout: float = 5.0, backoff: int = 2):
    """Wraps a function that creates a connection so that it's retried until it succeeds or times out.

    Args:
        func (Callable): The function that tries to create the connection.
        delay: The number of seconds to wait before the first retry.
        timeout: The number of seconds after which to stop retrying.
        backoff: The factor the delay is multiplied by after each retry.

    Returns:
        (Callable): The wrapped function. When `func` still raises after `timeout` seconds, it raises
            [`GQLAlchemyWaitForConnectionError`][gqlalchemy.exceptions.GQLAlchemyWaitForConnectionError] from the
            last error.
    """

    def _handler(*args, **kwargs):
        start_time = time.perf_counter()
        current_delay = delay
        while True:
            try:
                return func(*args, **kwargs)
            except Exception as ex:
                time.sleep(current_delay)
                if time.perf_counter() - start_time >= timeout:
                    raise GQLAlchemyWaitForConnectionError from ex

                current_delay *= backoff

    return _handler
