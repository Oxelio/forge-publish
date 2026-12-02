from __future__ import annotations

import hashlib
import io
import json
import tarfile
from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from forge_publish import cli
from forge_publish.config import Config
from forge_publish.errors import PackageError
from forge_publish.publishers import docker, docker_archive


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value).encode("utf-8")


CONFIG = encode({"architecture": "amd64", "os": "linux", "rootfs": {"type": "layers"}})
CONFIG_ID = "sha256:" + digest(CONFIG)
LAYER = b"fixture layer"
LAYER_PATH = "blobs/sha256/" + digest(LAYER)
CONFIG_PATH = "blobs/sha256/" + digest(CONFIG)
SOURCE = "app:Release-1"
ALIAS = "app-alias:1.0"
TARGET = "forge.example.com:8443/software/renamed:2.0"


def make_files(tags=(SOURCE,), *, hybrid=False):
    files = {
        CONFIG_PATH: CONFIG,
        LAYER_PATH: LAYER,
        "manifest.json": encode(
            [{"Config": CONFIG_PATH, "RepoTags": list(tags), "Layers": [LAYER_PATH]}]
        ),
    }
    if hybrid:
        manifest = encode(
            {
                "schemaVersion": 2,
                "config": {"digest": CONFIG_ID, "size": len(CONFIG)},
                "layers": [{"digest": "sha256:" + digest(LAYER), "size": len(LAYER)}],
            }
        )
        manifest_id = "sha256:" + digest(manifest)
        files["blobs/sha256/" + digest(manifest)] = manifest
        files["oci-layout"] = encode({"imageLayoutVersion": "1.0.0"})
        files["index.json"] = encode(
            {
                "schemaVersion": 2,
                "manifests": [
                    {
                        "mediaType": "application/vnd.oci.image.manifest.v1+json",
                        "digest": manifest_id,
                        "size": len(manifest),
                        "annotations": {
                            "io.containerd.image.name": f"docker.io/library/{tag}",
                            "org.opencontainers.image.ref.name": tag.rsplit(":", 1)[1],
                        },
                    }
                    for tag in tags
                ],
            }
        )
    return files


def pack(files, *, extra=None):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        if extra is not None:
            archive.addfile(extra)
    stream.seek(0)
    return stream


def test_single_image_and_alias_selection():
    archive = docker_archive.inspect(pack(make_files()))
    selected = archive.select(None)
    assert selected.reference == SOURCE
    assert selected.config_id == CONFIG_ID
    assert selected.matches(CONFIG_ID)
    assert not selected.matches("sha256:" + "f" * 64)
    assert archive.select("docker.io/library/app:Release-1") == selected


def test_legacy_config_file_and_layer_paths():
    files = make_files()
    config_name = digest(CONFIG) + ".json"
    layer_name = digest(LAYER) + "/layer.tar"
    files[config_name] = files.pop(CONFIG_PATH)
    files[layer_name] = files.pop(LAYER_PATH)
    files["manifest.json"] = encode(
        [{"Config": config_name, "RepoTags": [SOURCE], "Layers": [layer_name]}]
    )
    files["repositories"] = encode({"app": {"Release-1": digest(LAYER)}})
    assert docker_archive.inspect(pack(files)).select(None).config_id == CONFIG_ID


def test_hybrid_archive_supports_both_image_store_ids():
    files = make_files((SOURCE, ALIAS), hybrid=True)
    contents = docker_archive.inspect(pack(files))
    selected = contents.select(SOURCE)
    manifest_id = json.loads(files["index.json"])["manifests"][0]["digest"]
    assert selected.matches(CONFIG_ID)
    assert selected.matches(manifest_id)
    assert contents.select(ALIAS).manifest_id == manifest_id


def test_ambiguous_archive_requires_explicit_source():
    contents = docker_archive.inspect(pack(make_files((SOURCE, ALIAS))))
    with pytest.raises(PackageError, match="multiple image tags"):
        contents.select(None)
    assert contents.select(ALIAS).reference == ALIAS
    with pytest.raises(PackageError, match="not in the archive"):
        contents.select("missing:1")


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("app:1", "docker.io/library/app:1"),
        ("library/app:1", "docker.io/library/app:1"),
        ("index.docker.io/library/app:1", "docker.io/library/app:1"),
        ("team/app:1", "docker.io/team/app:1"),
        ("localhost:5000/team/app:RC", "localhost:5000/team/app:RC"),
    ],
)
def test_reference_normalization(reference, expected):
    assert docker_archive.canonical_reference(reference) == expected


@pytest.mark.parametrize(
    "reference",
    [
        "app",
        "app:é",
        "../app:1",
        "app:-x",
        "Team/app:1",
        "a//b:1",
        "registry.example:١٢٣/app:1",
    ],
)
def test_invalid_references(reference):
    with pytest.raises(PackageError):
        docker_archive.canonical_reference(reference)


