"""验证真实监听冲突与Linux TIME_WAIT重启边界。"""

import socket
import sys
import pytest
from backend.resources import port_available

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux生产端口语义")


def test_actual_listener_is_rejected():
    """SO_REUSEADDR不能让预检忽略真实监听者。"""
    with socket.socket() as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", 0))
        server.listen()
        assert not port_available(server.getsockname()[1])


def test_closed_service_time_wait_can_restart():
    """服务端主动关闭连接产生TIME_WAIT后，仍应像uvicorn一样可重绑端口。"""
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen()
    client = socket.create_connection(("127.0.0.1", port), timeout=2)
    connection, _ = server.accept()
    connection.close()
    assert client.recv(1) == b""
    client.close()
    server.close()
    assert port_available(port)
