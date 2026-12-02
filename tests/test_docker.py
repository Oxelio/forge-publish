from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import ANY, Mock

import certifi
import pytest
import requests
from click.testing import CliRunner

from forge_publish import cli
from forge_publish.config import Config
from forge_publish.errors import PackageError
from forge_publish.publishers import docker
from forge_publish.tls import TLSPolicy

IMAGE_ID = "sha256:" + "a" * 64
OTHER_ID = "sha256:" + "b" * 64
DIGEST = "sha256:" + "c" * 64
TARGET = "forge.example.com:8443/software/renamed:Release-1"
SECRET = "test-forgejo-secret"


@pytest.fixture
def config():
    return Config("https://forge.example.com:8443", "Software", "user", SECRET)


def test_plan_defaults_and_renaming(config):
    source = "registry.example:5000/team/app:Release-1"
    publication = docker.plan(config, source, None, None)
    assert publication.target == "forge.example.com:8443/software/app:Release-1"
    assert docker.plan(config, IMAGE_ID, "Renamed", "Release-1").target == TARGET
    assert docker.plan(config, "app:latest", None, "latest").version == "latest"


@pytest.mark.parametrize(
    ("source", "package", "version"),
    [
        ("app", None, None),
        ("app:latest", None, None),
        (IMAGE_ID, None, "1"),
        (IMAGE_ID, "app", None),
        ("app:1", "../app", None),
        ("app:1", "nested/app", None),
        ("app:1", None, "-invalid"),
        ("app:1", None, "x" * 129),
        ("app:é", None, None),
        ("app:1", None, "é1"),
        ("app:1", None, "1é"),
        ("--help:1", None, None),
        ("invalid..name:1", None, None),
        ("app:1", "x" * 256, None),
    ],
)
def test_invalid_plan(config, source, package, version):
    with pytest.raises(PackageError):
        docker.plan(config, source, package, version)


@pytest.mark.parametrize(
    "url",
    [
        "http://forge.example.com",
        "https://forge.example.com/subpath",
        "https://user:password@forge.example.com",
        "https://forge.example.com?query=1",
        "https://forge.example.com#fragment",
        "https://forge.example.com:0",
        "https://forge.example.com:99999",
        "https://docker.io",
        "https://forge",
        "https://[::1]:3000",
    ],
)
def test_unsupported_registry(config, url):
    config.url = url
    with pytest.raises(PackageError, match="registry URL"):
        docker.plan(config, "app:1", None, None)


def test_invalid_namespace(config):
    config.owner = "invalid/owner"
    with pytest.raises(PackageError, match="namespace"):
        docker.plan(config, "app:1", None, None)


