import json
import shutil
import signal
import tempfile
import time
from datetime import datetime, timedelta
from os import makedirs, remove
from pathlib import Path
from typing import Iterable, Tuple, Union
from unittest.mock import Mock, patch

import pytest
import pytz

import python_on_whales
from python_on_whales import DockerClient, DockerException
from python_on_whales.components.compose.models import ComposeConfig, ComposeEvent
from python_on_whales.exceptions import NoSuchImage
from python_on_whales.test_utils import get_all_jsons
from python_on_whales.utils import PROJECT_ROOT

pytestmark = pytest.mark.skipif(
    not python_on_whales.docker.compose.is_installed(),
    reason="Those tests need docker compose.",
)

docker = DockerClient(
    compose_files=[
        PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
    ],
    compose_compatibility=True,
)


def mock_KeyboardInterrupt(signum, frame):
    raise KeyboardInterrupt("Time is up")


def test_build_empty_list_of_services():
    previous_images = set(docker.image.list())
    docker.compose.build([])
    assert previous_images == set(docker.image.list())


@patch("python_on_whales.components.compose.cli_wrapper.run")
def test__build_with_dependencies(run_mock: Mock):
    test_services = ["test_a", "test_b"]
    docker.compose.build(services=test_services, with_dependencies=True)
    run_mock.assert_called_once()
    assert "--with-dependencies" in run_mock.call_args.args[0]


def test_create_empty_list_of_services():
    previous_containers = set(docker.ps(all=True))
    docker.compose.create([])
    assert previous_containers == set(docker.ps(all=True))


def test_kill_empty_list_of_services():
    docker.compose.up(["my_service", "busybox", "alpine"], detach=True)
    time.sleep(1)
    all_running_containers = set(docker.ps())
    docker.compose.kill([])
    assert all_running_containers == set(docker.ps())
    docker.compose.down(timeout=1)


def test_wait_for_service():
    docker = python_on_whales.DockerClient(
        compose_files=[Path(__file__).parent / "compose-with-healthcheck.yml"]
    )
    # ensure environment is clean
    docker.compose.down(timeout=1, volumes=True)

    docker.compose.up(["my_redis"], detach=True)
    # this should be too fast and the healthcheck shouldn't be ready
    container = docker.compose.ps()[0]
    assert container.state.health.status == "starting"
    docker.compose.down(timeout=1, volumes=True)

    # now we use wait, and we check that it's healthy as soon as the function returns
    docker.compose.up(["my_redis"], detach=True, wait=True)
    container = docker.compose.ps()[0]
    assert container.state.health.status == "healthy"
    docker.compose.down(timeout=1, volumes=True)

    # now we use wait with timeout and check that timeout respects
    with pytest.raises(DockerException) as exc_info:
        list(
            docker.compose.up(
                ["unhealthy_service"],
                detach=True,
                wait=True,
                wait_timeout=1,
                stream_logs=True,
            )
        )
    assert "application not healthy after" in exc_info.value.stderr
    docker.compose.down(timeout=1, volumes=True)


def test_pause_empty_list_of_services():
    docker.compose.up(["my_service", "busybox", "alpine"], detach=True)
    time.sleep(1)
    number_of_paused_containers = len([x for x in docker.ps() if x.state.paused])
    docker.compose.pause([])
    assert number_of_paused_containers == len(
        [x for x in docker.ps() if x.state.paused]
    )
    docker.compose.down(timeout=1)


def test_remove_empty_list_of_services():
    docker.compose.up(["my_service", "busybox", "alpine"], detach=True)
    time.sleep(1)
    number_of_containers = len(docker.ps())
    docker.compose.rm([], stop=True)
    assert number_of_containers == len(docker.ps())
    docker.compose.down(timeout=1)


def test_pull_empty_list_of_services():
    len_list_of_images = len(docker.image.list())
    docker.compose.pull([])
    assert len_list_of_images == len(docker.image.list())


def test_push_empty_list_of_services():
    docker.compose.push([])


def test_compose_project_name():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_project_name="dudu",
        compose_compatibility=True,
    )
    docker.compose.up(["busybox", "alpine"], detach=True)
    containers = docker.compose.ps()
    container_names = set(x.name for x in containers)
    assert container_names == {"dudu_busybox_1", "dudu_alpine_1"}
    docker.compose.down(timeout=1)


def test_docker_compose_build():
    docker.compose.build()
    docker.compose.build(["my_service"])
    docker.compose.build("my_service")
    docker.image.remove("some_random_image")


def test_docker_compose_build_stream():
    logs = list(docker.compose.build(["my_service"], stream_logs=True))
    assert len(logs) >= 3
    logs_as_big_binary = b""
    for log_type, log_value in logs:
        assert log_type in ("stdout", "stderr")
        logs_as_big_binary += log_value

    assert b"load .dockerignore" in logs_as_big_binary
    assert b"DONE" in logs_as_big_binary

    docker.image.remove("some_random_image")


def test_docker_compose_build_with_arguments():
    docker.compose.build(
        build_args={"PYTHON_VERSION": "3.7"},
        cache=False,
        progress="plain",
        pull=True,
        quiet=True,
    )
    docker.image.remove("some_random_image")


def test_docker_compose_up_down():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_ends_quickly.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(["busybox", "alpine"])
    output_of_down = docker.compose.down(timeout=1)
    assert output_of_down is None
    assert docker.compose.ps() == []


@pytest.mark.parametrize(
    "dependencies_value, expected_running_containers", [(True, 2), (False, 1)]
)
def test_docker_compose_up_dependencies(
    dependencies_value, expected_running_containers
):
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_compatibility=True,
    )

    try:
        docker.compose.up(
            ["busybox-2-electric-boogaloo"],
            dependencies=dependencies_value,
            detach=True,
        )
        running_containers = docker.compose.ps()
    finally:
        docker.compose.down(timeout=1)

    assert len(running_containers) == expected_running_containers


