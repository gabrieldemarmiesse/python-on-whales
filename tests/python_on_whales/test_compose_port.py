from unittest.mock import patch

import pytest

from python_on_whales.client_config import ClientConfig
from python_on_whales.components.compose.cli_wrapper import ComposeCLI


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("0.0.0.0:8080", ("0.0.0.0", 8080)),
        ("127.0.0.1:8080", ("127.0.0.1", 8080)),
        ("example.local:8080", ("example.local", 8080)),
        ("[::]:8080", ("::", 8080)),
        ("[::1]:8080", ("::1", 8080)),
        ("[2001:db8::1]:8080", ("2001:db8::1", 8080)),
        ("[fe80::a%eth0]:8080", ("fe80::a%eth0", 8080)),
        (":::8080", ("::", 8080)),
        ("2001:db8::1:8080", ("2001:db8::1", 8080)),
        (":0", (None, None)),
    ],
)
def test_compose_port_output(output, expected):
    with patch(
        "python_on_whales.client_config.shutil.which", return_value="/usr/bin/docker"
    ):
        with patch(
            "python_on_whales.components.compose.cli_wrapper.run", return_value=output
        ):
            assert ComposeCLI(ClientConfig()).port("web", 80) == expected
