from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import certifi
import pytest
from click.testing import CliRunner
from test_docker_archive import CONFIG_ID, SOURCE, make_files, pack

from forge_publish import cli
from forge_publish.config import Config
from forge_publish.errors import PackageError
from forge_publish.publishers import docker, docker_batch
from forge_publish.tls import TLSPolicy

REGISTRY = "forge.example.com:8443"
FIRST = f"{REGISTRY}/software/api:1.0"
SECOND = f"{REGISTRY}/software/worker:2.0"
THIRD = f"{REGISTRY}/software/broker:3.0"
DIGEST = "sha256:" + "d" * 64
SECRET = "batch-secret"


def entry(source, package, version):
    return (
        "[[images]]\n"
        f"source = '{source}'\n"
        f"package = '{package}'\n"
        f"version = '{version}'\n"
    )


def archive_entry(path="renamed release.tar", source=None):
    value = f"[[images]]\narchive = '{path}'\npackage = 'worker'\nversion = '2.0'\n"
    if source is not None:
        value += f"source = '{source}'\n"
    return value


@pytest.fixture
def config():
    return Config(f"https://{REGISTRY}", "Software", "user")


@pytest.fixture
def manifest(tmp_path):
    path = tmp_path / "images.toml"
    archive = tmp_path / "renamed release.tar"
    archive.write_bytes(pack(make_files()).getvalue())
    path.write_text(
        entry("api:1.0", "api", "1.0")
        + archive_entry()
        + entry("broker:3.0", "broker", "3.0"),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def daemon(monkeypatch):
    client = docker.DockerCLI("docker", {"DOCKER_CONFIG": "original"})
    monkeypatch.setattr(docker, "_local_cli", lambda: client)
    token = Mock(return_value=SECRET)
    monkeypatch.setattr(docker_batch, "resolve_token", token)
    secure = Mock()
    remote = Mock()
    monkeypatch.setattr(docker, "_require_secure_registry", secure)
    monkeypatch.setattr(docker, "_check_remote_tag", remote)
    calls = []
    directories = []
    state = {
        "tags": {"api:1.0": CONFIG_ID, "broker:3.0": CONFIG_ID},
        "failure": None,
        "change": False,
    }

    def run(self, arguments, *, operation, password=None, stream=None):
        calls.append((operation, arguments))
        if self.config_dir is not None:
            directories.append(self.config_dir)
            assert "DOCKER_CONFIG" not in self.environment
            assert (self.config_dir / "config.json").is_file()
        if operation == "local target inspection":
            return state["tags"].get(arguments[-1], "")
        if operation == "image inspection":
            if state["change"] and self.config_dir is not None:
                return "sha256:" + "e" * 64
            return state["tags"].get(arguments[-1], "")
        if operation == "login":
            assert password == SECRET
            return ""
        if operation == "load":
            assert stream is not None
            assert stream.tell() == 0
            assert stream.read(512)
            state["tags"][SOURCE] = CONFIG_ID
            return ""
        if operation == "tag":
            state["tags"][arguments[-1]] = arguments[-2]
            return ""
        if operation == "push":
            if arguments[-1] == state["failure"]:
                raise PackageError("Docker push failed.")
            return f"release: digest: {DIGEST} size: 123"
        raise AssertionError(operation)

    monkeypatch.setattr(docker.DockerCLI, "run", run)
    return calls, directories, state, token, remote, secure


@pytest.mark.parametrize(
    "content",
    [
        "",
        "images = []",
        "images = 'invalid'",
        "images = [{}]",
        "[[images]]\nsource = 'app:1'\npackage = 'app'",
        "[[images]]\narchive = 'app.tar'\nversion = '1'",
        "[[images]]\npackage = 'app'\nversion = '1'",
        "[[images]]\nsource = 'app:1'\npackage = 'app'\nversion = 1",
        "[[images]]\nsource = 'app:1'\npackage = ''\nversion = '1'",
        entry("app:1", "app", "1") + "token = 'secret'",
        "registry = 'wrong'\n" + entry("app:1", "app", "1"),
    ],
)
def test_invalid_manifest(content, tmp_path):
    path = tmp_path / "manifest.toml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(PackageError):
        docker_batch.read_manifest(path)


def test_manifest_limits(tmp_path, monkeypatch):
    path = tmp_path / "manifest.toml"
    path.write_text(entry("app:1", "app", "1") * 2, encoding="utf-8")
    monkeypatch.setattr(docker_batch, "MAX_IMAGES", 1)
    with pytest.raises(PackageError, match="entries"):
        docker_batch.read_manifest(path)
    monkeypatch.setattr(docker_batch, "MAX_MANIFEST", 1)
    with pytest.raises(PackageError, match="size limit"):
        docker_batch.read_manifest(path)


@pytest.mark.parametrize(
    "relative", ["nested/renamed release.tar", "renamed release.tar"]
)
def test_relative_archive_path(tmp_path, relative, monkeypatch):
    folder = tmp_path / "manifest folder"
    folder.mkdir()
    path = folder / "release.toml"
    native = str(Path(relative))
    path.write_text(archive_entry(native, SOURCE), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    items = docker_batch.read_manifest(Path("manifest folder") / "release.toml")
    assert items[0].archive == folder / native
    assert items[0].source == SOURCE


def test_mixed_dry_run(config, manifest, daemon, capsys):
    calls, directories, state, token, remote, secure = daemon
    docker_batch.publish(config, manifest, dry_run=True)
    assert not directories
    assert SOURCE not in state["tags"]
    assert {operation for operation, _ in calls} <= {
        "image inspection",
        "local target inspection",
    }
    token.assert_not_called()
    remote.assert_not_called()
    secure.assert_not_called()
    output = capsys.readouterr().out
    for target in (FIRST, SECOND, THIRD):
        assert target in output
    assert "renamed release.tar" in output


def test_batch_single_login_and_cleanup(config, manifest, daemon, capsys):
    calls, directories, state, token, remote, _ = daemon
    docker_batch.publish(config, manifest, dry_run=False)
    assert [op for op, _ in calls].count("login") == 1
    assert [op for op, _ in calls].count("load") == 1
    assert [args[-1] for op, args in calls if op == "push"] == [
        FIRST,
        SECOND,
        THIRD,
    ]
    assert all(state["tags"][target] == CONFIG_ID for target in (FIRST, SECOND, THIRD))
    token.assert_called_once_with(config)
    assert remote.call_count == 6
    assert len(set(directories)) == 1
    assert all(not directory.exists() for directory in directories)
    output = capsys.readouterr().out
    assert SECRET not in output
    assert output.count(DIGEST) == 3
    assert f"success: {FIRST}" in output
    assert f"success: {SECOND}" in output
    assert f"success: {THIRD}" in output


def test_middle_failure_stops_and_keeps_first(config, manifest, daemon, capsys):
    calls, directories, state, _, _, _ = daemon
    state["failure"] = SECOND
    with pytest.raises(PackageError, match="push failed"):
        docker_batch.publish(config, manifest, dry_run=False)
    assert [args[-1] for op, args in calls if op == "push"] == [FIRST, SECOND]
    assert FIRST in state["tags"]
    assert THIRD not in state["tags"]
    assert all(not directory.exists() for directory in directories)
    output = capsys.readouterr().out
    assert f"success: {FIRST}" in output
    assert f"failed: {SECOND}" in output
    assert f"not attempted: {THIRD}" in output
    assert SECRET not in output


def test_remote_conflict_prevents_all_mutation(config, manifest, daemon, capsys):
    calls, directories, _, _, remote, _ = daemon
    remote.side_effect = [None, PackageError("remote exists")]
    with pytest.raises(PackageError, match="remote exists"):
        docker_batch.publish(config, manifest, dry_run=False)
    assert not directories
    assert all(op not in {"load", "tag", "push", "login"} for op, _ in calls)
    assert capsys.readouterr().out.count("not attempted:") == 3


@pytest.mark.parametrize(
    "extra, message",
    [
        (entry("broker:3.0", "API", "1.0"), "Duplicate"),
        (archive_entry("missing.tar"), "regular file"),
        (archive_entry(source="missing:1"), "not in the archive"),
        (archive_entry(), "Duplicate"),
    ],
)
def test_invalid_plan_never_authenticates(config, manifest, daemon, extra, message):
    calls, directories, _, token, remote, _ = daemon
    with manifest.open("a", encoding="utf-8") as file:
        file.write(extra)
    with pytest.raises(PackageError, match=message):
        docker_batch.publish(config, manifest, dry_run=False)
    token.assert_not_called()
    remote.assert_not_called()
    assert not directories
    assert all(op not in {"load", "tag", "push", "login"} for op, _ in calls)


def test_cross_entry_archive_alias_conflict(config, manifest, daemon):
    _, _, _, token, _, _ = daemon
    second_archive = manifest.parent / "other.tar"
    second_archive.write_bytes(
        pack(make_files(("docker.io/library/app:Release-1",))).getvalue()
    )
    with manifest.open("a", encoding="utf-8") as file:
        file.write(archive_entry("other.tar").replace("'worker'", "'other'"))
    with pytest.raises(PackageError, match="Cross-entry"):
        docker_batch.publish(config, manifest, dry_run=False)
    token.assert_not_called()


def test_source_changed_after_preflight(config, manifest, daemon, capsys):
    calls, _, state, _, _, _ = daemon
    state["change"] = True
    with pytest.raises(PackageError, match="source image changed"):
        docker_batch.publish(config, manifest, dry_run=False)
    assert all(op != "push" for op, _ in calls)
    assert f"failed: {FIRST}" in capsys.readouterr().out


def test_cli_nonzero_and_summary(config, manifest, daemon, monkeypatch):
    _, _, state, _, _, _ = daemon
    state["failure"] = SECOND
    load = Mock(return_value=config)
    monkeypatch.setattr(cli, "load_config", load)
    result = CliRunner().invoke(cli.main, ["docker", "--manifest", str(manifest)])
    assert result.exit_code == 1
    assert f"failed: {SECOND}" in result.output
    assert f"not attempted: {THIRD}" in result.output
    load.assert_called_once_with(require_token=False)


@pytest.mark.parametrize(
    "options",
    [["api:1.0"], ["--source", SOURCE], ["--package", "api"], ["--version", "1"]],
)
def test_cli_rejects_mixed_modes(manifest, monkeypatch, options):
    load = Mock()
    monkeypatch.setattr(cli, "load_config", load)
    result = CliRunner().invoke(
        cli.main, ["docker", "--manifest", str(manifest), *options]
    )
    assert result.exit_code == 2
    load.assert_not_called()


def test_cross_entry_destination_source_conflict(config):
    first = docker_batch.PreparedImage(
        docker.plan(config, "api:1.0", "api", "1.0"), CONFIG_ID
    )
    second = docker_batch.PreparedImage(
        docker.plan(config, FIRST, "other", "2.0"), CONFIG_ID
    )
    images = [first, second]
    with pytest.raises(PackageError, match="Cross-entry"):
        docker_batch._check_conflicts(images)


def test_full_image_id_has_no_source_tag(config):
    publication = docker.plan(config, CONFIG_ID, "api", "1.0")
    image = docker_batch.PreparedImage(publication, CONFIG_ID)
    assert not image.reads()


@pytest.mark.parametrize("insecure", [True, False])
def test_manifest_tls_policy_reaches_every_remote_check(
    config, manifest, daemon, monkeypatch, insecure
):
    _, _, _, token, remote, _ = daemon
    load = Mock(return_value=config)
    monkeypatch.setattr(cli, "load_config", load)
    options = ["--insecure"] if insecure else ["--ca-bundle", certifi.where()]
    result = CliRunner().invoke(
        cli.main, [*options, "docker", "--manifest", str(manifest)]
    )
    assert result.exit_code == 0, result.output
    assert token.call_count == 1
    assert remote.call_count == 6
    expected = TLSPolicy(
        insecure=insecure,
        ca_bundle=None if insecure else Path(certifi.where()),
    )
    assert config.tls == expected
    assert all(call.args[0].tls == expected for call in remote.call_args_list)


def test_manifest_conflicting_tls_options_do_not_load_config(manifest, monkeypatch):
    load = Mock()
    monkeypatch.setattr(cli, "load_config", load)
    result = CliRunner().invoke(
        cli.main,
        [
            "--insecure",
            "docker",
            "--manifest",
            str(manifest),
            "--ca-bundle",
            certifi.where(),
        ],
    )
    assert result.exit_code == 1
    assert "mutually exclusive" in result.output
    load.assert_not_called()