def test_docker_compose_up_down_streaming():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_ends_quickly.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(["busybox", "alpine"])
    logs = list(docker.compose.down(timeout=1, stream_logs=True))

    assert len(logs) >= 3
    logs_as_big_binary = b""
    for log_type, log_value in logs:
        assert log_type in ("stdout", "stderr")
        logs_as_big_binary += log_value

    assert b"Removed" in logs_as_big_binary
    assert b"Container components_alpine_1" in logs_as_big_binary


def test_docker_compose_down_services():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_with_container_names.yml"
        ],
        compose_compatibility=True,
        compose_project_name="test_docker_compose_down_services",
    )

    docker.compose.up(["busybox", "alpine"], detach=True)
    assert len(docker.compose.ps()) == 2

    output_of_down = docker.compose.down(services=["busybox"])
    assert output_of_down is None
    assert len(docker.compose.ps()) == 1
    active_container = docker.compose.ps()[0]
    assert (
        active_container.name == "alpine"
    ), f"actual container name: {active_container.name}"

    output_of_down = docker.compose.down(services=["alpine"])
    assert output_of_down is None
    assert docker.compose.ps() == []


def test_docker_compose_down_no_services():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_with_container_names.yml"
        ],
        compose_compatibility=True,
        compose_project_name="test_docker_compose_down_no_services",
    )
    docker.compose.up(["busybox", "alpine"], detach=True)
    initial_containers = docker.compose.ps()
    assert len(initial_containers) == 2

    output_of_down = docker.compose.down(services=[])
    assert output_of_down is None
    final_containers = docker.compose.ps()
    assert final_containers == initial_containers

    output_of_down = docker.compose.down()
    assert output_of_down is None
    assert docker.compose.ps() == []


@patch("python_on_whales.components.compose.cli_wrapper.run")
def test_docker_compose_cli_down_all_services(run_mock: Mock):
    docker.compose.down()
    run_mock.assert_called_once_with(
        docker.client_config.docker_compose_cmd + ["down"],
        capture_stderr=False,
        capture_stdout=False,
    )


@patch("python_on_whales.components.compose.cli_wrapper.run")
def test_docker_compose_cli_down_multiple_services(run_mock: Mock):
    test_services = ["test_a", "test_b"]
    docker.compose.down(services=test_services)
    run_mock.assert_called_once_with(
        docker.client_config.docker_compose_cmd + ["down"] + test_services,
        capture_stderr=False,
        capture_stdout=False,
    )


@patch("python_on_whales.components.compose.cli_wrapper.run")
def test_docker_compose_cli_down_single_service(run_mock: Mock):
    test_service = "test_a"
    docker.compose.down(services=test_service)
    run_mock.assert_called_once_with(
        docker.client_config.docker_compose_cmd + ["down"] + [test_service],
        capture_stderr=False,
        capture_stdout=False,
    )


@patch("python_on_whales.components.compose.cli_wrapper.run")
def test_docker_compose_cli_down_services_no_op(run_mock: Mock):
    docker.compose.down(services=[])
    run_mock.assert_not_called()


def test_no_containers():
    assert docker.compose.ps() == []


def test_docker_compose_up_detach_down():
    docker.compose.up(["my_service", "busybox", "alpine"], detach=True)
    docker.compose.down(timeout=1)


def test_docker_compose_up_detach_down_with_scales():
    docker.compose.up(
        ["my_service", "busybox", "alpine"],
        detach=True,
        scales={"busybox": 2, "alpine": 3},
    )
    assert len(docker.compose.ps()) == 6

    docker.compose.up(
        ["my_service", "busybox", "alpine"],
        detach=True,
        scales={"busybox": 2, "alpine": 5},
    )
    assert len(docker.compose.ps()) == 8

    docker.compose.down(timeout=1)


def test_docker_compose_pause_unpause():
    docker.compose.up(["my_service", "busybox", "alpine"], detach=True)
    docker.compose.pause()
    for container in docker.compose.ps():
        assert container.state.paused

    docker.compose.unpause()
    for container in docker.compose.ps():
        assert not container.state.paused

    docker.compose.pause(["my_service", "busybox"])

    assert docker.container.inspect("components_my_service_1").state.paused
    assert docker.container.inspect("components_busybox_1").state.paused

    docker.compose.down(timeout=1)


def test_docker_compose_create_down():
    create_result = docker.compose.create(pull="missing")
    assert create_result is None
    docker.compose.down()


def test_docker_compose_create_stream_down():
    docker.compose.down()
    logs = list(
        docker.compose.create(["my_service", "busybox", "alpine"], stream_logs=True)
    )
    assert len(logs) >= 2
    full_logs_as_binary = b"".join(log for _, log in logs)
    assert b"Creating" in full_logs_as_binary
    assert b"components_busybox_1" in full_logs_as_binary
    docker.compose.down()


def test_docker_compose_config():
    compose_config = docker.compose.config()
    assert compose_config.services["alpine"].image == "alpine:latest"

    compose_config = docker.compose.config(return_json=True)
    assert compose_config["services"]["alpine"]["image"] == "alpine:latest"


def test_docker_compose_create_extra_options_down():
    docker.compose.create(build=True, force_recreate=True)
    docker.compose.create(build=True, force_recreate=True)
    docker.compose.create(no_build=True, no_recreate=True)
    docker.compose.down()


def test_docker_compose_up_detach_down_extra_options():
    docker.compose.up(["my_service", "busybox", "alpine"], detach=True)
    docker.compose.down(remove_orphans=True, remove_images="all", timeout=3)


def test_docker_compose_up_build():
    docker.compose.up(["my_service", "busybox", "alpine"], build=True, detach=True)
    with docker.image.inspect("some_random_image"):
        docker.compose.down()


