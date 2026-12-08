"""Serve a public Nix binary cache locally, downloading NARs with aria2."""

import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import re
import shutil
import secrets
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlsplit


LOG = logging.getLogger("aria2-nix-proxy")
NARINFO = re.compile(r"/[0-9abcdfghijklmnpqrsvwxyz]{32}\.narinfo")
NAR = re.compile(r"/nar/[A-Za-z0-9_./-]+")
RANGE = re.compile(r"bytes=(\d*)-(\d*)")
SMALL_NAR_THRESHOLD = 1024 * 1024


def _origin(parsed):
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return parsed.scheme, parsed.hostname, port


class ProxyError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Download:
    """Read only the contiguous prefix aria2 reports as completed pieces."""

    def __init__(self, process, path, port, secret, gid, timeout, limit):
        self.process = process
        self.path = path
        self.port = port
        self.secret = secret
        self.gid = gid
        self.deadline = time.monotonic() + timeout
        self.limit = limit
        self.size = 0
        self.available = 0
        self.complete = False
        self.position = 0
        self.handle = None
        self.rpc = None

    def _rpc_call(self, payload):
        for attempt in range(2):
            rpc_timeout = min(2, max(0.01, self.deadline - time.monotonic()))
            reused = self.rpc is not None
            try:
                if self.rpc is None:
                    self.rpc = http.client.HTTPConnection("127.0.0.1", self.port, timeout=rpc_timeout)
                else:
                    self.rpc.timeout = rpc_timeout
                    if self.rpc.sock is not None:
                        self.rpc.sock.settimeout(rpc_timeout)
                self.rpc.request(
                    "POST",
                    "/jsonrpc",
                    body=payload,
                    headers={
                        "Content-Type": "application/json",
                        "Connection": "keep-alive",
                    },
                )
                response = self.rpc.getresponse()
                body = response.read()
                if response.will_close or not response.isclosed():
                    self.rpc.close()
                    self.rpc = None
                if response.status != 200:
                    raise ProxyError(502, "aria2 progress request failed")
                return json.loads(body)
            except ProxyError:
                raise
            except (http.client.HTTPException, OSError, TimeoutError, json.JSONDecodeError):
                if self.rpc is not None:
                    self.rpc.close()
                    self.rpc = None
                if reused and attempt == 0 and time.monotonic() < self.deadline:
                    continue
                return None
        return None

    def update(self):
        if time.monotonic() >= self.deadline:
            raise ProxyError(504, "aria2 download timed out")
        if self.process.poll() is not None:
            raise ProxyError(502, "aria2 exited before completing the download")
        payload = json.dumps({"jsonrpc": "2.0", "id": "progress",
                              "method": "aria2.tellStatus",
                              "params": ["token:" + self.secret, self.gid,
                                         ["status", "totalLength", "pieceLength", "bitfield"]]}).encode()
        reply = self._rpc_call(payload)
        if reply is None:
            # The RPC listener may still be starting. The deadline bounds retries.
            return
        if "error" in reply:
            raise ProxyError(502, "aria2 progress request failed")
        status = reply["result"]
        if status["status"] in ("error", "removed"):
            raise ProxyError(502, "aria2 download failed")
        self.size = int(status["totalLength"])
        if self.size > self.limit:
            raise ProxyError(507, "NAR exceeds cache size; increase --cache-size-mib")
        self.complete = status["status"] == "complete"
        if self.complete:
            if not self.path.is_file() or self.path.stat().st_size != self.size:
                raise ProxyError(502, "aria2 produced an incomplete file")
            self.available = self.size
        else:
            pieces = 0
            for byte in bytes.fromhex(status.get("bitfield", "")):
                for bit in range(7, -1, -1):
                    if not byte & (1 << bit):
                        self.available = min(pieces * int(status["pieceLength"]), self.size)
                        return
                    pieces += 1
            # Hold the final byte until aria2 confirms successful completion.
            self.available = min(pieces * int(status.get("pieceLength", "0")), max(0, self.size - 1))

    def initialize(self):
        while not self.size and not self.complete:
            self.update()
            if not self.size and not self.complete:
                time.sleep(0.1)

    def seek(self, position):
        self.position = position

    def read(self, length=-1):
        if length < 0:
            blocks = []
            while self.position < self.size:
                blocks.append(self.read(1024 * 1024))
            return b"".join(blocks)
        if self.position >= self.size:
            return b""
        while self.available <= self.position:
            self.update()
            if self.available <= self.position:
                time.sleep(0.1)
        if self.handle is None:
            self.handle = self.path.open("rb", buffering=0)
        self.handle.seek(self.position)
        data = self.handle.read(min(length, self.available - self.position))
        if not data:
            raise ProxyError(502, "aria2 completed pieces are missing from disk")
        self.position += len(data)
        return data

    def finish(self):
        while not self.complete:
            self.update()
            if not self.complete:
                time.sleep(0.1)

    def close(self):
        if self.rpc is not None:
            self.rpc.close()
            self.rpc = None
        if self.handle is not None:
            self.handle.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


