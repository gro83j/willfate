import os
import socket
from types import SimpleNamespace

import pytest
from test_agent_orchestration_runtime import load_server_module


def test_second_server_cannot_silently_reuse_or_change_requested_port():
    server=load_server_module()
    first=server.create_server('127.0.0.1',0,SimpleNamespace())
    second=None
    try:
        with pytest.raises((OSError,RuntimeError)):
            second=server.create_server('127.0.0.1',first.server_address[1],SimpleNamespace())
    finally:
        if second: second.server_close()
        first.server_close()


@pytest.mark.skipif(os.name!='nt',reason='Windows socket exclusivity')
def test_windows_backend_uses_exclusive_address_binding():
    server=load_server_module()
    httpd=server.create_server('127.0.0.1',0,SimpleNamespace())
    try:
        assert httpd.socket.getsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE)==1
        assert not httpd.allow_reuse_address
    finally:
        httpd.server_close()


def test_backend_factory_is_not_called_when_requested_port_is_occupied():
    server=load_server_module()
    first=server.create_server('127.0.0.1',0,SimpleNamespace())
    calls=[]
    try:
        with pytest.raises((OSError,RuntimeError)):
            server.create_backend_server('127.0.0.1',first.server_address[1],lambda:calls.append(True))
        assert not calls
    finally:
        first.server_close()