@pytest.fixture
def fake_docker(monkeypatch, tmp_path):
    calls = []
    credentials = []
    state = {"target": "", "failure": None}
    monkeypatch.setattr(docker.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(
        docker.socket,
        "getaddrinfo",
        lambda *_: [(2, 1, 6, "", ("192.0.2.1", 0))],
    )
    monkeypatch.setenv("DOCKER_CONTEXT", "desktop-linux")
    monkeypatch.setenv("DOCKER_HOST", "tcp://wrong:2375")
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "existing"))
    monkeypatch.setenv("FORGE_PUBLISH_TOKEN", SECRET)
    monkeypatch.setenv("Docker_Auth_Config", "inherited-secret")

    def run(command, **kwargs):
        assert kwargs["check"] is False
        assert SECRET not in command
        env = {key.casefold(): value for key, value in kwargs["env"].items()}
        assert "forge_publish_token" not in env
        assert "docker_auth_config" not in env
        args = list(command[1:])
        if args[:1] == ["--config"]:
            directory = Path(args[1])
            assert directory.exists()
            credentials.append(directory)
            assert "docker_config" not in env
            assert json.loads((directory / "config.json").read_text()) == {
                "auths": {"forge-publish.invalid": {}}
            }
            args = args[2:]
        if args[:1] == ["--host"]:
            assert args[1] == "unix:///desktop.sock"
            assert "docker_host" not in env
            assert "docker_context" not in env
            args = args[2:]
        calls.append(args)
        if args[0] == "login":
            assert kwargs["input"] == SECRET + "\n"
            assert "--password-stdin" in args
        else:
            assert kwargs["input"] == ""
        if state["failure"] == " ".join(args[:2]) or state["failure"] == args[0]:
            return subprocess.CompletedProcess(command, 1, SECRET, SECRET)
        if args[:2] == ["context", "show"]:
            output = "desktop-linux"
        elif args[:2] == ["context", "inspect"]:
            assert args[-1] == "desktop-linux"
            output = "unix:///desktop.sock"
        elif args[:2] == ["image", "inspect"]:
            output = state["target"] if args[-1] == TARGET else IMAGE_ID
        elif args[:2] == ["image", "ls"]:
            output = state["target"]
        elif args[0] == "info":
            output = json.dumps(
                {
                    "InsecureRegistryCIDRs": ["127.0.0.0/8", "::1/128"],
                    "IndexConfigs": {"docker.io": {"Secure": True}},
                }
            )
        elif args[:2] == ["image", "tag"]:
            assert args[2:] == [IMAGE_ID, TARGET]
            state["target"] = IMAGE_ID
            output = ""
        elif args[:2] == ["image", "push"]:
            output = f"Release-1: digest: {DIGEST} size: 123"
        elif args[0] == "login":
            output = "Login Succeeded"
        else:
            raise AssertionError(args)
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(docker.subprocess, "run", run)
    response = Mock(status_code=404)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    remote = Mock(return_value=response)
    session = Mock(get=remote)
    session.__enter__ = Mock(return_value=session)
    session.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(docker, "create_session", Mock(return_value=session))
    return calls, credentials, state, remote, response


def publish(config, *, dry_run=False, allow_existing_tag=False):
    docker.publish(
        config,
        "source:1.0",
        "Renamed",
        "Release-1",
        dry_run=dry_run,
        allow_existing_tag=allow_existing_tag,
    )


def test_dry_run_no_credentials_or_writes(config, fake_docker, capsys):
    calls, credentials, state, remote, _ = fake_docker
    config.token = None
    publish(config, dry_run=True)
    assert [args[:2] for args in calls] == [
        ["context", "show"],
        ["context", "inspect"],
        ["image", "inspect"],
        ["image", "ls"],
    ]
    assert not credentials
    assert not state["target"]
    remote.assert_not_called()
    assert TARGET in capsys.readouterr().out


def test_publish_uses_isolated_config_and_preserves_daemon(config, fake_docker, capsys):
    calls, credentials, state, remote, _ = fake_docker
    publish(config)
    assert calls[-1] == ["image", "push", TARGET]
    assert state["target"] == IMAGE_ID
    assert credentials
    assert all(not path.exists() for path in credentials)
    remote.assert_called_once_with(
        "https://forge.example.com:8443/api/v1/packages/"
        "software/container/renamed/Release-1",
        auth=ANY,
        timeout=(10, 30),
        verify=True,
        allow_redirects=False,
        stream=True,
    )
    request = requests.Request("GET", "https://forge.example.com").prepare()
    auth = remote.call_args.kwargs["auth"]
    assert auth(request).headers["Authorization"] == f"token {SECRET}"
    output = capsys.readouterr().out
    assert DIGEST in output
    assert SECRET not in output


def test_existing_identical_local_tag_is_reused(config, fake_docker):
    calls, _, state, _, _ = fake_docker
    state["target"] = IMAGE_ID
    publish(config)
    assert not any(args[:2] == ["image", "tag"] for args in calls)


def test_local_conflict_prevents_authentication(config, fake_docker):
    calls, _, state, remote, _ = fake_docker
    state["target"] = OTHER_ID
    with pytest.raises(PackageError, match="another local image"):
        publish(config)
    remote.assert_not_called()
    assert not any(args[0] == "login" for args in calls)