def test_docker_compose_up_stream():
    logs = list(
        docker.compose.up(
            ["my_service", "busybox", "alpine"],
            build=True,
            stream_logs=True,
            detach=True,
            recreate=True,
        )
    )
    assert len(logs) >= 2
    full_logs_as_binary = b"".join(log for _, log in logs)
    assert b"components_alpine_1" in full_logs_as_binary
    assert b"components_my_service_1" in full_logs_as_binary
    assert b"components_busybox_1" in full_logs_as_binary
    docker.compose.down()


def test_docker_compose_up_stop_rm():
    docker.compose.up(["my_service", "busybox", "alpine"], build=True, detach=True)
    docker.compose.stop(timeout=timedelta(seconds=3))
    docker.compose.rm(volumes=True)


def test_docker_compose_stop_stream():
    docker.compose.up(["my_service", "busybox", "alpine"], detach=True)
    logs = list(docker.compose.stop(stream_logs=True))
    assert len(logs) >= 2
    full_logs_as_binary = b"".join(log for _, log in logs)
    assert b"Container components_busybox_1  Stopping" in full_logs_as_binary
    assert b"Container components_busybox_1  Stopped" in full_logs_as_binary


def test_docker_compose_up_rm():
    docker.compose.up(["my_service", "busybox", "alpine"], build=True, detach=True)
    docker.compose.rm(stop=True, volumes=True)


def test_docker_compose_up_down_some_services():
    docker.compose.up(["my_service", "busybox"], detach=True)
    docker.compose.down(timeout=1)


def test_docker_compose_up_pull_never():
    try:
        docker.image.remove("alpine")
    except DockerException:
        pass
    with pytest.raises(DockerException):
        docker.compose.up(["alpine"], pull="never")


def test_docker_compose_up_no_recreate():
    docker.compose.up(["busybox"], detach=True)
    containers = docker.compose.ps()
    container_id = containers[0].id
    docker.compose.up(["busybox"], scales={"busybox": 2}, detach=True, recreate=False)
    container_ids = set(x.id for x in docker.compose.ps())
    assert container_id in container_ids
    docker.compose.down(timeout=1)


def test_docker_compose_ps():
    docker.compose.up(["my_service", "busybox"], detach=True)
    containers = docker.compose.ps()
    names = set(x.name for x in containers)
    assert names == {"components_my_service_1", "components_busybox_1"}
    containers = docker.compose.ps(["my_service"])
    names = set(x.name for x in containers)
    assert names == {"components_my_service_1"}
    docker.compose.down()


def test_docker_compose_start():
    docker.compose.create(["busybox"])
    assert not docker.compose.ps(all=True)[0].state.running
    assert docker.compose.ps() == []
    docker.compose.start(["busybox"])
    assert docker.compose.ps()[0].state.running
    docker.compose.down(timeout=1)


def test_docker_compose_start_stream():
    docker.compose.create(["busybox"])
    assert not docker.compose.ps(all=True)[0].state.running
    assert docker.compose.ps() == []
    logs = list(docker.compose.start(["busybox"], stream_logs=True))
    assert len(logs) >= 2
    full_logs_as_binary = b"".join(log for _, log in logs)
    assert b"Container components_busybox_1  Starting" in full_logs_as_binary
    assert b"Container components_busybox_1  Started" in full_logs_as_binary
    assert docker.compose.ps()[0].state.running
    docker.compose.down(timeout=1)


def test_docker_compose_restart():
    docker.compose.up(["my_service"], detach=True)
    time.sleep(2)

    for container in docker.compose.ps():
        assert (datetime.now(pytz.utc) - container.state.started_at) > timedelta(
            seconds=2
        )

    docker.compose.restart(timeout=1)

    for container in docker.compose.ps():
        assert (datetime.now(pytz.utc) - container.state.started_at) < timedelta(
            seconds=2
        )

    docker.compose.down()


def test_docker_compose_restart_empty_list_of_services():
    docker.compose.up(["my_service"], detach=True)
    time.sleep(2)

    for container in docker.compose.ps():
        assert (datetime.now(pytz.utc) - container.state.started_at) > timedelta(
            seconds=2
        )

    docker.compose.restart([], timeout=1)

    for container in docker.compose.ps():
        assert (datetime.now(pytz.utc) - container.state.started_at) > timedelta(
            seconds=2
        )

    docker.compose.down()


def test_docker_compose_kill():
    docker.compose.up(["my_service", "busybox"], detach=True)

    for container in docker.compose.ps():
        assert container.state.running

    docker.compose.kill("busybox", signal=9)

    assert not docker.container.inspect("components_busybox_1").state.running

    docker.compose.down()


def test_docker_compose_pull():
    try:
        docker.image.remove("busybox")
    except NoSuchImage:
        pass
    try:
        docker.image.remove("alpine")
    except NoSuchImage:
        pass
    docker.compose.pull("busybox")
    docker.compose.pull(["busybox", "alpine"])
    docker.image.inspect(["busybox", "alpine"])

    # pull with quiet should work too
    docker.compose.pull(["busybox", "alpine"], quiet=True)


def test_docker_compose_pull_stream():
    try:
        docker.image.remove("busybox")
    except NoSuchImage:
        pass
    logs = list(docker.compose.pull("busybox", stream_logs=True))
    assert len(logs) >= 3
    logs_as_big_binary = b""
    for log_type, log_value in logs:
        assert log_type in ("stdout", "stderr")
        logs_as_big_binary += log_value
    assert b"busybox Pulled" in logs_as_big_binary
    assert b"Pull complete" in logs_as_big_binary


def test_docker_compose_pull_ignore_pull_failures():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_non_existent_image.yml"
        ]
    )
    try:
        docker.image.remove("ghost")
    except NoSuchImage:
        pass
    docker.compose.pull(["ghost"], ignore_pull_failures=True)


def test_docker_compose_pull_include_deps():
    try:
        docker.image.remove("alpine")
    except NoSuchImage:
        pass
    docker.compose.pull(["busybox-2-electric-boogaloo"], include_deps=True)
    docker.image.inspect(["alpine"])


