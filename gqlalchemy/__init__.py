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

"""GQLAlchemy, an object graph mapper (OGM) and query builder for Memgraph and Neo4j.

The most used classes and functions can be imported straight from `gqlalchemy`:

- Database clients: [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] and
  [`Neo4j`][gqlalchemy.vendors.neo4j.Neo4j].
- OGM models: [`Node`][gqlalchemy.models.Node], [`Relationship`][gqlalchemy.models.Relationship],
  [`Path`][gqlalchemy.models.Path] and [`Field`][gqlalchemy.models.Field], plus the index, constraint,
  stream and trigger models in [`gqlalchemy.models`][gqlalchemy.models].
- Query builders: [`QueryBuilder`][gqlalchemy.query_builders.memgraph_query_builder.QueryBuilder]
  (also importable as `MemgraphQueryBuilder`),
  [`Neo4jQueryBuilder`][gqlalchemy.query_builders.neo4j_query_builder.Neo4jQueryBuilder] and the
  clause shortcuts `match`, `create`, `merge`, `call`, `unwind`, `with_`, `foreach`, `return_` and
  `load_csv` (see [`gqlalchemy.query_builders.declarative_base`][gqlalchemy.query_builders.declarative_base]).
- Instance runners: [`MemgraphInstanceBinary`][gqlalchemy.instance_runner.MemgraphInstanceBinary] and
  [`MemgraphInstanceDocker`][gqlalchemy.instance_runner.MemgraphInstanceDocker].
- On-disk property storage: [`SQLitePropertyDatabase`][gqlalchemy.disk_storage.SQLitePropertyDatabase].
- Exceptions: [`GQLAlchemyError`][gqlalchemy.exceptions.GQLAlchemyError] and the others in
  [`gqlalchemy.exceptions`][gqlalchemy.exceptions].

Graph import and export (NetworkX, PyG and table data) live in
[`gqlalchemy.transformations`][gqlalchemy.transformations], and the graph algorithm helpers in
[`gqlalchemy.graph_algorithms`][gqlalchemy.graph_algorithms].
"""

import warnings
from pydantic import validator as _validator  # noqa F401

from gqlalchemy.models import (  # noqa F401
    MemgraphConstraintExists,
    MemgraphConstraintUnique,
    MemgraphIndex,
    MemgraphKafkaStream,
    MemgraphPulsarStream,
    MemgraphTrigger,
    Neo4jConstraintUnique,
    Neo4jIndex,
    Node,
    Path,
    Relationship,
    Field,
)
from gqlalchemy.disk_storage import SQLitePropertyDatabase  # noqa F401
from gqlalchemy.instance_runner import (  # noqa F401
    DockerImage,
    MemgraphInstanceBinary,
    MemgraphInstanceDocker,
    wait_for_docker_container,
    wait_for_port,
)
from gqlalchemy.exceptions import (  # noqa F401
    GQLAlchemyError,
    GQLAlchemyWarning,
    GQLAlchemyDatabaseError,
    GQLAlchemyTransientError,
)

from gqlalchemy.query_builders import (  # noqa F401
    neo4j_query_builder,
    memgraph_query_builder,
    memgraph_query_builder as query_builder,
)
from gqlalchemy.query_builders.declarative_base import (  # noqa F401
    Call,
    Create,
    Foreach,
    InvalidMatchChainException,
    Return,
    Match,
    Merge,
    NoVariablesMatchedException,
    Unwind,
    With,
)
from gqlalchemy.query_builders.memgraph_query_builder import LoadCsv, QueryBuilder
from gqlalchemy.query_builders.neo4j_query_builder import Neo4jQueryBuilder  # noqa F401
from gqlalchemy.vendors.memgraph import Memgraph  # noqa F401
from gqlalchemy.vendors.neo4j import Neo4j  # noqa F401

warnings.filterwarnings("once", category=GQLAlchemyWarning)
__all__ = ["Memgraph"]
_validator_deprecation_warning_shown = False

call = Call
create = Create
match = Match
merge = Merge
unwind = Unwind
with_ = With
foreach = Foreach
return_ = Return
load_csv = LoadCsv
MemgraphQueryBuilder = QueryBuilder


def validator(*args, **kwargs):
    global _validator_deprecation_warning_shown
    if not _validator_deprecation_warning_shown:
        warnings.warn(
            "Importing 'validator' from this module is deprecated and will be "
            "removed in a future release. For Pydantic v2, migrate to "
            "'field_validator' where applicable, or keep importing "
            "'validator' from 'pydantic' for v1 compatibility.",
            DeprecationWarning,
            stacklevel=2,
        )
        _validator_deprecation_warning_shown = True
    return _validator(*args, **kwargs)