class ConnectionPool:
    """Thread-safe pool of persistent HTTP(S) connections to a single origin."""

    def __init__(self, scheme, host, port, timeout=30, max_idle=32, idle_timeout=60):
        self.scheme = scheme
        self.host = host
        self.port = port
        self.timeout = timeout
        self.max_idle = max_idle
        self.idle_timeout = idle_timeout
        self.ssl_context = ssl.create_default_context() if scheme == "https" else None
        self._lock = threading.Lock()
        self._idle = []

    def _connect(self):
        if self.scheme == "https":
            return http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=self.ssl_context
            )
        return http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)

    def _acquire(self):
        now = time.monotonic()
        stale = []
        connection = None
        with self._lock:
            while self._idle:
                candidate, timestamp = self._idle.pop()
                if now - timestamp <= self.idle_timeout and candidate.sock is not None:
                    connection = candidate
                    break
                stale.append(candidate)
        for candidate in stale:
            candidate.close()
        if connection is not None:
            return connection, True
        return self._connect(), False

    def _release(self, connection):
        if connection.sock is None:
            connection.close()
            return
        dropped = None
        with self._lock:
            if len(self._idle) >= self.max_idle:
                dropped, _ = self._idle.pop(0)
            self._idle.append((connection, time.monotonic()))
        if dropped is not None:
            dropped.close()

    def request(self, method, target, headers, max_bytes, limit_error):
        for attempt in range(2):
            connection, reused = self._acquire() if attempt == 0 else (self._connect(), False)
            reusable = False
            try:
                connection.request(method, target, headers=headers)
                response = connection.getresponse()
                status = response.status
                response_headers = dict(response.headers.items())
                if method == "HEAD":
                    response.read()
                    data = b""
                elif 200 <= status < 300:
                    data = response.read(max_bytes + 1)
                    if len(data) > max_bytes:
                        raise ProxyError(502, limit_error)
                else:
                    # Drain small error/redirect bodies so keep-alive connections stay reusable.
                    response.read(64 * 1024)
                    data = b""
                reusable = not response.will_close and response.isclosed()
                return status, data, response_headers
            except ProxyError:
                raise
            except (http.client.HTTPException, OSError):
                if reused and attempt == 0:
                    continue
                raise
            finally:
                if reusable:
                    self._release(connection)
                else:
                    connection.close()
        raise ProxyError(502, "upstream request failed")

    def close(self):
        with self._lock:
            connections = [connection for connection, _ in self._idle]
            self._idle.clear()
        for connection in connections:
            connection.close()


def valid_path(path):
    return bool(
        path == "/nix-cache-info"
        or NARINFO.fullmatch(path)
        or (NAR.fullmatch(path) and all(p not in ("", ".", "..") for p in path[1:].split("/")))
    )