def test_docker_compose_up_abort_on_container_exit():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_ends_quickly.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up("alpine", abort_on_container_exit=True)
    for container in docker.compose.ps():
        assert not container.state.running
    docker.compose.down()


def test_docker_compose_up_no_attach_services(capfd):
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/compose_logs.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(no_attach_services=["my_service"])

    container_names = [x.name for x in docker.compose.ps()]
    stdout, _ = capfd.readouterr()
    # Checking if we only attach to my_other_service
    expected_output = "Attaching to my_other_service_1, my_other_service_2\n"
    assert expected_output in stdout

    # Checking if the my_service is spun up even if it's not attached
    for name in container_names:
        if "my_service" in name:
            break
    else:
        raise AssertionError("my_service is not spun up as expected")
    docker.compose.down()


def test_passing_env_files(tmp_path: Path):
    compose_env_file = tmp_path / "dodo.env"
    compose_env_file.write_text("SOME_VARIABLE_TO_INSERT=hello\n")
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_ends_quickly.yml"
        ],
        compose_env_file=compose_env_file,
        compose_compatibility=True,
    )
    output = docker.compose.config()

    assert output.services["alpine"].environment["SOME_VARIABLE"] == "hello"


def test_project_directory_env_files(tmp_path: Path):
    makedirs(tmp_path / "some/path")
    makedirs(tmp_path / "some/other/path")
    project_env_file_one = tmp_path / "some/path/one.env"
    project_env_file_two = tmp_path / "some/other/path/two.env"
    project_env_file_one.write_text("TEST=one\n")
    project_env_file_two.write_text("TEST=two\n")
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_project_directory.yml"
        ],
        compose_project_directory=tmp_path,
        compose_compatibility=True,
    )
    output = docker.compose.config()

    assert output.services["alpine_one"].environment["TEST"] == "one"
    assert output.services["alpine_two"].environment["TEST"] == "two"


def test_entrypoint_loaded_in_config():
    assert docker.compose.config().services["dodo"].entrypoint == ["/bin/sh"]


def test_config_complexe_compose():
    """Checking that the pydantic model does its job"""
    compose_file = (
        PROJECT_ROOT / "tests/python_on_whales/components/complex-compose.yml"
    )
    docker = DockerClient(compose_files=[compose_file], compose_compatibility=True)
    config = docker.compose.config()

    # Test my_service
    assert config.services["my_service"].build.context == (
        PROJECT_ROOT / "tests/python_on_whales/components/my_service_build"
    )
    assert config.services["my_service"].image == "some_random_image"
    assert config.services["my_service"].command == [
        "ping",
        "-c",
        "2",
        "www.google.com",
    ]
    assert config.services["my_service"].hostname == "my_service_hostname"

    assert config.services["my_service"].ports[0].published == 5000
    assert config.services["my_service"].ports[0].target == 5000

    assert config.services["my_service"].volumes[0].source == "/tmp"
    assert config.services["my_service"].volumes[0].target == "/tmp"
    assert config.services["my_service"].volumes[1].source == "dodo"
    assert config.services["my_service"].volumes[1].target == "/dodo"

    assert config.services["my_service"].environment == {"DATADOG_HOST": "something"}
    # Test networks for my_service (Docker Compose normalizes list to dict)
    assert isinstance(config.services["my_service"].networks, dict)
    assert "some-network" in config.services["my_service"].networks
    assert "other-network" in config.services["my_service"].networks
    assert config.services["my_service"].networks["some-network"] is None
    assert config.services["my_service"].networks["other-network"] is None

    assert config.services["my_service"].deploy.placement.constraints == [
        "node.labels.hello-world == yes"
    ]
    assert config.services["my_service"].deploy.resources.limits.cpus == 2
    assert config.services["my_service"].deploy.resources.limits.memory == 41943040

    assert config.services["my_service"].deploy.resources.reservations.cpus == 1
    assert (
        config.services["my_service"].deploy.resources.reservations.memory == 20971520
    )

    assert config.services["my_service"].deploy.replicas == 4

    # Test network_service with complex network configurations
    assert config.services["network_service"].image == "some_random_image"
    assert config.services["network_service"].command == [
        "ping",
        "-c",
        "2",
        "www.google.com",
    ]
    assert config.services["network_service"].hostname == "network_service_hostname"

    # Test network configurations for network_service
    app_net_1_config = config.services["network_service"].networks["app_net_1"]
    assert app_net_1_config.aliases == ["app-1-service", "app-1-server"]
    assert app_net_1_config.ipv4_address == "172.16.238.10"
    assert app_net_1_config.ipv6_address == "2001:3984:3989::10"
    assert app_net_1_config.priority == 1000

    app_net_2_config = config.services["network_service"].networks["app_net_2"]
    assert app_net_2_config.aliases == ["app-2-service"]
    assert app_net_2_config.driver_opts == {
        "foo": "bar",
        "baz": "1",
    }  # Docker normalizes to strings
    assert app_net_2_config.gw_priority == 1

    app_net_3_config = config.services["network_service"].networks["app_net_3"]
    assert app_net_3_config.link_local_ips == ["169.254.22.11", "169.254.22.13"]
    assert app_net_3_config.mac_address == "02:42:ac:11:00:02"
    assert app_net_3_config.priority == 100

    app_net_4_config = config.services["network_service"].networks["app_net_4"]
    assert app_net_4_config is None

    app_net_5_config = config.services["network_service"].networks["app_net_5"]
    assert app_net_5_config is None

    # Test network definitions
    assert config.networks["some-network"].driver == "bridge"
    assert config.networks["some-network"].attachable
    assert config.networks["some-network"].labels["type"] == "frontend"

    assert config.networks["other-network"].internal
    assert config.networks["app_net_1"].ipam["config"][0]["subnet"] == "172.16.238.0/24"
    assert config.networks["app_net_3"].enable_ipv6

    assert not config.volumes["dodo"].external


