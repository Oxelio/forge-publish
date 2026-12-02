"""System certificate trust for Forgejo HTTP requests."""

from __future__ import annotations

import ssl

import requests
import truststore
from requests.adapters import HTTPAdapter


class SystemTrustAdapter(HTTPAdapter):
    """Use native trust for default verified TLS without global SSL changes."""

    def __init__(self) -> None:
        super().__init__()
        self._system_context: ssl.SSLContext | None = None

    def build_connection_pool_key_attributes(self, request, verify, cert=None):
        host_params, pool_kwargs = super().build_connection_pool_key_attributes(
            request, verify, cert
        )
        # Requests resolves custom CA bundles before selecting a pool. Keep
        # those, explicit insecure mode and client certificates on its normal
        # path, with separate pool keys and no shared native context.
        if verify is True and cert is None:
            if self._system_context is None:
                self._system_context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            pool_kwargs["ssl_context"] = self._system_context
        return host_params, pool_kwargs


def create_session() -> requests.Session:
    session = requests.Session()
    session.mount("https://", SystemTrustAdapter())
    return session


def request_failure_reason(exc: requests.RequestException) -> str:
    """Explain transport failures without echoing URLs or credentials."""
    if isinstance(exc, requests.exceptions.SSLError):
        return (
            "TLS handshake or certificate validation failed. "
            "Check system CA trust or REQUESTS_CA_BUNDLE."
        )
    if isinstance(exc, requests.Timeout):
        return "Request timed out. Check registry connectivity."
    return "Check registry connectivity and proxy settings."