@pytest.mark.parametrize("operation", ["login", "image tag", "image push"])
def test_failed_operation_cleans_credentials_and_redacts(
    config, fake_docker, operation, capsys
):
    calls, credentials, state, _, _ = fake_docker
    state["failure"] = operation
    with pytest.raises(PackageError) as error:
        publish(config)
    assert SECRET not in str(error.value)
    assert SECRET not in capsys.readouterr().out
    assert credentials
    assert all(not path.exists() for path in credentials)
    if operation != "image push":
        assert not any(args[:2] == ["image", "push"] for args in calls)


@pytest.mark.parametrize("status", [200, 301, 401, 403, 500])
def test_remote_conflict_or_error_prevents_login(config, fake_docker, status):
    calls, credentials, _, _, response = fake_docker
    response.status_code = status
    with pytest.raises(PackageError):
        publish(config)
    assert not credentials
    assert not any(args[0] == "login" for args in calls)


def test_remote_replacement_requires_explicit_consent(config, fake_docker):
    calls, _, _, _, response = fake_docker
    response.status_code = 200
    publish(config, allow_existing_tag=True)
    assert calls[-1] == ["image", "push", TARGET]


@pytest.mark.parametrize(
    ("exception", "message"),
    [
        (requests.RequestException, "Check registry connectivity and proxy settings"),
        (requests.Timeout, "Request timed out"),
        (
            requests.exceptions.SSLError,
            "TLS handshake or certificate validation failed",
        ),
        (OSError, "Check the configured TLS CA bundle"),
    ],
)
@pytest.mark.parametrize("allow_existing_tag", [False, True])
def test_remote_connection_failure_is_redacted(
    config, fake_docker, exception, message, allow_existing_tag
):
    calls, credentials, _, remote, _ = fake_docker
    remote.side_effect = exception(SECRET)
    with pytest.raises(PackageError, match=message) as error:
        publish(config, allow_existing_tag=allow_existing_tag)
    assert SECRET not in str(error.value)
    assert not credentials
    assert not any(args[0] == "login" for args in calls)
    assert not any(args[:2] == ["image", "push"] for args in calls)


@pytest.mark.parametrize(
    "policy",
    [
        {"InsecureRegistryCIDRs": ["10.0.0.0/8"], "IndexConfigs": {}},
        {
            "InsecureRegistryCIDRs": [],
            "IndexConfigs": {"forge.example.com:8443": {"Secure": False}},
        },
        {"InsecureRegistryCIDRs": [], "IndexConfigs": None},
        {},
    ],
)
def test_unsafe_registry_policy(config, policy):
    client = Mock()
    client.run.return_value = json.dumps(policy)
    with pytest.raises(PackageError):
        docker._require_secure_registry(
            client, docker.plan(config, "source:1", None, None)
        )


def test_loopback_registry_is_refused(config, fake_docker, monkeypatch):
    _, credentials, _, remote, _ = fake_docker
    monkeypatch.setattr(
        docker.socket, "getaddrinfo", lambda *_: [(2, 1, 6, "", ("127.0.0.1", 0))]
    )
    with pytest.raises(PackageError, match="loopback"):
        publish(config)
    remote.assert_not_called()
    assert not credentials


def test_docker_cli_not_installed(monkeypatch):
    monkeypatch.setattr(docker.shutil, "which", lambda _: None)
    with pytest.raises(PackageError, match="not installed"):
        docker._local_cli()


@pytest.mark.parametrize(
    "host", ["tcp://remote:2376", "ssh://remote", "npipe:////remote/pipe/docker"]
)
def test_remote_docker_context_refused(monkeypatch, host):
    monkeypatch.setattr(docker.shutil, "which", lambda _: "docker")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", host)
    with pytest.raises(PackageError, match="local Unix socket"):
        docker._local_cli()


