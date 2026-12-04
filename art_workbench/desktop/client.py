"""Local HTTP client, worker dispatch and image cache for Qt Widgets."""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import logging
import mimetypes
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from urllib.parse import quote
from uuid import uuid4
from zipfile import ZipFile
from io import BytesIO

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QImage
from shiboken6 import isValid

from ..__main__ import same_instance, service_session
from ..errors import WorkbenchError

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Client:
    def __init__(self, port: int):
        self.port = port
        self.origin = f'http://127.0.0.1:{port}'
        self._identity = None
        self._lock = Lock()

    @staticmethod
    def _path(path):
        if not path.startswith('/') or path.startswith('//'):
            raise ValueError('需要本地服务路径')
        if not path.startswith('/api/v2/'):
            path = '/api/v2' + path
        return quote(path, safe="/%?=&+.-_~")

    def _request(self, path, method, body=None, headers=None, output=None):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=35)
        try:
            connection.request(method, self._path(path), body, headers or {})
            response = connection.getresponse()
            if not 200 <= response.status < 300:
                try:
                    error = json.loads(response.read(64 * 1024)).get('error', {})
                    raise ApiError(error.get('code', str(response.status)), error.get('message', '本地服务未完成操作。'))
                except (ValueError, TypeError, AttributeError):
                    raise ApiError(str(response.status), '本地服务未完成操作。') from None
            if output is not None:
                while block := response.read(1024 * 1024):
                    output.write(block)
                return None
            return response.read()
        except OSError as exc:
            raise ApiError('connection', '无法连接本地服务。请重新打开工作区后核对原操作。') from exc
        finally:
            connection.close()

    def read(self, path):
        return json.loads(self._request(path, 'GET'))

    def media(self, path):
        return self._request(path, 'GET')

    def write(self, path, data=None, *, method='POST', raw=None, headers=None):
        with self._lock:
            if self._identity is None:
                self._identity = self.read('/bootstrap')
            auth = self._identity
        contents = {'Idempotency-Key': str(uuid4()), 'X-Workbench-Token': auth['write_token'],
                    'X-Workspace-Epoch': auth['store_epoch'], 'Content-Type': 'application/json', **(headers or {})}
        try:
            return json.loads(self._request(path, method, raw if raw is not None else json.dumps(data or {}).encode(), contents))
        except ApiError as exc:
            if exc.code in ('write_identity_expired', 'workspace_changed'):
                with self._lock:
                    self._identity = None
            raise

    def import_file(self, project, path):
        path = Path(path)
        if path.stat().st_size > 128 * 1024**2:
            raise ValueError(f'{path.name} 超过 128 MiB。')
        return self.write(f'/projects/{project}/imports', raw=path.read_bytes(), headers={
            'Content-Type': mimetypes.guess_type(path.name)[0] or 'application/octet-stream', 'X-File-Name': quote(path.name, safe='')})

    def import_batch(self, project, groups):
        total = sum(Path(path).stat().st_size for group in groups for path in group['paths'])
        if total > 128 * 1024**2 or sum(len(group['paths']) for group in groups) > 128:
            raise ValueError('每次导入最多 128 个文件，总计 128 MiB。')
        with BytesIO() as package:
            with ZipFile(package, 'w') as archive:
                manifest, index = [], 0
                for group in groups:
                    files = []
                    for path in group['paths']:
                        key = str(index)
                        archive.write(path, 'input/' + key)
                        files.append({'key': key, 'path': f'{Path(path).parent.name}/{Path(path).name}'})
                        index += 1
                    manifest.append({**{k: v for k, v in group.items() if k != 'paths'}, 'files': files})
                archive.writestr('batch.json', json.dumps({'groups': manifest}, ensure_ascii=False))
            return self.write(f'/projects/{project}/import-batch', raw=package.getvalue(), headers={'Content-Type': 'application/zip'})

    def preview_package(self, path):
        path = Path(path)
        if path.stat().st_size > 512 * 1024**2:
            raise ValueError('项目包最大为 512 MiB。')
        return self.write('/maintenance/packages', raw=path.read_bytes(), headers={'Content-Type': 'application/zip'})

    def download(self, path, destination):
        destination = Path(destination)
        temp = None
        try:
            with NamedTemporaryFile(dir=destination.parent, suffix='.partial', delete=False) as file:
                temp = Path(file.name)
                self._request(path, 'GET', output=file)
            temp.replace(destination)
        finally:
            if temp:
                temp.unlink(missing_ok=True)
        return destination