class Cache:
    def __init__(self, args):
        self.upstream = args.upstream.rstrip("/") + "/"
        parsed = urlsplit(self.upstream)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("upstream must be a public HTTP(S) cache URL without credentials, query or fragment")
        self.directory = Path(args.cache_dir).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.aria2 = args.aria2
        self.connections = args.connections
        self.limit = args.cache_size_mib * 1024 * 1024
        self.timeout = args.download_timeout
        self.priority = args.priority
        self.slots = threading.BoundedSemaphore(args.max_downloads)
        # Lock files are striped to bound their number, including across restarts.
        self.lock_directory = self.directory / "locks"
        self.lock_directory.mkdir(exist_ok=True)
        scheme, host, port = _origin(parsed)
        self.pool = ConnectionPool(scheme, host, port, timeout=30)
        self._redirect_ssl_context = None

    def close(self):
        self.pool.close()

    def url(self, path):
        return self.upstream + path.lstrip("/")

    @contextlib.contextmanager
    def lock(self, name):
        with (self.lock_directory / name).open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def _request_once(self, parsed, method, target, max_bytes, limit_error):
        scheme, host, port = _origin(parsed)
        headers = {
            "User-Agent": "aria2-nix-proxy/0.1",
            "Connection": "close",
        }
        if scheme == "https":
            if self._redirect_ssl_context is None:
                self._redirect_ssl_context = self.pool.ssl_context or ssl.create_default_context()
            connection = http.client.HTTPSConnection(
                host, port, timeout=30, context=self._redirect_ssl_context
            )
        else:
            connection = http.client.HTTPConnection(host, port, timeout=30)
        try:
            connection.request(method, target, headers=headers)
            response = connection.getresponse()
            status = response.status
            response_headers = dict(response.headers.items())
            if method == "HEAD":
                response.read()
                data = b""
            elif 200 <= status < 300:
                data = response.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise ProxyError(502, limit_error)
            else:
                data = b""
            return status, data, response_headers
        finally:
            connection.close()

    def _fetch(self, url, method, max_bytes, limit_error):
        headers = {
            "User-Agent": "aria2-nix-proxy/0.1",
            "Connection": "keep-alive",
        }
        current = url
        pool_origin = (self.pool.scheme, self.pool.host, self.pool.port)
        for _ in range(6):
            parsed = urlsplit(current)
            target = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
            try:
                if _origin(parsed) == pool_origin:
                    status, data, response_headers = self.pool.request(
                        method, target, headers, max_bytes, limit_error
                    )
                else:
                    status, data, response_headers = self._request_once(
                        parsed, method, target, max_bytes, limit_error
                    )
            except ProxyError:
                raise
            except (http.client.HTTPException, TimeoutError, OSError) as error:
                raise ProxyError(502, "upstream metadata request failed") from error
            if status in (301, 302, 303, 307, 308):
                location = next((v for k, v in response_headers.items() if k.lower() == "location"), None)
                if location is not None:
                    next_url = urljoin(current, location)
                    if urlsplit(next_url).scheme in ("http", "https"):
                        current = next_url
                        continue
            return status, data, response_headers
        raise ProxyError(502, "upstream redirect limit exceeded")

    def metadata(self, path, method="GET"):
        status, data, headers = self._fetch(
            self.url(path), method, 1024 * 1024, "upstream metadata exceeds 1 MiB"
        )
        if not 200 <= status < 300:
            raise ProxyError(status, "upstream returned HTTP " + str(status))

        if method == "GET" and path == "/nix-cache-info":
            lines = [line for line in data.splitlines() if not line.startswith(b"Priority:")]
            data = b"\n".join(lines) + f"\nPriority: {self.priority}\n".encode()
        if method == "GET" and NARINFO.fullmatch(path):
            # URLs are not part of a narinfo signature. Preserve every other
            # byte, especially StorePath, NarHash, References, and Sig.
            lines = data.splitlines(keepends=True)
            for index, line in enumerate(lines):
                if line.startswith(b"URL: "):
                    try:
                        location = line[5:].strip().decode("ascii")
                        absolute = urljoin(self.upstream, location)
                        base = urlsplit(self.upstream)
                        target = urlsplit(absolute)
                        if (
                            (target.scheme, target.netloc) != (base.scheme, base.netloc)
                            or not target.path.startswith(base.path)
                            or target.query
                            or target.fragment
                        ):
                            raise ValueError("external NAR URL")
                        relative = "/" + target.path[len(base.path):]
                        if not NAR.fullmatch(relative) or not valid_path(relative):
                            raise ValueError("unsupported NAR path")
                    except (UnicodeError, ValueError) as error:
                        raise ProxyError(502, "cache uses an unsupported NAR URL (requires same-origin nar/ paths)") from error
                    ending = b"\r\n" if line.endswith(b"\r\n") else b"\n"
                    lines[index] = b"URL: " + relative.lstrip("/").encode("ascii") + ending
            data = b"".join(lines)
        return data, headers

    def _download_small(self, path, destination, expected_length):
        LOG.info("downloading %s directly (%s bytes)", path, expected_length)
        status, data, _ = self._fetch(
            self.url(path),
            "GET",
            min(self.limit, SMALL_NAR_THRESHOLD),
            "NAR exceeds cache size; increase --cache-size-mib",
        )
        if not 200 <= status < 300:
            raise ProxyError(status, "upstream returned HTTP " + str(status))
        if len(data) != expected_length:
            raise ProxyError(502, "upstream returned an incomplete NAR")
        fd, temp_name = tempfile.mkstemp(prefix="download-", dir=self.directory)
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(data)
            with self.lock("index"):
                temp_path.replace(destination)
                self.prune(destination)
                return destination.open("rb")
        except BaseException:
            temp_path.unlink(missing_ok=True)
            raise

    def prune(self, keep):
        objects = list(self.directory.glob("*.nar"))
        total = sum(p.stat().st_size for p in objects)
        for path in sorted(objects, key=lambda p: p.stat().st_mtime):
            if total <= self.limit:
                break
            if path != keep:
                total -= path.stat().st_size
                path.unlink()

    @contextlib.contextmanager
    def object(self, path):
        key = hashlib.sha256(self.url(path).encode()).hexdigest()
        destination = self.directory / (key + ".nar")
        # A second request waits for publication instead of starting another
        # download. The limit and per-key locks also work across processes.
        with self.lock(key[:2]):
            with self.lock("index"):
                if destination.exists():
                    handle = destination.open("rb")
                    os.utime(destination, None)
                else:
                    handle = None
            if handle is None:
                # Preserve HTTP failures (notably 404) before invoking aria2.
                try:
                    _, headers = self.metadata(path, method="HEAD")
                except ProxyError as error:
                    if error.status not in (405, 501):
                        raise
                    headers = {}
                length_header = next((v for k, v in headers.items() if k.lower() == "content-length"), None)
                try:
                    length = int(length_header) if length_header is not None else None
                except ValueError:
                    length = None
                if length is not None and length < 0:
                    length = None
                if length is not None and length > self.limit:
                    raise ProxyError(507, "NAR exceeds cache size; increase --cache-size-mib")
                if length is not None and length < SMALL_NAR_THRESHOLD:
                    handle = self._download_small(path, destination, length)
                else:
                    with self.slots:
                        with tempfile.TemporaryDirectory(prefix="download-", dir=self.directory) as temporary:
                            with socket.socket() as listener:
                                listener.bind(("127.0.0.1", 0))
                                port = listener.getsockname()[1]
                            secret = secrets.token_hex(32)
                            gid = secrets.token_hex(8)
                            command = [
                                self.aria2, "--no-conf", "--no-netrc", "--enable-rpc=true",
                                "--rpc-listen-all=false", "--rpc-listen-port=" + str(port),
                                "--rpc-secret=" + secret, "--gid=" + gid,
                                "--disk-cache=0",
                                "--split=" + str(self.connections),
                                "--max-connection-per-server=" + str(self.connections),
                                "--stream-piece-selector=inorder",
                                "--min-split-size=1M", "--file-allocation=none",
                                "--auto-file-renaming=false", "--allow-overwrite=true",
                                "--check-certificate=true", "--max-tries=3", "--retry-wait=1",
                                "--connect-timeout=15", "--timeout=60",
                                "--summary-interval=0", "--console-log-level=warn",
                                "--download-result=hide", "--enable-color=false",
                                "--follow-metalink=false", "--follow-torrent=false",
                                "--dir=" + temporary, "--out=object", "--", self.url(path),
                            ]
                            LOG.info("downloading %s with up to %s connections", path, self.connections)
                            try:
                                process = subprocess.Popen(command, stdout=subprocess.DEVNULL)
                            except OSError as error:
                                raise ProxyError(502, "could not start aria2") from error
                            downloaded = Path(temporary) / "object"
                            stream = Download(process, downloaded, port, secret, gid, self.timeout, self.limit)
                            try:
                                stream.initialize()
                                yield stream
                                stream.finish()
                                with self.lock("index"):
                                    downloaded.replace(destination)
                                    self.prune(destination)
                            finally:
                                stream.close()
                            return
        # An open descriptor survives LRU eviction while another request reads.
        try:
            yield handle
        finally:
            handle.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_HEAD(self):
        self.respond(head=True)

    def do_GET(self):
        self.respond(head=False)

    def send_proxy_error(self, status, message, head):
        body = (message + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def respond(self, head):
        self.response_started = False
        parsed = urlsplit(self.path)
        path = parsed.path
        if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or not valid_path(path):
            self.send_proxy_error(404, "unsupported cache path", head)
            return
        try:
            if NAR.fullmatch(path) and not head:
                with self.server.cache.object(path) as handle:
                    size = handle.size if isinstance(handle, Download) else os.fstat(handle.fileno()).st_size
                    start, end, status = 0, size - 1, 200
                    requested = self.headers.get("Range")
                    if requested:
                        match = RANGE.fullmatch(requested)
                        if not match or not any(match.groups()):
                            raise ProxyError(416, "unsupported range")
                        left, right = match.groups()
                        if left:
                            start = int(left)
                            end = min(int(right), size - 1) if right else size - 1
                        else:
                            start = max(0, size - int(right))
                        if start > end or start >= size:
                            self.send_response(416)
                            self.send_header("Content-Range", "bytes */" + str(size))
                            self.send_header("Content-Length", "0")
                            self.end_headers()
                            return
                        status = 206
                    self.send_response(status)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(end - start + 1))
                    self.send_header("Accept-Ranges", "bytes")
                    if status == 206:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.end_headers()
                    self.response_started = True
                    handle.seek(start)
                    remaining = end - start + 1
                    while remaining:
                        block = handle.read(min(1024 * 1024, remaining))
                        if not block:
                            break
                        self.wfile.write(block)
                        remaining -= len(block)
                return

            # GET narinfo fresh each time; negative responses must not be kept.
            # HEAD NAR never triggers a full download.
            data, headers = self.server.cache.metadata(path, "HEAD" if head else "GET")
            self.send_response(200)
            for name, value in headers.items():
                if name.lower() in ("content-type", "last-modified"):
                    self.send_header(name, value)
            if head:
                length = next((v for k, v in headers.items() if k.lower() == "content-length"), None)
                if length is not None:
                    self.send_header("Content-Length", length)
            else:
                self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if not head:
                self.wfile.write(data)
        except ProxyError as error:
            if self.response_started:
                LOG.warning("stream failed for %s: %s", path, error)
                self.close_connection = True
            else:
                self.send_proxy_error(error.status, str(error), head)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, ValueError) as error:
            LOG.exception("request failed: %s", path)
            if self.response_started:
                self.close_connection = True
            else:
                self.send_proxy_error(502, "proxy request failed", head)

    def log_message(self, fmt, *args):
        LOG.info("%s " + fmt, self.client_address[0], *args)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, cache):
        super().__init__(address, Handler)
        self.cache = cache

    def server_close(self):
        try:
            super().server_close()
        finally:
            self.cache.close()


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--upstream", default="https://cache.nixos.org")
    result.add_argument("--listen", default="127.0.0.1")
    result.add_argument("--port", type=int, default=8123)
    result.add_argument("--cache-dir", default=os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")) + "/aria2-nix-proxy")
    result.add_argument("--cache-size-mib", type=int, default=10240)
    result.add_argument("--connections", type=int, choices=range(1, 17), default=16, metavar="1..16")
    result.add_argument("--max-downloads", type=int, default=4)
    result.add_argument("--download-timeout", type=int, default=600, help="total seconds allowed per NAR")
    result.add_argument("--priority", type=int, default=10, help="Nix cache priority; lower values are preferred")
    result.add_argument("--aria2", default=os.environ.get("ARIA2_NIX_PROXY_ARIA2", "aria2c"))
    return result


def main():
    options = parser()
    args = options.parse_args()
    if min(args.max_downloads, args.cache_size_mib, args.download_timeout) < 1:
        options.error("download count, cache size and timeout must be positive")
    if not 0 <= args.port <= 65535:
        options.error("port must be between 0 and 65535")
    if shutil.which(args.aria2) is None:
        options.error("aria2 executable not found: " + args.aria2)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        cache = Cache(args)
    except ValueError as error:
        options.error(str(error))
    with Server((args.listen, args.port), cache) as server:
        LOG.info("serving %s at http://%s:%s", cache.upstream, *server.server_address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