def test_compose_down_networks():
    compose_file = (
        PROJECT_ROOT / "tests/python_on_whales/components/complex-compose.yml"
    )
    docker = DockerClient(compose_files=[compose_file], compose_compatibility=True)

    # Start services to create networks
    docker.compose.up(
        ["my_service", "network_service"],
        detach=True,
        scales=dict(my_service=1),
        build=True,
    )

    # Check that networks are created
    networks = docker.network.list()
    network_names = [network.name for network in networks]
    assert "components_some-network" in network_names
    assert "components_other-network" in network_names
    assert "components_app_net_1" in network_names
    assert "components_app_net_2" in network_names
    assert "components_app_net_3" in network_names
    assert "components_app_net_4" in network_names
    assert "components_app_net_5" in network_names

    # Stop services - Docker Compose automatically removes unused networks
    docker.compose.down()

    # Networks should be removed when no containers are using them (normal Docker Compose behavior)
    networks_after_down = docker.network.list()
    network_names_after = [network.name for network in networks_after_down]

    # Verify the networks have been cleaned up as expected
    assert "components_some-network" not in network_names_after
    assert "components_other-network" not in network_names_after
    assert "components_app_net_1" not in network_names_after


def test_compose_down_volumes():
    compose_file = (
        PROJECT_ROOT / "tests/python_on_whales/components/complex-compose.yml"
    )
    docker = DockerClient(compose_files=[compose_file], compose_compatibility=True)
    docker.compose.up(
        ["my_service"], detach=True, scales=dict(my_service=1), build=True
    )
    assert docker.volume.exists("components_dodo")
    docker.compose.down()
    assert docker.volume.exists("components_dodo")
    docker.compose.down(volumes=True)
    assert not docker.volume.exists("components_dodo")


@pytest.mark.parametrize("json_file", get_all_jsons("compose"))
def test_load_json(json_file):
    json_as_txt = json_file.read_text()
    config: ComposeConfig = ComposeConfig(**json.loads(json_as_txt))
    if json_file.name == "0.json":
        assert config.services["traefik"].labels["traefik.enable"] == "true"


def test_service_restart_and_healthcheck():
    config = ComposeConfig(
        services={
            "web": {
                "image": "busybox",
                "restart": "unless-stopped",
                "healthcheck": {
                    "test": ["CMD-SHELL", "exit 0"],
                    "timeout": "10s",
                    "interval": "1m30s",
                    "retries": 3,
                    "start_period": "40s",
                    "start_interval": "5s",
                },
                "deploy": {
                    "restart_policy": {
                        "condition": "on-failure",
                        "delay": "5s",
                        "max_attempts": 3,
                        "window": "2m0s",
                    }
                },
            },
            "no_healthcheck": {"image": "busybox", "healthcheck": {"disable": True}},
            "defaults": {"image": "busybox"},
        }
    )

    web = config.services["web"]
    assert web.restart == "unless-stopped"
    assert web.healthcheck.test == ["CMD-SHELL", "exit 0"]
    assert web.healthcheck.interval == "1m30s"
    assert web.healthcheck.timeout == "10s"
    assert web.healthcheck.retries == 3
    assert web.healthcheck.start_period == "40s"
    assert web.healthcheck.start_interval == "5s"
    assert web.deploy.restart_policy.condition == "on-failure"
    assert web.deploy.restart_policy.delay == "5s"
    assert web.deploy.restart_policy.max_attempts == 3
    assert web.deploy.restart_policy.window == "2m0s"

    assert config.services["no_healthcheck"].healthcheck.disable is True
    assert config.services["defaults"].restart is None
    assert config.services["defaults"].healthcheck is None


def test_compose_run_simple():
    result = docker.compose.run("alpine", ["echo", "dodo"], remove=True, tty=False)
    assert result == "dodo"


def test_compose_run_detach():
    container = docker.compose.run("alpine", ["echo", "dodo"], detach=True, tty=False)

    time.sleep(0.1)
    assert not container.state.running
    assert container.logs() == "dodo\n"


def test_docker_compose_run_labels():
    container = docker.compose.run(
        "alpine",
        ["echo", "dodo"],
        labels={"traefik.enable": "false", "hello": "world"},
        detach=True,
        tty=False,
    )

    time.sleep(0.1)
    print(container.config.labels)
    assert container.config.labels.get("traefik.enable") == "false"
    assert container.config.labels.get("hello") == "world"
    docker.compose.down(timeout=1)


def test_compose_run_entrypoint():
    result = docker.compose.run(
        "dodo",
        ["cmd-is-argument-for-echo"],
        entrypoint="/bin/echo",
        remove=True,
        tty=False,
    )

    assert result == "cmd-is-argument-for-echo"


def test_compose_run_envs():
    result = docker.compose.run(
        "dodo",
        ["-c", "echo $VAR1 $VAR2"],
        envs={"VAR1": "hello", "VAR2": "world"},
        remove=True,
        tty=False,
    )

    assert result == "hello world"


def test_compose_run_volume():
    with tempfile.NamedTemporaryFile() as fst, tempfile.NamedTemporaryFile() as snd:
        fst.write(b"Hello ")
        snd.write(b" Year")
        fst.flush()
        snd.flush()

        result = docker.compose.run(
            "dodo",
            [
                "-c",
                "echo New >> /mounted/fst.txt"
                "&& echo $(cat /mounted/fst.txt)$(cat /mounted/snd.txt)",
            ],
            volumes=[
                (f"{fst.name}", "/mounted/fst.txt"),
                (f"{snd.name}", "/mounted/snd.txt", "ro"),
            ],
            remove=True,
            tty=False,
        )

        assert result == "Hello New Year"


def test_compose_run_volume_with_parameter():
    with tempfile.NamedTemporaryFile() as read_only_file, pytest.raises(
        DockerException,
        match=".*can't create /mounted/read_only_file.txt: Read-only file system.*",
    ):
        docker.compose.run(
            "dodo",
            ["-c", "echo test > /mounted/read_only_file.txt"],
            volumes=[(f"{read_only_file.name}", "/mounted/read_only_file.txt", "ro")],
            remove=True,
            tty=False,
        )


