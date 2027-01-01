"""Thread-confined HTTP pools. Never transfer cookies between jobs."""

import socket
import threading
import weakref
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

import httpcore
import httpx

_end = ContextVar("end", default=0.0)
_resolvers = threading.BoundedSemaphore(128)


@contextmanager
def deadline(seconds: float):
    token = _end.set(monotonic() + seconds)
    try:
        yield
    finally:
        _end.reset(token)


def remaining(timeout: float | None) -> float | None:
    if not _end.get():
        return timeout
    left = _end.get() - monotonic()
    if left <= 0:
        raise httpcore.ReadTimeout()
    return min(left, timeout) if timeout is not None else left


def addresses(host, port, timeout):
    # The platform resolver has no cancellation API. Bound its concurrency and
    # never allow a delayed lookup to initiate a connection after expiry.
    import ipaddress

    try:
        return [str(ipaddress.ip_address(host))]
    except ValueError:
        pass
    result: Future[list[str]] = Future()

    def resolve():
        try:
            result.set_result([str(row[4][0]) for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)])
        except Exception as exc:
            result.set_exception(exc)
        finally:
            _resolvers.release()

    if not _resolvers.acquire(blocking=False):
        raise httpcore.ConnectTimeout()
    try:
        threading.Thread(target=resolve, daemon=True).start()
    except RuntimeError:
        _resolvers.release()
        raise
    try:
        return result.result(remaining(timeout))
    except OSError as exc:
        raise httpcore.ConnectError() from exc


class Stream(httpcore.NetworkStream):
    def __init__(self, inner):
        self.inner = inner

    def read(self, max_bytes, timeout=None):
        return self.inner.read(max_bytes, remaining(timeout))

    def write(self, buffer, timeout=None):
        sock = self.inner.get_extra_info("socket")
        sock.settimeout(remaining(timeout))
        try:
            sock.sendall(buffer)
        except OSError as exc:
            raise httpcore.WriteError() from exc

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        return Stream(self.inner.start_tls(ssl_context, server_hostname, remaining(timeout)))

    def close(self):
        self.inner.close()

    def get_extra_info(self, info):
        return self.inner.get_extra_info(info)


class Backend(httpcore.SyncBackend):
    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        for address in addresses(host, port, timeout):
            try:
                return Stream(super().connect_tcp(address, port, remaining(timeout), local_address, socket_options))
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                continue
        raise httpcore.ConnectError()


class Transport(httpx.HTTPTransport):
    def __init__(self, proxy: str | None = None):
        if proxy:
            super().__init__(proxy=proxy, trust_env=False)
            self._pool._network_backend = Backend()
            return
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(trust_env=False), network_backend=Backend()
        )

    def handle_request(self, request):
        if _end.get():
            return super().handle_request(request)
        # Bound header reads for the watchdog and outbound notifications too.
        with deadline(request.extensions.get("timeout", {}).get("read") or 8):
            return super().handle_request(request)


class _Lifetime:
    pass


class _Local(threading.local):
    owner: _Lifetime | None = None
    client: httpx.Client | None = None


_local = _Local()


def http_client() -> httpx.Client:
    if _local.client is None:
        _local.client = httpx.Client(transport=Transport(), trust_env=False, follow_redirects=False)
        # Thread-local owners are released as executor threads exit.
        _local.owner = _Lifetime()
        weakref.finalize(_local.owner, _local.client.close)
    _local.client.cookies.clear()
    return _local.client


def close_client():
    if _local.client is not None:
        _local.owner = None
        _local.client = None
