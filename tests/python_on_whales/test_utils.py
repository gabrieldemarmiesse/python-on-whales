import json
import subprocess
import sys

import pytest

import python_on_whales.utils
from python_on_whales import DockerClient
from python_on_whales.client_config import ClientConfig
from python_on_whales.exceptions import DockerException
from python_on_whales.utils import (
    ProcessStream,
    format_cpuset,
    stream_stdout_and_stderr,
)


def test_format_cpuset_none():
    assert format_cpuset(None) is None


def test_format_cpuset_list_of_ints():
    assert format_cpuset([0, 2, 3]) == "0,2,3"


def test_format_cpuset_empty_list():
    assert format_cpuset([]) == ""


def test_format_cpuset_string_passthrough():
    # cpuset strings accepted by the CLI must be passed through unmodified so
    # ranges like "0-3" and mixes like "0-3,7" reach docker as-is.
    assert format_cpuset("0-3") == "0-3"
    assert format_cpuset("0,2") == "0,2"
    assert format_cpuset("0-3,7") == "0-3,7"


def test_format_cpuset_generator():
    assert format_cpuset(iter([1, 4])) == "1,4"


def test_environment_variables_propagation(monkeypatch):
    monkeypatch.setenv("SOME_VARIABLE", "dododada")

    stdout = python_on_whales.utils.run(
        ["bash", "-c", "echo $SOME_VARIABLE && echo $OTHER_VARIABLE"],
        capture_stdout=True,
        env={"OTHER_VARIABLE": "dudu"},
    )
    assert stdout == "dododada\ndudu"


def test_stream_stdout_and_stderr_interactive():
    proc = stream_stdout_and_stderr(["cat"], pipe_stdin=True)
    assert isinstance(proc, ProcessStream)
    proc.stdin.write(b"hello world\n")
    proc.stdin.close()
    output = list(proc)
    assert ("stdout", b"hello world\n") in output


def test_stream_stdout_and_stderr_interactive_multiple_lines():
    proc = stream_stdout_and_stderr(["cat"], pipe_stdin=True)
    proc.stdin.write(b"line1\n")
    proc.stdin.write(b"line2\n")
    proc.stdin.close()
    output = list(proc)
    stdout_lines = [line for source, line in output if source == "stdout"]
    assert b"line1\n" in stdout_lines
    assert b"line2\n" in stdout_lines


def test_stream_stdout_and_stderr_non_interactive():
    """Non-interactive mode returns ProcessStream with stdin=None."""
    result = stream_stdout_and_stderr(["echo", "hi"])
    assert isinstance(result, ProcessStream)
    assert result.stdin is None
    output = list(result)
    assert ("stdout", b"hi\n") in output


def _capture_subprocesses(monkeypatch):
    """Wrap python_on_whales.utils.Popen to record spawned Popen handles."""
    procs = []
    real_popen = subprocess.Popen

    def tracking_popen(*args, **kwargs):
        proc = real_popen(*args, **kwargs)
        procs.append(proc)
        return proc

    monkeypatch.setattr(python_on_whales.utils, "Popen", tracking_popen)
    return procs


def _long_running_python_cmd(line: str = "tick") -> list:
    script = (
        "import time\n"
        "for _ in range(100):\n"
        f"    print({line!r}, flush=True)\n"
        "    time.sleep(0.5)\n"
    )
    return [sys.executable, "-u", "-c", script]


def test_stream_stdout_and_stderr_generator_close_terminates_process(monkeypatch):
    procs = _capture_subprocesses(monkeypatch)
    stream = stream_stdout_and_stderr(_long_running_python_cmd())
    try:
        gen = iter(stream)
        source, line = next(gen)
        assert source == "stdout"
        assert line.strip() == b"tick"
        gen.close()
        assert len(procs) == 1
        assert procs[0].poll() is not None
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait()


def test_stream_stdout_and_stderr_context_manager_and_idempotent_close(monkeypatch):
    procs = _capture_subprocesses(monkeypatch)
    try:
        with stream_stdout_and_stderr(_long_running_python_cmd()) as stream:
            for source, line in stream:
                assert source == "stdout"
                assert line.strip() == b"tick"
                break
        assert len(procs) == 1
        assert procs[0].poll() is not None
        # Repeated close() must be idempotent and raise nothing.
        stream.close()
        stream.close()

        # Closing without ever iterating must also terminate the subprocess.
        with stream_stdout_and_stderr(_long_running_python_cmd()):
            pass
        assert len(procs) == 2
        assert procs[1].poll() is not None
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait()


def test_stream_stdout_and_stderr_nonzero_exit_raises_docker_exception():
    cmd = [
        sys.executable,
        "-c",
        "import sys; sys.stderr.write('boom\\n'); sys.exit(2)",
    ]
    with pytest.raises(DockerException) as exc_info:
        list(stream_stdout_and_stderr(cmd))
    assert exc_info.value.return_code == 2
    assert "boom" in exc_info.value.stderr


def test_compose_events_closes_stream_on_early_break(mocker, monkeypatch):
    procs = _capture_subprocesses(monkeypatch)
    mocker.patch.object(ClientConfig, "_get_docker_path", return_value="docker")
    event_line = json.dumps({"action": "start", "service": "web", "type": "container"})
    real_stream = stream_stdout_and_stderr(_long_running_python_cmd(event_line))
    close_spy = (
        mocker.spy(real_stream, "close") if hasattr(real_stream, "close") else None
    )
    mocker.patch(
        "python_on_whales.components.compose.cli_wrapper.stream_stdout_and_stderr",
        return_value=real_stream,
    )

    try:
        for event in DockerClient().compose.events():
            assert event.service == "web"
            break
        assert close_spy is not None
        assert close_spy.call_count >= 1
        assert len(procs) == 1
        assert procs[0].poll() is not None
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
                p.wait()
