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

import os
import pathlib
import pytest

from gqlalchemy.exceptions import (
    GQLAlchemyWaitForPortError,
    GQLAlchemyWaitForDockerError,
)
from gqlalchemy import instance_runner
from gqlalchemy.instance_runner import (
    DockerImage,
    MemgraphInstanceBinary,
    wait_for_port,
    wait_for_docker_container,
)


def test_instances_have_independent_configs():
    first = MemgraphInstanceBinary(port=7690)
    second = MemgraphInstanceBinary(port=7691)

    assert first.config["--bolt-port"] == 7690
    assert second.config["--bolt-port"] == 7691


def test_instance_does_not_mutate_passed_config():
    config = {"--log-level": "TRACE"}

    instance = MemgraphInstanceBinary(port=7690, config=config)

    assert config == {"--log-level": "TRACE"}
    assert instance.config == {"--log-level": "TRACE", "--bolt-port": 7690, "--bolt-address": "0.0.0.0"}


@pytest.mark.parametrize("host, expected_host", [("0.0.0.0", "127.0.0.1"), ("192.0.2.1", "192.0.2.1")])
@pytest.mark.parametrize("access", ["property", "connect"])
def test_instance_connects_to_destination_host(monkeypatch, host, expected_host, access):
    monkeypatch.setattr(instance_runner, "Memgraph", lambda host, port: (host, port))
    instance = MemgraphInstanceBinary(host=host, port=7690)
    if access == "connect":
        monkeypatch.setattr(instance, "is_running", lambda: True)
        connection = instance.connect()
    else:
        connection = instance.memgraph

    assert connection == (expected_host, 7690)


@pytest.mark.parametrize("host, expected_host", [("0.0.0.0", "127.0.0.1"), ("192.0.2.1", "192.0.2.1")])
def test_binary_start_waits_on_destination_host(monkeypatch, host, expected_host):
    monkeypatch.setattr(instance_runner.subprocess, "Popen", lambda *args, **kwargs: None)
    ready_checks = []
    monkeypatch.setattr(instance_runner, "wait_for_port", lambda host, port: ready_checks.append((host, port)))
    instance = MemgraphInstanceBinary(host=host, port=7690)

    instance._start_instance()

    assert ready_checks == [(expected_host, 7690)]


def test_wait_for_port():
    with pytest.raises(GQLAlchemyWaitForPortError):
        wait_for_port(port=0000, timeout=1)


@pytest.mark.extras
@pytest.mark.docker
def test_wait_for_docker_container():
    docker = pytest.importorskip("docker")

    container = docker.from_env().containers.create(DockerImage.MEMGRAPH.value)
    with pytest.raises(GQLAlchemyWaitForDockerError):
        wait_for_docker_container(container, timeout=1)


@pytest.mark.extras
@pytest.mark.docker
def test_start_memgraph_docker(memgraph_instance_docker_without_config):
    memgraph_instance_docker_without_config.start()
    assert memgraph_instance_docker_without_config.is_running()


@pytest.mark.extras
@pytest.mark.docker
def test_start_and_connect_memgraph_docker_config(memgraph_instance_docker_with_config):
    memgraph_instance_docker_with_config.start()
    conn = memgraph_instance_docker_with_config.connect()
    assert list(conn.execute_and_fetch("RETURN 100 AS result"))[0]["result"] == 100


@pytest.mark.extras
@pytest.mark.docker
def test_start_and_connect_memgraph_without_docker_config(memgraph_instance_docker_without_config):
    memgraph_instance_docker_without_config.start()
    memgraph = memgraph_instance_docker_without_config.connect()
    assert list(memgraph.execute_and_fetch("RETURN 100 AS result"))[0]["result"] == 100


@pytest.mark.ubuntu
def test_start_and_connect_memgraph_binary():
    path = pathlib.Path().resolve() / "memgraph_one"
    os.system(f"mkdir {path}")
    os.system(f"sudo chown -R memgraph:memgraph {path}")
    memgraph_instance = MemgraphInstanceBinary(
        port=7693, config={"--data-directory": str(path)}, binary_path="/usr/lib/memgraph/memgraph", user="memgraph"
    )
    memgraph = memgraph_instance.start_and_connect()
    assert memgraph_instance.is_running()
    assert list(memgraph.execute_and_fetch("RETURN 100 AS result"))[0]["result"] == 100
    memgraph_instance.stop()
    assert not memgraph_instance.is_running()
    os.system(f"rm -rf {path}")


@pytest.mark.ubuntu
def test_start_and_connect_memgraph_binary_config():
    path = pathlib.Path().resolve() / "memgraph_two/"
    os.system(f"mkdir {path}")
    os.system(f"sudo chown -R memgraph:memgraph {path}")
    memgraph_instance = MemgraphInstanceBinary(
        port=7694, config={"--data-directory": str(path)}, binary_path="/usr/lib/memgraph/memgraph", user="memgraph"
    )
    memgraph = memgraph_instance.start_and_connect()
    assert memgraph_instance.is_running()
    assert list(memgraph.execute_and_fetch("RETURN 100 AS result"))[0]["result"] == 100
    memgraph_instance.stop()
    assert not memgraph_instance.is_running()
    os.system(f"rm -rf {path}")


@pytest.mark.ubuntu
def test_start_memgraph_binary_connect():
    path = pathlib.Path().resolve() / "memgraph_three"
    os.system(f"mkdir {path}")
    os.system(f"sudo chown -R memgraph:memgraph {path}")
    memgraph_instance = MemgraphInstanceBinary(
        port=7695, config={"--data-directory": str(path)}, binary_path="/usr/lib/memgraph/memgraph", user="memgraph"
    )
    memgraph_instance.start()
    assert memgraph_instance.is_running()
    memgraph = memgraph_instance.connect()
    assert list(memgraph.execute_and_fetch("RETURN 100 AS result"))[0]["result"] == 100
    memgraph_instance.stop()
    assert not memgraph_instance.is_running()
    os.system(f"rm -rf {path}")