def test_compose_run_service_ports_flag():
    """Test that --service-ports flag is included in the command."""

    with patch("python_on_whales.components.compose.cli_wrapper.run") as mock_run:
        mock_run.return_value = ""
        docker.compose.run(
            "my_service",
            command=["echo", "hello"],
            service_ports=True,
            detach=True,
            tty=False,
        )

        call_args = mock_run.call_args[0][0]
        assert "--service-ports" in call_args


@pytest.mark.parametrize("service_ports", [True, False])
def test_compose_run_service_ports_integration(service_ports):
    """Test that service ports are correctly mapped when using --service-ports."""

    docker_client = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/service_ports.yml"
        ],
        compose_compatibility=True,
    )
    container: Union[
        str,
        python_on_whales.components.container.cli_wrapper.Container,
        Iterable[Tuple[str, bytes]],
    ] = ""
    try:
        container = docker_client.compose.run(
            "web",
            detach=True,
            service_ports=service_ports,
            remove=False,
            tty=False,
        )

        # Verify the container has the port mapping
        port_bindings = container.host_config.port_bindings
        assert port_bindings is not None
        if service_ports:
            assert len(port_bindings["80/tcp"]) == 1
            assert port_bindings["80/tcp"][0].host_port == "8074"

        else:
            assert len(port_bindings) == 0
    finally:
        container.stop()
        container.remove(force=True)


def test_compose_version():
    assert "Docker Compose version v2" in docker.compose.version()


def test_compose_logs_simple_use_case():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/compose_logs.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(detach=True)
    # Wait some seconds to let the container to complete the execution of ping
    # and print the statistics
    time.sleep(15)
    full_output = docker.compose.logs()
    assert "error with my_other_service" in full_output
    assert "--- www.google.com ping statistics ---" in full_output
    docker.compose.down(timeout=1)


def test_compose_logs_stream():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/compose_logs.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(detach=True)
    time.sleep(15)
    logs = docker.compose.logs(stream=True)
    logs = list(logs)
    assert any(["error with my_other_service" in log[1].decode() for log in logs])
    assert any(
        ["--- www.google.com ping statistics ---" in log[1].decode() for log in logs]
    )

    docker.compose.down(timeout=1)


def test_compose_logs_follow():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/compose_logs.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(detach=True)

    signal.signal(signal.SIGALRM, mock_KeyboardInterrupt)
    signal.alarm(15)

    start = datetime.now()
    full_output = ""
    try:
        for output_type, current_output in docker.compose.logs(
            follow=True, stream=True
        ):
            full_output += current_output.decode()
        # interrupt the alarm in case the command ends before the timeout
        signal.alarm(0)
    # catch and ignore the exception when the command is interruped by the timeout
    except KeyboardInterrupt:
        pass

    end = datetime.now()

    # 5 seconds because the command can end before the timeout (set to 15 seconds)...
    # but it is enough to verify that the follow flag was working
    # otherwise the logs command should completed in much less than 5 seconds
    assert (end - start).seconds >= 5

    assert "error with my_other_service" in full_output
    assert "--- www.google.com ping statistics ---" in full_output

    docker.compose.down(timeout=1)


def test_compose_events():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/compose-with-healthcheck.yml"
        ],
        compose_compatibility=True,
    )

    docker.compose.up(["unhealthy_service"], detach=True)

    events_iterator = docker.compose.events(["unhealthy_service"])

    events = []
    for event in events_iterator:
        events.append(event)
        if len(events) >= 3:  # Collect a few events for testing
            break

    assert len(events) >= 3
    for event in events:
        assert isinstance(event, ComposeEvent)
        assert event.service == "unhealthy_service"
        assert event.action is not None
        assert event.time is not None
        assert event.id is not None

    docker.compose.down(timeout=1)


@pytest.mark.parametrize("privileged", [True, False])
def test_compose_execute_no_tty(privileged):
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(["busybox"], detach=True)
    time.sleep(2)
    full_output = docker.compose.execute(
        "busybox", ["echo", "dodo"], tty=False, privileged=privileged
    )
    assert full_output == "dodo"
    docker.compose.down(timeout=1)


# We can't test the TTY flag on execute because we can't have a true tty in pytest
# of course tty still works if python-on-whales is executed outside pytest.


def test_compose_execute_detach():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(["busybox"], detach=True)
    t1 = datetime.now()
    output = docker.compose.execute("busybox", ["sleep", "20"], detach=True, tty=False)
    execution_time = datetime.now() - t1
    assert execution_time.seconds < 20
    assert output is None
    docker.compose.down(timeout=1)


def test_compose_execute_envs():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(["busybox"], detach=True)
    output = docker.compose.execute(
        "busybox",
        ["sh", "-c", "echo $VAR1,$VAR2"],
        envs={"VAR1": "hello", "VAR2": "world"},
        tty=False,
    )
    assert output == "hello,world"
    docker.compose.down(timeout=1)


def test_compose_execute_user():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(["busybox"], detach=True)
    output = docker.compose.execute("busybox", ["whoami"], tty=False, user="sync")
    assert output == "sync"
    docker.compose.down(timeout=1)


def test_compose_execute_workdir():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_compatibility=True,
    )
    docker.compose.up(["busybox"], detach=True)
    assert (
        docker.compose.execute("busybox", ["pwd"], tty=False, workdir="/tmp") == "/tmp"
    )
    assert (
        docker.compose.execute("busybox", ["pwd"], tty=False, workdir="/proc")
        == "/proc"
    )
    docker.compose.down(timeout=1)


def test_compose_single_profile():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_profiles=["my_test_profile"],
        compose_compatibility=True,
    )
    docker.compose.up(detach=True)

    container_names = [x.name for x in docker.compose.ps()]
    assert "components_profile_test_service_1" in container_names

    docker.compose.down(timeout=1)


