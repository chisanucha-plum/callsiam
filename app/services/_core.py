"""Shared HTTP session with connection pooling."""

import logging
from functools import lru_cache

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_http_session() -> requests.Session:
    """Return a shared requests.Session configured with keep-alive pooling."""
    session = requests.Session()
    retry_strategy = Retry(
        total=2,
        backoff_factor=0.1,
        status_forcelist=[429, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20, max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update({"Connection": "keep-alive"})
    logger.info("HTTP session initialized")
    return session


def close_http_session() -> None:
    """Close and clear the shared HTTP session if initialized."""
    if get_http_session.cache_info().currsize:
        get_http_session().close()
        get_http_session.cache_clear()