def test_windows_named_pipe_is_preserved(monkeypatch):
    monkeypatch.setattr(docker.shutil, "which", lambda _: "docker.exe")
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", "npipe:////./pipe/dockerDesktopLinuxEngine")
    selected = docker._local_cli()
    assert selected.host == "npipe:////./pipe/dockerDesktopLinuxEngine"
    assert "DOCKER_HOST" not in selected.environment


def test_cli_dry_run_does_not_load_token(config, fake_docker, monkeypatch):
    load_config = Mock(return_value=config)
    monkeypatch.setattr(cli, "load_config", load_config)
    result = CliRunner().invoke(
        cli.main,
        [
            "docker",
            "source:1.0",
            "--package",
            "renamed",
            "--version",
            "Release-1",
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    load_config.assert_called_once_with(require_token=False)
    assert TARGET in result.output


def test_cli_reports_failure_without_traceback(config, monkeypatch):
    monkeypatch.setattr(cli, "load_config", lambda **_: config)
    result = CliRunner().invoke(cli.main, ["docker", "app:latest", "--dry-run"])
    assert result.exit_code == 1
    assert "latest is never implicit" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize("token", [None, "", "line\nbreak", "line\rbreak"])
def test_invalid_token_prevents_network_calls(config, fake_docker, token):
    config.token = token
    _, credentials, _, remote, _ = fake_docker
    with pytest.raises(PackageError, match="token"):
        publish(config)
    remote.assert_not_called()
    assert not credentials


def test_missing_source_prevents_authentication(config, fake_docker):
    calls, credentials, state, remote, _ = fake_docker
    state["failure"] = "image inspect"
    with pytest.raises(PackageError, match="image inspection"):
        publish(config)
    assert not credentials
    remote.assert_not_called()
    assert not any(args[0] == "login" for args in calls)


def test_invalid_inspection_result_is_rejected():
    client = Mock()
    client.run.return_value = "invalid"
    with pytest.raises(PackageError, match="single valid image ID"):
        docker._image_id(client, "app:1")


def test_docker_execution_failure_redacts_os_error(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError(SECRET)

    monkeypatch.setattr(docker.subprocess, "run", fail)
    client = docker.DockerCLI("docker", {})
    with pytest.raises(PackageError, match="Unable to execute Docker") as error:
        client.run(["info"], operation="info")
    assert SECRET not in str(error.value)


def test_dns_failure_prevents_authentication(config, fake_docker, monkeypatch):
    def fail(*args):
        raise OSError("DNS failed")

    monkeypatch.setattr(docker.socket, "getaddrinfo", fail)
    _, credentials, _, remote, _ = fake_docker
    with pytest.raises(PackageError, match="resolve"):
        publish(config)
    remote.assert_not_called()
    assert not credentials


def test_explicit_insecure_does_not_disable_docker_remote_collision_guard(
    config, fake_docker
):
    calls, credentials, _, remote, response = fake_docker
    config.tls = TLSPolicy(insecure=True)
    response.status_code = 200
    with pytest.raises(PackageError, match="already exists"):
        publish(config)
    assert remote.call_args.kwargs["verify"] is False
    assert not credentials
    assert not any(args[0] == "login" for args in calls)


def test_explicit_insecure_does_not_allow_insecure_daemon(
    config, fake_docker, monkeypatch
):
    calls, credentials, _, remote, _ = fake_docker
    config.tls = TLSPolicy(insecure=True)
    monkeypatch.setattr(
        docker.socket, "getaddrinfo", lambda *_: [(2, 1, 6, "", ("127.0.0.1", 0))]
    )
    with pytest.raises(PackageError, match="loopback"):
        publish(config)
    remote.assert_not_called()
    assert not credentials
    assert not any(args[0] == "login" for args in calls)


def test_explicit_ca_bundle_reaches_remote_preflight(config, fake_docker):
    _, _, _, remote, _ = fake_docker
    bundle = Path(certifi.where())
    config.tls = TLSPolicy(ca_bundle=bundle)
    publish(config)
    assert remote.call_args.kwargs["verify"] == str(bundle.resolve())
