import pytest

from telenot_api import TelenotConfig


def test_default_config():
    config = TelenotConfig(host="127.0.0.1")
    assert config.port == 1234
    assert config.enable_commands is False


@pytest.mark.parametrize("port", [0, 65536])
def test_invalid_port(port):
    with pytest.raises(ValueError):
        TelenotConfig(host="localhost", port=port)
