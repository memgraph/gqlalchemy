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

"""Query module procedures loaded in Memgraph and the parsing of their signatures."""

from typing import Dict, Tuple, List

QM_KEY_NAME = "name"
QM_KEY_VALUE = "value"
QM_KEY_DEFAULT = "default"
QM_KEY_TYPE = "type"

QM_FIELD_NAME = "name"
QM_FIELD_IS_EDITABLE = "is_editable"
QM_FIELD_IS_WRITE = "is_write"
QM_FIELD_PATH = "path"
QM_FIELD_SIGNATURE = "signature"

LEFT_PARENTHESIS = "("
RIGHT_PARENTHESIS = ")"
EQUALS_DELIMITER = " = "
NAME_TYPE_DELIMITER = " :: "
COMMA_SEP = ", "
STRING_TYPE = "STRING"
QUOTATION_MARK = '"'


class QueryModule:
    """A query module procedure loaded in Memgraph, as listed by `CALL mg.procedures()`.

    [`Memgraph.get_procedures()`][gqlalchemy.vendors.memgraph.Memgraph.get_procedures] returns these objects.
    The constructor takes the columns of a `mg.procedures()` result row as keyword arguments.

    Args:
        **kwargs (Any): The procedure's `name`, `signature`, `is_write`, `is_editable` and `path`.

    Attributes:
        name: The full name of the procedure, `module.procedure`.
        is_editable: Whether the module file can be edited.
        is_write: Whether the procedure writes to the database.
        path: The path to the module file.
        signature: The procedure's signature.
        arguments: The procedure's arguments, parsed from the signature with
            [`parse_query_module_signature`][gqlalchemy.graph_algorithms.query_modules.parse_query_module_signature].
        returns: The procedure's results, parsed from the signature.
    """

    def __init__(self, **kwargs) -> None:
        arguments, returns = parse_query_module_signature(kwargs[QM_FIELD_SIGNATURE])

        self.name = kwargs[QM_FIELD_NAME]
        self.is_editable = kwargs[QM_FIELD_IS_EDITABLE]
        self.is_write = kwargs[QM_FIELD_IS_WRITE]
        self.path = kwargs[QM_FIELD_PATH]
        self.signature = kwargs[QM_FIELD_SIGNATURE]
        self.arguments = arguments
        self.returns = returns

    def __str__(self) -> str:
        return self.name

    def set_argument_values(self, **kwargs) -> None:
        """Sets the values of the procedure's arguments, so it can be called.

        Args:
            **kwargs (Any): Argument values by argument name. The values are stored as strings.

        Raises:
            KeyError: When an argument isn't in `arguments`.
        """
        for argument_name in kwargs:
            has_arg = False
            for argument_dict in self.arguments:
                if argument_dict[QM_KEY_NAME] == argument_name:
                    argument_dict[QM_KEY_VALUE] = str(kwargs[argument_name])
                    has_arg = True
                    break
            if not has_arg:
                raise KeyError(f"{argument_name} is not an argument in this query module.")

    def get_arguments_for_call(self) -> str:
        """Returns the argument values as `value1, value2, ...` for the query builder's `call()` method.

        An argument without a set value gets its default value. `STRING` values are put in double quotes.

        Returns:
            The comma-separated argument values.

        Raises:
            KeyError: When an argument has neither a set value nor a default value.
        """
        arguments_str = ""

        for argument_dict in self.arguments:
            if QM_KEY_VALUE in argument_dict:
                val = argument_dict[QM_KEY_VALUE]
            elif QM_KEY_DEFAULT in argument_dict:
                val = argument_dict[QM_KEY_DEFAULT]
            else:
                raise KeyError(f"{argument_dict[QM_KEY_NAME]} has no value set.")

            if argument_dict[QM_KEY_TYPE] == STRING_TYPE:
                arguments_str += QUOTATION_MARK + val + QUOTATION_MARK
            else:
                arguments_str += val

            arguments_str += COMMA_SEP

        return arguments_str[:-2]


def parse_query_module_signature(signature: str) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Parses a procedure signature returned by Memgraph into its arguments and results.

    Each argument and result is a dictionary with the keys `name` and `type`, and `default` (as a
    string) when the argument has a default value.

    Args:
        signature: The procedure signature, as in the `signature` column of `CALL mg.procedures()`.

    Returns:
        A list of arguments and a list of results.

    Examples:
        ```python
        parse_query_module_signature(
            "dummy_module.dummy(lst :: LIST OF STRING, num = 3 :: NUMBER) :: (ret :: STRING)"
        )
        # ([{"type": "LIST OF STRING", "name": "lst"}, {"type": "NUMBER", "name": "num", "default": "3"}],
        #  [{"type": "STRING", "name": "ret"}])
        ```
    """
    end_arguments_parenthesis = signature.index(RIGHT_PARENTHESIS)
    arguments_field = signature[signature.index(LEFT_PARENTHESIS) + 1 : end_arguments_parenthesis]
    returns_field = signature[
        signature.index(LEFT_PARENTHESIS, end_arguments_parenthesis) + 1 : signature.index(
            RIGHT_PARENTHESIS, end_arguments_parenthesis + 1
        )
    ]

    arguments = parse_field(
        vars_field=arguments_field.strip(),
        name_type_delimiter=NAME_TYPE_DELIMITER,
        default_value_delimiter=EQUALS_DELIMITER,
    )
    returns = parse_field(
        vars_field=returns_field.strip(),
        name_type_delimiter=NAME_TYPE_DELIMITER,
        default_value_delimiter=EQUALS_DELIMITER,
    )

    return arguments, returns


def parse_field(
    vars_field: str, name_type_delimiter: str = NAME_TYPE_DELIMITER, default_value_delimiter: str = EQUALS_DELIMITER
) -> List[Dict[str, str]]:
    """Parses the arguments or results part of a procedure signature.

    Args:
        vars_field: The part of the signature inside the parentheses, for example
            `lst :: LIST OF STRING, num = 3 :: NUMBER`.
        name_type_delimiter: The delimiter between a name and its type.
        default_value_delimiter: The delimiter between a name and its default value.

    Returns:
        A list with a dictionary for each argument or result, with the keys `name`, `type` and, if there is
            a default value, `default`.
    """
    if len(vars_field) == 0:
        return []

    vars = []

    for var in vars_field.split(COMMA_SEP):
        var_dict = {}
        sides = var.split(name_type_delimiter)
        var_dict[QM_KEY_TYPE] = sides[1]
        if default_value_delimiter in sides[0]:
            splt = sides[0].split(default_value_delimiter)
            var_dict[QM_KEY_NAME] = splt[0]
            var_dict[QM_KEY_DEFAULT] = splt[1].strip(QUOTATION_MARK)
        else:
            var_dict[QM_KEY_NAME] = sides[0]

        vars.append(var_dict)

    return vars
