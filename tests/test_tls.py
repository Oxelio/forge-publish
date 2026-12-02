import ssl

import pytest
import requests
import truststore

from forge_publish.tls import SystemTrustAdapter, create_session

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
