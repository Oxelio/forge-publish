"""System certificate trust for Forgejo HTTP requests."""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from pathlib import Path

import requests
import truststore
from requests.adapters import HTTPAdapter

from .errors import ConfigurationError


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
            "Check the registry hostname, system CA trust or --ca-bundle."
        )
    if isinstance(exc, requests.Timeout):
        return "Request timed out. Check registry connectivity."
    return "Check registry connectivity and proxy settings."


@dataclass(frozen=True)
class TLSPolicy:
    """Explicit publication options; default Requests trust uses native CA."""

    insecure: bool = False
    ca_bundle: Path | None = None

    def __post_init__(self) -> None:
        if self.insecure and self.ca_bundle is not None:
            raise ConfigurationError(
                "--insecure and --ca-bundle are mutually exclusive."
            )
        if self.ca_bundle is None:
            return
        try:
            path = self.ca_bundle.resolve(strict=True)
            if not path.is_file():
                raise OSError
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_verify_locations(cafile=str(path))
        except (OSError, ValueError, RuntimeError) as exc:
            raise ConfigurationError(
                "--ca-bundle must specify a readable, valid PEM CA file."
            ) from exc
        object.__setattr__(self, "ca_bundle", path)

    @property
    def verify(self) -> bool | str:
        # Passing True preserves Requests' environment CA override.
        if self.insecure:
            return False
        if self.ca_bundle is not None:
            return str(self.ca_bundle)
        return True

    def npm_options(self) -> list[str]:
        options = [f"--strict-ssl={'false' if self.insecure else 'true'}"]
        if self.ca_bundle is not None:
            options.append(f"--cafile={self.ca_bundle}")
        return options
