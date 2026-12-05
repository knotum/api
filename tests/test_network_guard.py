"""DP-1: outside the contract run no test reaches the internet, the tailnet or a cloud metadata address."""

import socket

import pytest

from tests.network_guard import stays_local


@pytest.mark.parametrize(
    ("address", "local"),
    [
        (("127.0.0.1", 5432), True),
        (("172.17.0.2", 5432), True),
        (("169.254.169.254", 80), False),
        (("100.64.0.1", 443), False),
        (("93.184.215.14", 443), False),
        (("my.sevdesk.de", 443), False),
    ],
    ids=["loopback", "docker-bridge", "cloud-metadata", "tailnet", "internet", "host-name"],
)
def test_the_tests_socket_guard_lets_only_local_addresses_through(address: tuple, local: bool):
    assert stays_local(address) is local


def test_the_tests_socket_guard_is_installed():
    assert socket.socket.connect.__name__ == "wrapper"
    assert socket.socket.connect_ex.__name__ == "wrapper"
