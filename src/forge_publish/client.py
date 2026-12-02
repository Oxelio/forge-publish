from __future__ import annotations

from pathlib import Path

import requests

from .config import Config
from .errors import ForgePublishError
from .tls import TLSPolicy, create_session, request_failure_reason

REQUEST_TIMEOUT = (10, 300)


class ForgejoError(ForgePublishError):
    """Raised when communication with Forgejo fails."""


class ForgejoClient:
    def __init__(
        self,
        config: Config,
        *,
        verify_tls: bool | None = None,
    ):
        self.config = config
        policy = (
            config.tls if verify_tls is None else TLSPolicy(insecure=not verify_tls)
        )
        self.verify_tls = policy.verify
        self.session = create_session()

        if config.token:
            self.session.auth = (
                config.username,
                config.token,
            )

    def upload(
        self,
        url: str,
        file: Path,
        *,
        dry_run: bool,
    ) -> None:
        if dry_run:
            print()
            print("DRY RUN")
            print("-------")
            print(f"PUT  : {url}")
            print(f"FILE : {file}")
            return

        self._require_authentication()

        try:
            stream = file.open("rb")
        except OSError as exc:
            raise ForgejoError(f"Unable to read file: {file}") from exc

        try:
            with stream:
                response = self.session.put(
                    url,
                    data=stream,
                    timeout=REQUEST_TIMEOUT,
                    verify=self.verify_tls,
                    allow_redirects=False,
                )
        except requests.RequestException as exc:
            raise ForgejoError(
                f"HTTP request failed: {request_failure_reason(exc)}"
            ) from exc
        except OSError as exc:
            raise ForgejoError(
                "Unable to read package or configured TLS CA bundle."
            ) from exc

        if 200 <= response.status_code < 300:
            return

        self._raise_error(response)

    def delete(
        self,
        url: str,
        *,
        dry_run: bool,
        ignore_404: bool,
    ) -> None:
        if dry_run:
            print()
            print("DRY RUN")
            print("-------")
            print(f"DELETE : {url}")
            return

        self._require_authentication()

        try:
            response = self.session.delete(
                url,
                timeout=REQUEST_TIMEOUT,
                verify=self.verify_tls,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise ForgejoError(
                f"HTTP request failed: {request_failure_reason(exc)}"
            ) from exc
        except OSError as exc:
            raise ForgejoError("Unable to read configured TLS CA bundle.") from exc

        if response.status_code == 404 and ignore_404:
            return

        if not 200 <= response.status_code < 300:
            self._raise_error(response)

    def _require_authentication(self) -> None:
        if not self.config.token:
            raise ForgejoError("No Forgejo token configured.")

    @staticmethod
    def _raise_error(response: requests.Response) -> None:
        if 300 <= response.status_code < 400:
            raise ForgejoError(
                f"HTTP {response.status_code}: Forgejo redirect refused. "
                "Configure the canonical Forgejo URL and check proxy authentication."
            )

        reasons = {
            400: "invalid package or request",
            401: "authentication failed",
            403: "permission denied",
            404: "resource not found",
            409: "package/file already exists",
            413: "package/file is too large",
            429: "too many requests",
        }

        if response.status_code >= 500:
            reason = "Forgejo server error"
        else:
            reason = reasons.get(
                response.status_code,
                "Forgejo returned an error",
            )

        # Remote bodies are untrusted and may contain authentication data.
        raise ForgejoError(f"HTTP {response.status_code}: {reason}")