@pytest.mark.parametrize(
    "tags", [(), ("app:1", "docker.io/library/app:1"), ("app",), ("app:é",)]
)
def test_invalid_tags(tags):
    stream = pack(make_files(tags))
    with pytest.raises(PackageError):
        docker_archive.inspect(stream)


@pytest.mark.parametrize("name", ["manifest.json", CONFIG_PATH, LAYER_PATH])
def test_missing_members(name):
    files = make_files()
    del files[name]
    stream = pack(files)
    with pytest.raises(PackageError, match="missing"):
        docker_archive.inspect(stream)


def test_invalid_json_and_duplicate_keys():
    for value in (b"{", b'[{"RepoTags":[],"repotags":[]} ]'):
        files = make_files()
        files["manifest.json"] = value
        stream = pack(files)
        with pytest.raises(PackageError):
            docker_archive.inspect(stream)


def test_config_digest_mismatch():
    files = make_files()
    files[CONFIG_PATH] = b'{"rootfs":{}}'
    stream = pack(files)
    with pytest.raises(PackageError, match="digest"):
        docker_archive.inspect(stream)


def test_truncated_and_trailing_data():
    raw = pack(make_files()).getvalue()
    for data in (raw[:700], raw[:512], raw + b"hidden"):
        stream = io.BytesIO(data)
        with pytest.raises(PackageError):
            docker_archive.inspect(stream)


def test_rejects_duplicate_and_unexpected_tar_members():
    duplicate = tarfile.TarInfo("manifest.json")
    traversal = tarfile.TarInfo("../manifest.json")
    for entry in (duplicate, traversal):
        stream = pack(make_files(), extra=entry)
        with pytest.raises(PackageError):
            docker_archive.inspect(stream)


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.XHDTYPE])
def test_rejects_links_and_extended_headers(kind):
    entry = tarfile.TarInfo("repositories")
    entry.type = kind
    entry.linkname = CONFIG_PATH
    stream = pack(make_files(), extra=entry)
    with pytest.raises(PackageError):
        docker_archive.inspect(stream)


def test_rejects_unexpected_legacy_repository_tag():
    files = make_files()
    files["repositories"] = encode({"other": {"1": digest(LAYER)}})
    stream = pack(files)
    with pytest.raises(PackageError, match="absent"):
        docker_archive.inspect(stream)


def test_rejects_extra_oci_index_tag():
    files = make_files(hybrid=True)
    index = json.loads(files["index.json"])
    index["manifests"][0]["annotations"]["io.containerd.image.name"] = "other:Release-1"
    files["index.json"] = encode(index)
    stream = pack(files)
    with pytest.raises(PackageError, match="tags do not match"):
        docker_archive.inspect(stream)


def test_rejects_multi_platform_index():
    files = make_files(hybrid=True)
    index = json.loads(files["index.json"])
    index["manifests"][0]["mediaType"] = "application/vnd.oci.image.index.v1+json"
    files["index.json"] = encode(index)
    stream = pack(files)
    with pytest.raises(PackageError, match="multi-platform"):
        docker_archive.inspect(stream)


def test_metadata_limit(monkeypatch):
    monkeypatch.setattr(docker_archive, "MAX_METADATA", 8)
    stream = pack(make_files())
    with pytest.raises(PackageError, match="size limit"):
        docker_archive.inspect(stream)


def test_total_metadata_limit(monkeypatch):
    files = make_files()
    limit = len(files["manifest.json"]) + len(CONFIG) - 1
    monkeypatch.setattr(docker_archive, "MAX_TOTAL_METADATA", limit)
    stream = pack(files)
    with pytest.raises(PackageError, match="size limit"):
        docker_archive.inspect(stream)


def test_member_limit(monkeypatch):
    monkeypatch.setattr(docker_archive, "MAX_MEMBERS", 1)
    stream = pack(make_files())
    with pytest.raises(PackageError, match="too many"):
        docker_archive.inspect(stream)


@pytest.fixture
def config():
    return Config("https://forge.example.com:8443", "Software", "user", "secret")


@pytest.fixture
def archive_path(tmp_path):
    path = tmp_path / "renamed release.tar"
    path.write_bytes(pack(make_files((SOURCE, ALIAS))).getvalue())
    return path


