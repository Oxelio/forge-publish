import ssl
from pathlib import Path

import certifi
import pytest
import requests
import truststore

from forge_publish.errors import ConfigurationError
from forge_publish.tls import SystemTrustAdapter, TLSPolicy, create_session

URL = "https://forge.example.com"


def test_default_verified_https_uses_session_local_native_context():
    original = ssl.SSLContext
    request = requests.Request("GET", URL).prepare()
    with create_session() as session, create_session() as second_session:
        adapter = session.get_adapter(URL)
        other = second_session.get_adapter(URL)
        assert isinstance(adapter, SystemTrustAdapter)
        assert isinstance(other, SystemTrustAdapter)
        _, first = adapter.build_connection_pool_key_attributes(request, True)
        _, second = adapter.build_connection_pool_key_attributes(request, True)
        _, separate = other.build_connection_pool_key_attributes(request, True)

        context = first["ssl_context"]
        assert isinstance(context, truststore.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
        assert second["ssl_context"] is context
        assert separate["ssl_context"] is not context
        assert ssl.SSLContext is original


@pytest.mark.parametrize("variable", ["REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"])
def test_explicit_environment_ca_bundle_takes_precedence(
    monkeypatch, tmp_path, variable
):
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)
    bundle = str(tmp_path / "custom.pem")
    monkeypatch.setenv(variable, bundle)
    request = requests.Request("GET", URL).prepare()
    with create_session() as session:
        adapter = session.get_adapter(URL)
        assert isinstance(adapter, SystemTrustAdapter)
        _, default = adapter.build_connection_pool_key_attributes(request, True)
        settings = session.merge_environment_settings(URL, {}, None, True, None)
        assert settings["verify"] == bundle
        _, custom = adapter.build_connection_pool_key_attributes(
            request, settings["verify"]
        )
        assert custom["ca_certs"] == bundle
        assert custom.get("ssl_context") is not default["ssl_context"]


def test_insecure_and_client_cert_requests_do_not_share_native_context():
    request = requests.Request("GET", URL).prepare()
    with create_session() as session:
        adapter = session.get_adapter(URL)
        assert isinstance(adapter, SystemTrustAdapter)
        _, default = adapter.build_connection_pool_key_attributes(request, True)
        _, insecure = adapter.build_connection_pool_key_attributes(request, False)
        _, client_cert = adapter.build_connection_pool_key_attributes(
            request, True, "client.pem"
        )
        assert insecure["cert_reqs"] == "CERT_NONE"
        assert insecure.get("ssl_context") is not default["ssl_context"]
        assert client_cert["cert_file"] == "client.pem"
        assert client_cert.get("ssl_context") is not default["ssl_context"]


def test_policy_defaults_and_explicit_insecure():
    assert TLSPolicy().verify is True
    assert TLSPolicy().npm_options() == ["--strict-ssl=true"]
    policy = TLSPolicy(insecure=True)
    assert policy.verify is False
    assert policy.npm_options() == ["--strict-ssl=false"]


def test_explicit_bundle_overrides_requests_environment(monkeypatch):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "wrong.pem")
    monkeypatch.setenv("CURL_CA_BUNDLE", "also-wrong.pem")
    policy = TLSPolicy(ca_bundle=Path(certifi.where()))
    assert policy.verify == str(Path(certifi.where()).resolve())
    with create_session() as session:
        settings = session.merge_environment_settings(
            URL, {}, None, policy.verify, None
        )
        assert settings["verify"] == policy.verify
    assert policy.npm_options() == [
        "--strict-ssl=true",
        f"--cafile={policy.verify}",
    ]


def test_explicit_insecure_overrides_ca_environment(monkeypatch):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "wrong.pem")
    with create_session() as session:
        settings = session.merge_environment_settings(
            URL, {}, None, TLSPolicy(insecure=True).verify, None
        )
        assert settings["verify"] is False


@pytest.mark.parametrize("kind", ["missing", "directory", "invalid"])
def test_invalid_explicit_bundle(tmp_path, kind):
    bundle = tmp_path / "ca.pem"
    if kind == "directory":
        bundle.mkdir()
    elif kind == "invalid":
        bundle.write_text("not a certificate", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="valid PEM"):
        TLSPolicy(ca_bundle=bundle)


def test_conflicting_policy():
    bundle = Path(certifi.where())
    with pytest.raises(ConfigurationError, match="mutually exclusive"):
        TLSPolicy(insecure=True, ca_bundle=bundle)
