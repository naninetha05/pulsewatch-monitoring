"""Thread-confined HTTP pools. Never transfer cookies between jobs."""

import threading
import weakref

import httpx


class _Lifetime:
    pass


class _Local(threading.local):
    owner: _Lifetime | None = None
    client: httpx.Client | None = None


_local = _Local()


def http_client() -> httpx.Client:
    if _local.client is None:
        _local.client = httpx.Client(trust_env=False, follow_redirects=False)
        # Thread-local owners are released as executor threads exit.
        _local.owner = _Lifetime()
        weakref.finalize(_local.owner, _local.client.close)
    _local.client.cookies.clear()
    return _local.client


def close_client():
    if _local.client is not None:
        _local.owner = None
        _local.client = None