def test_compose_multiple_profiles():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml"
        ],
        compose_profiles=["my_test_profile", "my_test_profile2"],
        compose_compatibility=True,
    )
    docker.compose.up(detach=True)

    container_names = [x.name for x in docker.compose.ps()]
    assert "components_profile_test_service_1" in container_names
    assert "components_second_profile_test_service_1" in container_names

    docker.compose.down(timeout=1)


def test_compose_anon_volumes_recreate_not_enabled():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/compose_anon_volumes.yml"
        ],
    )
    docker.compose.up(detach=True)

    volume_name_before_recreate = docker.compose.ps()[0].mounts[0].name

    docker.compose.up(detach=True, force_recreate=True)
    volumes_name_after_recreate = docker.compose.ps()[0].mounts[0].name

    assert volume_name_before_recreate == volumes_name_after_recreate

    docker.compose.down(timeout=1)


def test_compose_anon_volumes_recreate_enabled():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT / "tests/python_on_whales/components/compose_anon_volumes.yml"
        ],
    )
    docker.compose.up(detach=True)

    volume_name_before_recreate = docker.compose.ps()[0].mounts[0].name

    docker.compose.up(detach=True, force_recreate=True, renew_anon_volumes=True)
    volumes_name_after_recreate = docker.compose.ps()[0].mounts[0].name

    assert volume_name_before_recreate != volumes_name_after_recreate

    docker.compose.down(timeout=1)


def test_compose_port():
    d = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_non_existent_image.yml"
        ]
    )
    service = "busybox"
    d.compose.up(services=[service], detach=True)

    expected_tcp_host, expected_tcp_port, expected_udp_host, expected_udp_port = (
        None,
        None,
        None,
        None,
    )
    container = next(filter(lambda x: service in x.name, d.compose.ps()))
    tcp_cfg = container.network_settings.ports["3000/tcp"][0]
    expected_tcp_host, expected_tcp_port = tcp_cfg["HostIp"], int(tcp_cfg["HostPort"])
    udp_cfg = container.network_settings.ports["4000/udp"][0]
    expected_udp_host, expected_udp_port = udp_cfg["HostIp"], int(udp_cfg["HostPort"])

    tcp_host, tcp_port = d.compose.port(service, "3000", protocol="tcp")
    assert expected_tcp_host == tcp_host
    assert expected_tcp_port == tcp_port

    udp_host, udp_port = d.compose.port(service, "4000", protocol="udp")
    assert expected_udp_host == udp_host
    assert expected_udp_port == udp_port

    with pytest.raises(DockerException) as err:
        d.compose.port(service, "4000", protocol="tcp")
    assert "no port 4000/tcp for container components-busybox-1" in str(err)

    with pytest.raises(DockerException) as err:
        d.compose.port(service, "1111")
    assert "no port 1111/tcp for container components-busybox-1" in str(err)

    with pytest.raises(ValueError) as err:
        d.compose.port("", "123")
    assert "Service cannot be empty" in str(err)

    with pytest.raises(ValueError) as err:
        d.compose.port(service, "")
    assert "Private port cannot be empty" in str(err)

    d.compose.down(timeout=1)


def test_compose_ls_project_multiple_statuses():
    d = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_ends_quickly.yml",
            PROJECT_ROOT / "tests/python_on_whales/components/dummy_compose.yml",
        ],
        compose_compatibility=True,
        compose_project_name="test_compose_ls",
    )
    d.compose.up(["alpine", "dodo"], detach=True)
    time.sleep(2)

    projects = d.compose.ls(all=True)
    project = [
        proj
        for proj in projects
        if proj.name == d.compose.client_config.compose_project_name
    ][0]

    assert project.running == 1
    assert project.exited == 1
    assert project.paused == 0
    if project.config_files:
        assert sorted(project.config_files) == sorted(d.client_config.compose_files)

    d.compose.down(timeout=1)


def check_number_of_running_containers(
    docker_client, expected, countable_container_ids
):
    """
    Check that we have the expected number of running containers out of the specified ones,
    Running containers that do not have their id in the list won't be counted.
    :param docker_client: docker client to use
    :param expected: the number of expected running containers
    :param countable_container_ids: a list of container ids
    :return: None
    """
    containers = docker_client.ps()
    container_ids = {container.id for container in containers}
    assert len(set(countable_container_ids).intersection(container_ids)) == expected


def test_docker_compose_up_remove_orphans():
    compose_file = tempfile.mktemp(
        prefix="test_docker_compose_up_remove_orphans_", suffix=".yml"
    )
    compose_file = Path(compose_file)
    docker = DockerClient(
        compose_files=[compose_file],
        compose_compatibility=True,
    )
    base_cfg = """version: "3.7"
services:
  busybox1:
    image: busybox:latest
    command: sleep infinity
"""
    service_to_remove = """  busybox2:
    image: busybox:latest
    command: sleep infinity
"""

    # writing the docker compose file with 2 services configured
    compose_file.write_text(base_cfg + service_to_remove)

    docker.compose.up(detach=True)
    compose_containers = docker.compose.ps()
    assert len(compose_containers) == 2
    compose_container_ids = {container.id for container in compose_containers}

    # updating the docker compose file to have only 1 service configured
    compose_file.write_text(base_cfg)

    docker.compose.up(detach=True)
    # both containers running
    check_number_of_running_containers(docker, 2, compose_container_ids)

    # calling with remove_orphans flag
    docker.compose.up(detach=True, remove_orphans=True)
    # orphan container (of the removed service) was stopped
    check_number_of_running_containers(docker, 1, compose_container_ids)

    docker.compose.down(timeout=1)
    check_number_of_running_containers(docker, 0, compose_container_ids)
    remove(compose_file)


