"""Real loopback socket regressions. No application database or provider access."""
import http.client
import socket
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn

from backend.railway_runtime import STAGING_KEEP_ALIVE_SECONDS


async def fixture_app(scope,receive,send):
    while True:
        message=await receive()
        if message['type']=='http.disconnect':return
        if not message.get('more_body',False):break
    await send({'type':'http.response.start','status':200,'headers':[(b'content-length',b'2')]})
    await send({'type':'http.response.body','body':b'OK'})


@contextmanager
def server(keepalive,protocol):
    listener=socket.socket();listener.bind(('127.0.0.1',0))
    port=listener.getsockname()[1]
    instance=uvicorn.Server(uvicorn.Config(fixture_app,lifespan='off',http=protocol,
        limit_concurrency=8,timeout_keep_alive=keepalive,timeout_graceful_shutdown=1,
        access_log=False,log_level='critical'))
    thread=threading.Thread(target=instance.run,kwargs={'sockets':[listener]},daemon=True);thread.start()
    deadline=time.monotonic()+5
    while not instance.started and thread.is_alive() and time.monotonic()<deadline:time.sleep(.01)
    assert instance.started
    connections=[]
    try:yield port,connections
    finally:
        for c in connections:c.close()
        instance.should_exit=True;thread.join(4);listener.close()
        assert not thread.is_alive()


def request(port,connections):
    c=http.client.HTTPConnection('127.0.0.1',port,timeout=2);connections.append(c)
    c.request('GET','/health');r=c.getresponse();r.read();return r.status


@pytest.mark.parametrize('keepalive,expected',[(5,503),(STAGING_KEEP_ALIVE_SECONDS,200)])
@pytest.mark.parametrize('protocol',['h11','httptools'])
def test_idle_connections_exhaust_legacy_budget_but_expire_with_short_keepalive(keepalive,expected,protocol):
    with server(keepalive,protocol) as (port,connections):
        for _ in range(7):assert request(port,connections)==200
        time.sleep(1.25)
        assert request(port,connections)==expected


@pytest.mark.parametrize('protocol',['h11','httptools'])
def test_short_keepalive_preserves_backpressure_for_active_uploads(protocol):
    with server(STAGING_KEEP_ALIVE_SECONDS,protocol) as (port,connections):
        for _ in range(7):
            c=socket.create_connection(('127.0.0.1',port),timeout=2);connections.append(c)
            c.sendall(b'POST / HTTP/1.1\r\nHost: fixture\r\nContent-Length: 1\r\n\r\n')
        time.sleep(1.25)
        assert request(port,connections)==503
