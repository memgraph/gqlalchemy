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

"""Start, stop and connect to Memgraph instances run from a local binary or in Docker."""

import socket
import subprocess
import time
from abc import ABC, abstractmethod
from enum import Enum
from typing import Any, Dict, Union

try:
    import docker
except ModuleNotFoundError:
    docker = None
import psutil

from gqlalchemy.exceptions import (
    GQLAlchemyWaitForConnectionError,
    GQLAlchemyWaitForDockerError,
    GQLAlchemyWaitForPortError,
    raise_if_not_imported,
)
from gqlalchemy.vendors.memgraph import Memgraph


MEMGRAPH_DEFAULT_BINARY_PATH = "/usr/lib/memgraph/memgraph"
MEMGRAPH_DEFAULT_PORT = 7687
MEMGRAPH_CONFIG_BOLT_PORT = "--bolt-port"
MEMGRAPH_CONFIG_BOLT_ADDRESS = "--bolt-address"
DOCKER_IMAGE_TAG_LATEST = "latest"
LOOPBACK_ADDRESS = "127.0.0.1"
WILDCARD_ADDRESS = "0.0.0.0"


class DockerImage(Enum):
    """Docker images that [`MemgraphInstanceDocker`][gqlalchemy.instance_runner.MemgraphInstanceDocker] can run."""

    MEMGRAPH = "memgraph/memgraph"
    MAGE = "memgraph/memgraph-mage"


class DockerContainerStatus(Enum):
    """Docker container statuses."""

    EXITED = "exited"
    PAUSED = "paused"
    RESTARTING = "restarting"
    RUNNING = "running"


def wait_for_port(
    host: str = LOOPBACK_ADDRESS,
    port: int = MEMGRAPH_DEFAULT_PORT,
    delay: float = 0.01,
    timeout: float = 5.0,
    backoff: int = 2,
) -> None:
    """Waits for a TCP port to accept connections.

    Args:
        host: The IP address to check.
        port: The port to check.
        delay: The first delay between retries in seconds.
        timeout: How long to wait for the port in seconds.
        backoff: The factor the delay is multiplied by after each retry.

    Raises:
        GQLAlchemyWaitForPortError: If the port doesn't accept connections within `timeout`.
    """
    start_time = time.perf_counter()
    while True:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                break
        except OSError as ex:
            time.sleep(delay)
            if time.perf_counter() - start_time >= timeout:
                raise GQLAlchemyWaitForPortError(port=port, host=host) from ex

        delay *= backoff


def wait_for_docker_container(container, delay: float = 0.01, timeout: float = 5.0, backoff: int = 2) -> None:
    """Waits for a Docker container to reach the `running` status.

    Args:
        container (docker.models.containers.Container): The Docker container to wait for.
        delay: The first delay between retries in seconds.
        timeout: How long to wait for the status in seconds.
        backoff: The factor the delay is multiplied by after each retry.

    Raises:
        GQLAlchemyWaitForDockerError: If the container isn't running within `timeout`.
    """
    start_time = time.perf_counter()
    while container.status != DockerContainerStatus.RUNNING.value:
        container.reload()
        time.sleep(delay)

        if time.perf_counter() - start_time >= timeout:
            raise GQLAlchemyWaitForDockerError

        delay *= backoff