@pytest.fixture
def daemon(monkeypatch):
    client = Mock(spec=docker.DockerCLI)
    remote = Mock(return_value="secret")
    push = Mock()
    state = {"collision": None, "fail_load": False, "wrong_id": False}
    monkeypatch.setattr(docker, "_local_cli", lambda: client)
    monkeypatch.setattr(docker, "_preflight_remote", remote)
    monkeypatch.setattr(docker, "_push", push)

    def run(arguments, **kwargs):
        operation = kwargs["operation"]
        if operation == "local target inspection":
            reference = docker_archive.canonical_reference(arguments[-1])
            return CONFIG_ID if reference == state["collision"] else ""
        if operation == "load":
            stream = kwargs["stream"]
            assert stream.tell() == 0
            assert stream.read(512)
            if state["fail_load"]:
                raise PackageError("load failed")
            return ""
        if operation == "image inspection":
            if state["wrong_id"] and arguments[-1] == ALIAS:
                return "sha256:" + "f" * 64
            return CONFIG_ID
        raise AssertionError(arguments)

    client.run.side_effect = run
    return client, remote, push, state


def publish(config, archive_path, *, dry_run=False, source=SOURCE):
    docker.publish_archive(
        config,
        archive_path,
        source,
        "renamed",
        "2.0",
        dry_run=dry_run,
    )


def test_dry_run_does_not_load_or_authenticate(config, archive_path, daemon, capsys):
    client, remote, push, _ = daemon
    config.token = None
    publish(config, archive_path, dry_run=True)
    assert all(
        call.kwargs["operation"] == "local target inspection"
        for call in client.run.call_args_list
    )
    remote.assert_not_called()
    push.assert_not_called()
    output = capsys.readouterr().out
    assert SOURCE in output
    assert TARGET in output
    assert "renamed release.tar" in output


def test_publish_archive_uses_existing_pipeline(config, archive_path, daemon):
    client, remote, push, _ = daemon
    publish(config, archive_path)
    remote.assert_called_once()
    push.assert_called_once()
    assert push.call_args.args[1] is client
    assert push.call_args.args[2].target == TARGET
    assert push.call_args.args[3] == CONFIG_ID
    operations = [call.kwargs["operation"] for call in client.run.call_args_list]
    assert operations.count("load") == 1
    assert operations.count("image inspection") == 2


@pytest.mark.parametrize("collision", [SOURCE, ALIAS, TARGET])
def test_all_local_tags_are_checked(config, archive_path, daemon, collision):
    client, remote, push, state = daemon
    state["collision"] = docker_archive.canonical_reference(collision)
    with pytest.raises(PackageError, match="existing local tag"):
        publish(config, archive_path)
    assert all(call.kwargs["operation"] != "load" for call in client.run.call_args_list)
    remote.assert_not_called()
    push.assert_not_called()


def test_failed_load_never_pushes(config, archive_path, daemon):
    _, _, push, state = daemon
    state["fail_load"] = True
    with pytest.raises(PackageError, match="partially loaded"):
        publish(config, archive_path)
    push.assert_not_called()


def test_mismatched_non_selected_tag_never_pushes(config, archive_path, daemon):
    _, _, push, state = daemon
    state["wrong_id"] = True
    with pytest.raises(PackageError, match="identity does not match"):
        publish(config, archive_path)
    push.assert_not_called()


def test_missing_archive(config, tmp_path):
    missing = tmp_path / "missing.tar"
    with pytest.raises(PackageError, match="regular file"):
        publish(config, missing)


def test_archive_cli_path_with_spaces(config, archive_path, daemon, monkeypatch):
    load_config = Mock(return_value=config)
    monkeypatch.setattr(cli, "load_config", load_config)
    result = CliRunner().invoke(
        cli.main,
        ["docker", "--archive", str(archive_path), "--source", SOURCE, "--dry-run"],
    )
    assert result.exit_code == 0, result.output
    load_config.assert_called_once_with(require_token=False)
    assert SOURCE in result.output


@pytest.mark.parametrize(
    "arguments", [[], ["--source", SOURCE], [SOURCE, "--source", SOURCE]]
)
def test_cli_rejects_invalid_input_modes(arguments, monkeypatch):
    load_config = Mock()
    monkeypatch.setattr(cli, "load_config", load_config)
    result = CliRunner().invoke(cli.main, ["docker", *arguments])
    assert result.exit_code == 2
    load_config.assert_not_called()


def test_cli_rejects_positional_and_archive(archive_path, monkeypatch):
    load_config = Mock()
    monkeypatch.setattr(cli, "load_config", load_config)
    result = CliRunner().invoke(
        cli.main, ["docker", SOURCE, "--archive", str(archive_path)]
    )
    assert result.exit_code == 2
    load_config.assert_not_called()


def test_docker_cli_streams_archive(monkeypatch, archive_path):
    run = Mock()
    run.return_value.returncode = 0
    run.return_value.stdout = ""
    monkeypatch.setattr(docker.subprocess, "run", run)
    client = docker.DockerCLI("docker", {}, host="unix:///docker.sock")
    with archive_path.open("rb") as stream:
        client.run(["image", "load", "--quiet"], operation="load", stream=stream)
        assert run.call_args.kwargs["stdin"] is stream
        assert run.call_args.kwargs["input"] is None


