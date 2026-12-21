"""Loopback socket activation and graceful per-generation HTTP request draining."""
import fcntl
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import threading


LISTEN_FD='R3_STUDIO_LISTEN_FD'
CONTROL_FD='R3_STUDIO_CONTROL_FD'
EXPECTED_RELEASE='R3_STUDIO_EXPECTED_RELEASE'


def release_editor(app,data):
    editor=getattr(app,'editor',None)
    if not editor:
        return
    # Stop accepting new work only at a real renderer boundary. A render started
    # just before the handover can finish publishing without being cancelled.
    with (Path(data)/'editing'/'renderer.lock').open('a+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        editor.close()


def verify_health(server,app):
    # Exercise this exact handler before it can accept requests on the shared listener.
    # A private socket pair avoids racing the old release for a loopback health check.
    client,accepted=socket.socketpair()
    with client,accepted:
        client.settimeout(2)
        accepted.settimeout(2)
        path='/'+app.token+'/api/health'
        client.sendall(('GET '+path+' HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n').encode('ascii'))
        server.finish_request(accepted,('127.0.0.1',0))
        accepted.close()
        response=http.client.HTTPResponse(client)
        try:
            response.begin()
            body=response.read(8193)
            if response.status!=200 or len(body)>8192:
                raise RuntimeError('Studio readiness HTTP check failed')
            health=json.loads(body)
            if health.get('ok') is not True or health.get('release',app.release)!=app.release:
                raise RuntimeError('Studio readiness did not verify this generation')
        finally:
            response.close()


def serve_http(server_type,handler_type,address,app,data):
    if address[0]!='127.0.0.1':
        raise ValueError('Studio accepts only loopback sockets')
    lfd,cfd = (os.environ.pop(name,None) for name in (LISTEN_FD,CONTROL_FD))
    expected=os.environ.pop(EXPECTED_RELEASE,None)
    if (lfd is None)!=(cfd is None) or expected and getattr(app,'release',None)!=expected:
        raise RuntimeError('Studio generation or descriptor mismatch')
    draining, serving = threading.Event(),threading.Event()
    class Handler(handler_type):
        # A client that already received a keep-alive header may submit its next
        # request during handover. Answer it and advertise closure on that response.
        def end_headers(self):
            if draining.is_set():
                self.close_connection=True
                self.send_header('Connection','close')
            return super().end_headers()

    class Generation(server_type):
        # ThreadingMixIn.server_close joins all accepted request threads, including
        # in-flight Range downloads. It only closes this process's listener handle.
        daemon_threads=False
        block_on_close=True
        def service_actions(self):
            super().service_actions()
            serving.set()

    server=Generation(address,Handler,bind_and_activate=lfd is None)
    server.app=app
    server.draining=draining
    control=None
    thread=None
    stop=threading.Event()
    previous={}
    try:
        if lfd is not None:
            server.socket.close()
            listener = socket.socket(fileno=int(lfd))
            server.socket=listener
            if (listener.family!=socket.AF_INET or listener.getsockname()!=address
                    or not listener.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)):
                raise RuntimeError('Studio inherited an unexpected listening socket')
            server.server_address=listener.getsockname()
            server.server_name,server.server_port=server.server_address
            listener.set_inheritable(False)
            listener.setblocking(False)
            control=socket.socket(fileno=int(cfd))
            control.set_inheritable(False)
            control.settimeout(.25)
        if threading.current_thread() is threading.main_thread():
            for signum in (signal.SIGTERM,signal.SIGINT):
                previous[signum]=signal.signal(signum,lambda *_:stop.set())
        if control:
            verify_health(server,app)
            control.sendall(b'R')
            while not stop.is_set():
                try:
                    cmd=control.recv(1)
                except socket.timeout:
                    continue
                if cmd==b'A':
                    break
                return
        if stop.is_set():
            return
        thread=threading.Thread(target=server.serve_forever,kwargs={'poll_interval':.08},name='studio-accept')
        thread.start()
        while not serving.wait(.08):
            if stop.is_set() or not thread.is_alive():
                return
        if control:
            control.sendall(b'S')
        while thread.is_alive() and not stop.is_set():
            if not control:
                stop.wait(.25)
                continue
            try:
                msg=control.recv(1)
            except socket.timeout:
                continue
            if msg in (b'',b'D'):
                break
    except (BrokenPipeError,ConnectionResetError):
        pass
    finally:
        draining.set()
        if thread and thread.is_alive():
            server.shutdown()
            thread.join()
        # Once the accept loop stops, no new HTTP requests can be assigned to this generation.
        if control:
            try: control.sendall(b'd')
            except OSError: pass
            control.close()
        server.server_close()
        release_editor(app,data)
        for signum,handler in previous.items():
            signal.signal(signum,handler)