class MemgraphInstance(ABC):
    """Base class for running a Memgraph instance and connecting to it.

    Use one of its subclasses,
    [`MemgraphInstanceBinary`][gqlalchemy.instance_runner.MemgraphInstanceBinary] or
    [`MemgraphInstanceDocker`][gqlalchemy.instance_runner.MemgraphInstanceDocker].

    Args:
        host: The address Memgraph listens on (`--bolt-address`) and the client connects to.
        port: The Bolt port of Memgraph (`--bolt-port`).
        config: Memgraph configuration flags, for example `{"--log-level": "TRACE"}`. `--bolt-port` and
            `--bolt-address` are set from `port` and `host`.
    """

    def __init__(
        self,
        host: str = WILDCARD_ADDRESS,
        port: int = MEMGRAPH_DEFAULT_PORT,
        config: Dict[str, Union[str, int, bool]] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.config = dict(config) if config is not None else {}
        self.proc_mg = None
        self.config[MEMGRAPH_CONFIG_BOLT_PORT] = self.port
        self.config[MEMGRAPH_CONFIG_BOLT_ADDRESS] = self.host
        self._memgraph = None

    @property
    def memgraph(self) -> Memgraph:
        """The [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client for this instance, created on first use."""
        if self._memgraph is None:
            host = LOOPBACK_ADDRESS if self.host == WILDCARD_ADDRESS else self.host
            self._memgraph = Memgraph(host, self.port)

        return self._memgraph

    def set_config(self, config: Dict[str, Union[str, int, bool]]) -> None:
        """Updates the Memgraph configuration flags used the next time the instance starts.

        Args:
            config: The flags to add or change, for example `{"--log-level": "TRACE"}`.
        """
        self.config.update(config)

    def connect(self) -> "Memgraph":
        """Returns a client connected to the running instance.

        Returns:
            The [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client for this instance.

        Raises:
            GQLAlchemyWaitForConnectionError: If the instance isn't running.
        """
        if not self.is_running():
            raise GQLAlchemyWaitForConnectionError

        return self.memgraph

    def start_and_connect(self, restart: bool = False) -> "Memgraph":
        """Starts the Memgraph instance and returns a client connected to it.

        Args:
            restart: Whether to restart the instance if it's already running.

        Returns:
            The [`Memgraph`][gqlalchemy.vendors.memgraph.Memgraph] client for this instance.

        Raises:
            GQLAlchemyWaitForConnectionError: If the instance isn't running after it was started.
        """
        self.start(restart=restart)

        return self.connect()

    def start(self, restart: bool = False) -> None:
        """Starts the Memgraph instance.

        Args:
            restart: Whether to restart the instance if it's already running.
        """
        if not restart and self.is_running():
            return

        self.stop()
        self._start_instance()

    def stop(self) -> Any:
        """Stops the Memgraph instance if it's running."""
        if not self.is_running():
            return

        self._stop_instance()

    @abstractmethod
    def is_running(self) -> bool:
        """Returns `True` if the Memgraph instance is running."""
        pass

    @abstractmethod
    def _start_instance(self) -> None:
        pass

    @abstractmethod
    def _stop_instance(self) -> Any:
        pass


class MemgraphInstanceBinary(MemgraphInstance):
    """Runs Memgraph from a binary on a Unix system.

    Args:
        binary_path: The path to the Memgraph binary.
        user: The user to run the Memgraph process as (with `runuser`). If empty, Memgraph runs as the current user.
        **data (Any): The arguments of [`MemgraphInstance`][gqlalchemy.instance_runner.MemgraphInstance]: `host`, `port`
            and `config`.

    Examples:
        ```python
        from gqlalchemy.instance_runner import MemgraphInstanceBinary

        instance = MemgraphInstanceBinary(host="127.0.0.1", port=7698, config={"--log-level": "TRACE"})
        memgraph = instance.start_and_connect()
        instance.stop()
        ```
    """

    def __init__(self, binary_path: str = MEMGRAPH_DEFAULT_BINARY_PATH, user: str = "", **data) -> None:
        super().__init__(**data)
        self.binary_path = binary_path
        self.user = user

    def _start_instance(self) -> None:
        args_mg = f"{self.binary_path} " + (" ").join([f"{k}={v}" for k, v in self.config.items()])
        if self.user != "":
            args_mg = f"runuser -l {self.user} -c '{args_mg}'"

        self.proc_mg = subprocess.Popen(args_mg, shell=True)
        host = LOOPBACK_ADDRESS if self.host == WILDCARD_ADDRESS else self.host
        wait_for_port(host, self.port)

    def _stop_instance(self) -> None:
        procs = set()
        process = psutil.Process(self.proc_mg.pid)
        procs.add(process)
        for proc in process.children(recursive=True):
            procs.add(proc)
            proc.kill()

        process.kill()
        psutil.wait_procs(procs)

    def is_running(self) -> bool:
        """Returns `True` if the Memgraph process is running."""
        return self.proc_mg is not None and self.proc_mg.poll() is None


class MemgraphInstanceDocker(MemgraphInstance):
    """Runs Memgraph in a Docker container.

    Needs the `docker` extra (`pip install gqlalchemy[docker]`) and a running Docker daemon.

    Args:
        docker_image: The Docker image to run.
        docker_image_tag: The tag of the Docker image.
        **data (Any): The arguments of [`MemgraphInstance`][gqlalchemy.instance_runner.MemgraphInstance]: `host`, `port`
            and `config`.

    Raises:
        ModuleNotFoundError: If the `docker` package isn't installed.

    Examples:
        ```python
        from gqlalchemy.instance_runner import DockerImage, MemgraphInstanceDocker

        instance = MemgraphInstanceDocker(docker_image=DockerImage.MEMGRAPH, docker_image_tag="latest", port=7687)
        memgraph = instance.start_and_connect()
        instance.stop()
        ```
    """

    def __init__(
        self, docker_image: DockerImage = DockerImage.MEMGRAPH, docker_image_tag: str = DOCKER_IMAGE_TAG_LATEST, **data
    ) -> None:
        raise_if_not_imported(dependency=docker, dependency_name="docker")

        super().__init__(**data)
        self.docker_image = docker_image
        self.docker_image_tag = docker_image_tag
        self._client = docker.from_env()
        self._container = None

    def _start_instance(self) -> None:
        self._container = self._client.containers.run(
            image=f"{self.docker_image.value}:{self.docker_image_tag}",
            command=f"{MEMGRAPH_DEFAULT_BINARY_PATH} {(' ').join([f'{k}={v}' for k, v in self.config.items()])}",
            detach=True,
            ports={f"{self.port}/tcp": self.port},
        )
        wait_for_docker_container(self._container)

    def _stop_instance(self) -> Dict:
        self._container.stop()

        return self._container.wait()

    def is_running(self) -> bool:
        """Returns `True` if the Memgraph container is running."""
        if self._container is None:
            return False

        self._container.reload()

        return self._container.status == DockerContainerStatus.RUNNING.value