@pytest.mark.parametrize(
    "manifest",
    [
        {},
        [],
        [None],
        [{"Config": "unknown.json", "Layers": [], "RepoTags": [SOURCE]}],
        [{"Config": CONFIG_PATH, "Layers": None, "RepoTags": [SOURCE]}],
        [{"Config": CONFIG_PATH, "Layers": [], "RepoTags": [None]}],
    ],
)
def test_invalid_manifest_shape(manifest):
    files = make_files()
    files["manifest.json"] = encode(manifest)
    stream = pack(files)
    with pytest.raises(PackageError):
        docker_archive.inspect(stream)


def test_invalid_configuration_shape():
    files = make_files()
    config = b"{}"
    name = "blobs/sha256/" + digest(config)
    files[name] = config
    files["manifest.json"] = encode(
        [{"Config": name, "RepoTags": [SOURCE], "Layers": [LAYER_PATH]}]
    )
    stream = pack(files)
    with pytest.raises(PackageError, match="root filesystem"):
        docker_archive.inspect(stream)


def test_archive_tag_limit(monkeypatch):
    monkeypatch.setattr(docker_archive, "MAX_TAGS", 1)
    stream = pack(make_files((SOURCE, ALIAS)))
    with pytest.raises(PackageError, match="too many tags"):
        docker_archive.inspect(stream)


@pytest.mark.parametrize("name", ["oci-layout", "index.json"])
def test_hybrid_requires_both_metadata_files(name):
    files = make_files(hybrid=True)
    del files[name]
    stream = pack(files)
    with pytest.raises(PackageError, match="missing"):
        docker_archive.inspect(stream)


def test_pure_oci_layout_rejected():
    files = make_files(hybrid=True)
    del files["manifest.json"]
    stream = pack(files)
    with pytest.raises(PackageError, match="missing"):
        docker_archive.inspect(stream)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("size", -1),
        ("size", True),
        ("digest", "sha512:abcd"),
        ("mediaType", []),
    ],
)
def test_invalid_oci_descriptor(field, value):
    files = make_files(hybrid=True)
    index = json.loads(files["index.json"])
    index["manifests"][0][field] = value
    files["index.json"] = encode(index)
    stream = pack(files)
    with pytest.raises(PackageError):
        docker_archive.inspect(stream)


def test_missing_oci_index_tag():
    files = make_files((SOURCE, ALIAS), hybrid=True)
    index = json.loads(files["index.json"])
    index["manifests"].pop()
    files["index.json"] = encode(index)
    stream = pack(files)
    with pytest.raises(PackageError, match="different tags"):
        docker_archive.inspect(stream)


def test_valid_tar_directory():
    entry = tarfile.TarInfo("blobs/sha256/")
    entry.type = tarfile.DIRTYPE
    contents = docker_archive.inspect(pack(make_files(), extra=entry))
    assert contents.select(None).reference == SOURCE


def test_unexpected_tar_directory():
    entry = tarfile.TarInfo("unexpected/")
    entry.type = tarfile.DIRTYPE
    stream = pack(make_files(), extra=entry)
    with pytest.raises(PackageError, match="unsupported tar directory"):
        docker_archive.inspect(stream)


def test_destination_conflicting_with_other_archive_tag(config, daemon, tmp_path):
    conflicting_tag = TARGET
    path = tmp_path / "conflict.tar"
    path.write_bytes(pack(make_files((SOURCE, conflicting_tag))).getvalue())
    client, remote, push, _ = daemon
    with pytest.raises(PackageError, match="another embedded"):
        publish(config, path)
    client.run.assert_not_called()
    remote.assert_not_called()
    push.assert_not_called()


def test_remote_failure_prevents_load(config, archive_path, daemon):
    client, remote, push, _ = daemon
    remote.side_effect = PackageError("remote error")
    with pytest.raises(PackageError, match="remote error"):
        publish(config, archive_path)
    assert all(call.kwargs["operation"] != "load" for call in client.run.call_args_list)
    push.assert_not_called()


def test_changed_archive_before_load_prevents_push(config, archive_path, daemon):
    client, remote, push, _ = daemon

    def change_file(*args, **kwargs):
        with archive_path.open("ab") as stream:
            stream.write(b"changed")
        return "secret"

    remote.side_effect = change_file
    with pytest.raises(PackageError, match="changed"):
        publish(config, archive_path)
    assert all(call.kwargs["operation"] != "load" for call in client.run.call_args_list)
    push.assert_not_called()