class LocalService:
    """Share a verified loopback service or run the ordinary backend in this process."""

    def __init__(self, root, port):
        self.root, self.port = root, port
        self.ready = None
        self.server = None
        self.thread = None

    def connect(self):
        if self.port and same_instance(f'http://127.0.0.1:{self.port}', self.root):
            client = Client(self.port)
            client.read('/bootstrap')
            return client
        from concurrent.futures import Future
        self.ready = Future()

        def serve():
            try:
                with service_session(self.root, self.port) as server:
                    self.server = server
                    self.ready.set_result(server.server_port)
                    server.serve_forever(poll_interval=.15)
            except (OSError, WorkbenchError) as exc:
                if not self.ready.done():
                    self.ready.set_exception(exc)
                else:
                    log.exception('Local workbench service closed unexpectedly')

        self.thread = Thread(target=serve, name='art-workbench-desktop-service', daemon=True)
        self.thread.start()
        try:
            return Client(self.ready.result(timeout=20))
        except WorkbenchError:
            if self.port and same_instance(f'http://127.0.0.1:{self.port}', self.root):
                return Client(self.port)
            raise

    def close(self):
        if self.server and self.thread.is_alive():
            self.server.shutdown()
            self.thread.join(timeout=7)


class Jobs(QObject):
    _completed = Signal(int, object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.actions = ThreadPoolExecutor(max_workers=3, thread_name_prefix='art-desktop-actions')
        self.images = ThreadPoolExecutor(max_workers=4, thread_name_prefix='art-desktop-images')
        self.pending = {}
        self.serial = 0
        self.closed = False
        self._completed.connect(self.deliver)

    def submit(self, task, done, failed=None, *, owner=None, image=False):
        if self.closed:
            return
        self.serial += 1
        job = self.serial
        self.pending[job] = (done, failed, owner)

        def complete(future):
            try:
                value = future.result()
            except Exception as exc:
                self._completed.emit(job, None, exc)
            else:
                self._completed.emit(job, value, None)

        (self.images if image else self.actions).submit(task).add_done_callback(complete)

    @Slot(int, object, object)
    def deliver(self, job, value, error):
        callbacks = self.pending.pop(job, None)
        if not callbacks:
            return
        done, failed, owner = callbacks
        if owner is not None and not isValid(owner):
            return
        if error is None:
            done(value)
        elif failed:
            failed(error)
        else:
            log.warning('Desktop operation did not complete: %s', error)

    def close(self):
        self.closed = True
        self.pending.clear()
        self.images.shutdown(wait=False, cancel_futures=True)
        self.actions.shutdown(wait=False, cancel_futures=True)


class Images:
    def __init__(self, client, jobs):
        self.client, self.jobs = client, jobs
        self.cache = OrderedDict()
        self.pending = {}
        self.bytes = 0

    def get(self, url, done, owner):
        if not url:
            return
        if url in self.cache:
            self.cache.move_to_end(url)
            done(self.cache[url])
            return
        if url in self.pending:
            self.pending[url].append((done, owner))
            return
        self.pending[url] = [(done, owner)]

        def load():
            return QImage.fromData(self.client.media(url))

        def finish(image):
            if not image.isNull():
                self.cache[url] = image
                self.bytes += image.sizeInBytes()
                while len(self.cache) > 256 or (len(self.cache) > 1 and self.bytes > 160 * 1024**2):
                    self.bytes -= self.cache.popitem(last=False)[1].sizeInBytes()
            for callback, widget in self.pending.pop(url, []):
                if isValid(widget):
                    callback(image)

        self.jobs.submit(load, finish, lambda _: finish(QImage()), image=True)

    @staticmethod
    def preview(version, size=320):
        return f"{version['media_url']}?preview={size}"
