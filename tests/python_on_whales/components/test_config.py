from pathlib import Path
from types import MappingProxyType

import pytest

from python_on_whales import DockerClient
from python_on_whales.client_config import ClientConfig
from python_on_whales.components.config.cli_wrapper import Config


@pytest.mark.usefixtures("swarm_mode")
def test_list_configs(docker_client: DockerClient):
    assert docker_client.config.list() == []


@pytest.mark.usefixtures("swarm_mode")
def test_create_delete_config(docker_client: DockerClient, tmp_path: Path):
    config_file = tmp_path / "config.conf"
    config_file.write_text("hello world")
    my_conf = docker_client.config.create("my_conf", config_file)
    with my_conf:
        assert my_conf.spec.name == "my_conf"
        assert docker_client.config.list() == [my_conf]
        assert docker_client.config.inspect("my_conf") == my_conf
        repr(docker_client.config.list())


@pytest.mark.usefixtures("swarm_mode")
def test_labels_config(docker_client: DockerClient, tmp_path: Path):
    config_file = tmp_path / "config.conf"
    config_file.write_text("hello world")
    my_conf = docker_client.config.create(
        "my_conf", config_file, labels=dict(dodo="dada")
    )
    with my_conf:
        assert my_conf.spec.name == "my_conf"
        assert docker_client.config.list(filters=dict(label="dodo=dada")) == [my_conf]
        assert docker_client.config.list(filters=dict(label="dodo=dadu")) == []


@pytest.mark.usefixtures("swarm_mode")
def test_remove_empty_config_list(docker_client: DockerClient, tmp_path: Path):
    config_file = tmp_path / "config.conf"
    config_file.write_text("hello world")
    with docker_client.config.create("my_conf", config_file) as my_conf:
        assert docker_client.config.list() == [my_conf]
        docker_client.config.remove([])
        assert docker_client.config.list() == [my_conf]


@pytest.mark.parametrize(
    "make_empty",
    [list, tuple, set, lambda: (x for x in ())],
    ids=["list", "tuple", "set", "generator"],
)
def test_remove_empty_iterable(mocker, make_empty):
    mocker.patch.object(ClientConfig, "_get_docker_path", return_value="docker")
    mock_run = mocker.patch("python_on_whales.components.config.cli_wrapper.run")

    DockerClient().config.remove(make_empty())

    mock_run.assert_not_called()


@pytest.mark.parametrize(
    "make_configs",
    [lambda: ("cfg1", "cfg2"), lambda: (x for x in ("cfg1", "cfg2"))],
    ids=["tuple", "generator"],
)
def test_remove_iterable_inputs(mocker, make_configs):
    mocker.patch.object(ClientConfig, "_get_docker_path", return_value="docker")
    mock_run = mocker.patch("python_on_whales.components.config.cli_wrapper.run")

    DockerClient().config.remove(make_configs())

    mock_run.assert_called_once()
    assert [str(arg) for arg in mock_run.call_args.args[0]] == [
        "docker",
        "config",
        "rm",
        "cfg1",
        "cfg2",
    ]


@pytest.mark.parametrize(
    "make_refs",
    [lambda: ("cfg1", "cfg2"), lambda: (x for x in ("cfg1", "cfg2"))],
    ids=["tuple", "generator"],
)
def test_inspect_iterable_inputs(mocker, make_refs):
    mocker.patch.object(ClientConfig, "_get_docker_path", return_value="docker")
    mocker.patch.object(
        Config,
        "_fetch_inspect_result_json",
        side_effect=lambda self, ref: {"ID": f"id-{ref}"},
        autospec=True,
    )

    configs = DockerClient().config.inspect(make_refs())

    assert [c.id for c in configs] == ["id-cfg1", "id-cfg2"]


def test_create_and_list_mapping_inputs(mocker, tmp_path: Path):
    mocker.patch.object(ClientConfig, "_get_docker_path", return_value="docker")
    mock_run = mocker.patch(
        "python_on_whales.components.config.cli_wrapper.run",
        side_effect=["cfg-id", "cfg-id\n"],
    )
    config_file = tmp_path / "config.conf"
    config_file.write_text("hello world")
    client = DockerClient()

    created = client.config.create(
        "my_conf", config_file, labels=MappingProxyType({"env": "prod"})
    )
    listed = client.config.list(filters=MappingProxyType({"label": "env=prod"}))

    assert created.id == "cfg-id"
    assert listed == [created]
    assert [str(arg) for arg in mock_run.call_args_list[0].args[0]] == [
        "docker",
        "config",
        "create",
        "--label",
        "env=prod",
        "my_conf",
        str(config_file),
    ]
    assert [str(arg) for arg in mock_run.call_args_list[1].args[0]] == [
        "docker",
        "config",
        "list",
        "--quiet",
        "--filter",
        "label=env=prod",
    ]