def test_docker_compose_run_build():
    docker.compose.run("my_service", build=True, detach=True, tty=False)
    docker.compose.stop()
    docker.compose.rm()
    assert (
        docker.compose.config(return_json=True)["services"]["my_service"]["image"]
        == docker.image.list("some_random_image")[0].repo_tags[0].split(":latest")[0]
    )
    docker.image.remove("some_random_image", force=True)


def test_build_args():
    compose_file = (
        PROJECT_ROOT / "tests/python_on_whales/components/test-build-args.yml"
    )
    docker = DockerClient(compose_files=[compose_file])
    config = docker.compose.config()

    assert (
        config.services["my_service"].build.context
        == (compose_file.parent / "my_service_build").absolute()
    )
    assert config.services["my_service"].build.dockerfile == Path(
        "docker/somefile.dockerfile"
    )
    assert config.services["my_service"].build.args == {
        "python_version": "3.78",
        "python_version_1": "3.78",
    }
    assert config.services["my_service"].build.labels == {
        "com.example.description": "Accounting webapp",
        "com.example.department": "Finance",
    }
    assert config.services["my_service"].image == "some_random_image"
    assert config.services["my_service"].command == [
        "ping",
        "-c",
        "7",
        "www.google.com",
    ]

    assert config.services["my_service"].ports[0].published == 5000
    assert config.services["my_service"].ports[0].target == 5000

    assert config.services["my_service"].volumes[0].source == "/tmp"
    assert config.services["my_service"].volumes[0].target == "/tmp"
    assert config.services["my_service"].volumes[1].source == "dodo"
    assert config.services["my_service"].volumes[1].target == "/dodo"

    assert config.services["my_service"].environment == {"DATADOG_HOST": "something"}


@patch("python_on_whales.components.compose.cli_wrapper.run")
def test_compose_publish_cli_basic(run_mock: Mock):
    test_application = "repo/app:tag"
    docker.compose.publish(test_application)
    run_mock.assert_called_once_with(
        docker.client_config.docker_compose_cmd
        + [
            "publish",
            test_application,
        ],
        capture_stderr=False,
        capture_stdout=False,
    )


@patch("python_on_whales.components.compose.cli_wrapper.run")
def test_compose_publish_cli_all_flags(run_mock: Mock):
    docker.compose.publish(
        repository="repo/image:tag",
        oci_version="1.1.0",
        resolve_image_digests=True,
        with_env=True,
        allow_publishing_sensitive_data=True,
    )

    run_mock.assert_called_once_with(
        docker.client_config.docker_compose_cmd
        + [
            "publish",
            "--oci-version",
            "1.1.0",
            "--resolve-image-digests",
            "--with-env",
            "--yes",
            "repo/image:tag",
        ],
        capture_stderr=False,
        capture_stdout=False,
    )


def test_docker_compose_publish():
    docker = DockerClient(
        compose_files=[
            PROJECT_ROOT
            / "tests/python_on_whales/components/dummy_compose_with_container_names.yml"
        ],
        compose_compatibility=True,
    )

    with docker.run(
        "registry:3",
        remove=True,
        privileged=False,
        publish=[(5000, 5000)],
        detach=True,
        name="test_registry_container",
    ):
        docker.compose.publish(
            "localhost:5000/repo/app:tag",
            with_env=True,
            allow_publishing_sensitive_data=True,
        )

        app_client = DockerClient(compose_files=["oci://localhost:5000/repo/app:tag"])
        app_client.compose.pull()
        app_client.compose.up(detach=True)
        app_client.compose.rm(stop=True)


COMPOSE_WD_FIXTURE_DIR = (
    PROJECT_ROOT / "tests/python_on_whales/components/build_with_dependencies_test"
)
WD_DB_IMAGE = "withdeps_db"
WD_APP_IMAGE = "withdeps_app"


@pytestmark
def test_compose_build_with_dependencies(tmp_path: Path):
    """
    This test demonstrates that the python-on-whales `compose.build` wrapper
    correctly passes through `--with-dependencies` to `docker compose`.

    It uses a tiny compose project with:
      - `db` service (image: withdeps_db)
      - `app` service (image: withdeps_app, depends_on: db)

    We check that:
      1. Building only `app` does NOT build `db`.
      2. Building `app` WITH dependencies builds BOTH `app` and `db`.
    """

    # Copy the small compose project into a temp directory so the project name
    # is stable & isolated per test run.
    project_dir = tmp_path / "compose-project"
    project_dir.mkdir()

    shutil.copytree(COMPOSE_WD_FIXTURE_DIR, project_dir, dirs_exist_ok=True)
    compose_file = project_dir / "compose.yaml"

    # Create a dedicated client for this compose project
    client = DockerClient(
        compose_files=[str(compose_file)],
        compose_project_name="withdeps-test",
        compose_project_directory=str(project_dir),
    )

    # Make sure we start from a clean slate re: images
    for tag in (WD_DB_IMAGE, WD_APP_IMAGE):
        if docker.image.exists(tag):
            docker.image.remove(tag, force=True, prune=True)
        assert not docker.image.exists(tag), f"image {tag} should have been removed"

    # Build only the app service (no dependencies)
    client.compose.build(services=["app"])

    assert docker.image.exists(WD_APP_IMAGE), "app image should have been built"
    assert not docker.image.exists(WD_DB_IMAGE), (
        "db image should NOT have been built when building only 'app' "
        "without --with-dependencies"
    )

    # Clean up app image before the second build to make assertions clearer
    docker.image.remove(WD_APP_IMAGE, force=True, prune=True)
    assert not docker.image.exists(WD_APP_IMAGE)

    # Build app *with* dependencies
    client.compose.build(services=["app"], with_dependencies=True)

    assert docker.image.exists(
        WD_APP_IMAGE
    ), "app image should have been built with dependencies"
    assert docker.image.exists(
        WD_DB_IMAGE
    ), "db image should have been built as a dependency"

    # just in case leave it all clean
    docker.image.remove([WD_APP_IMAGE, WD_DB_IMAGE], force=True, prune=True)
