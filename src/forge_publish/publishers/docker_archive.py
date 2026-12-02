from __future__ import annotations

import hashlib
import json
import re
import tarfile
from dataclasses import dataclass
from typing import Any, BinaryIO

from ..errors import PackageError

BLOCK = 512
MAX_MEMBERS = 4096
MAX_METADATA = 4 * 1024 * 1024
MAX_TOTAL_METADATA = 32 * 1024 * 1024
MAX_TAGS = 512
MAX_PADDING = 1024 * 1024
_DEFAULT_REGISTRY = "docker.io"
_HEX = r"[a-f0-9]{64}"
_DIGEST = re.compile(rf"sha256:{_HEX}")
_CONFIG = re.compile(rf"(?:blobs/sha256/({_HEX})|({_HEX})\.json)")
_FILE = re.compile(
    rf"(?:manifest\.json|index\.json|oci-layout|repositories|{_HEX}\.json|"
    rf"{_HEX}/(?:layer\.tar|json|VERSION)|blobs/sha256/{_HEX})"
)
_DIRECTORY = re.compile(rf"(?:blobs|blobs/sha256|{_HEX})")
_COMPONENT = re.compile(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*")
_TAG = re.compile(r"\w[\w.-]{0,127}", re.ASCII)
_REGISTRY = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?(?::\d{1,5})?", re.ASCII)
_MANIFEST_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}


def _invalid(message: str) -> PackageError:
    return PackageError(f"Invalid or unsupported Docker save archive: {message}")


def canonical_reference(reference: str) -> str:
    name, separator, tag = reference.rpartition(":")
    if not separator or not _TAG.fullmatch(tag):
        raise _invalid("an explicit ASCII image tag is required.")
    parts = name.split("/")
    registry = _DEFAULT_REGISTRY
    first = parts[0]
    if len(parts) > 1 and ("." in first or ":" in first or first == "localhost"):
        registry = parts.pop(0)
        if not _REGISTRY.fullmatch(registry):
            raise _invalid("invalid image registry.")
    if registry == "index.docker.io":
        registry = _DEFAULT_REGISTRY
    if registry == _DEFAULT_REGISTRY and len(parts) == 1:
        parts.insert(0, "library")
    if not all(_COMPONENT.fullmatch(part) for part in parts):
        raise _invalid("invalid image repository name.")
    repository = "/".join(parts)
    if len(repository) > 255:
        raise _invalid("image repository name exceeds 255 characters.")
    return f"{registry}/{repository}:{tag}"


@dataclass(frozen=True)
class ArchiveTag:
    reference: str
    config_id: str
    manifest_id: str | None = None

    def matches(self, image_id: str) -> bool:
        return image_id == self.config_id or image_id == self.manifest_id


@dataclass(frozen=True)
class ArchiveContents:
    tags: dict[str, ArchiveTag]

    def select(self, source: str | None) -> ArchiveTag:
        if source is not None:
            selected = self.tags.get(canonical_reference(source))
            if selected is None:
                raise PackageError("The selected --source is not in the archive.")
            return selected
        if len(self.tags) != 1:
            raise PackageError(
                "Archive contains multiple image tags; specify --source explicitly."
            )
        return next(iter(self.tags.values()))


@dataclass(frozen=True)
class Member:
    offset: int
    size: int


def _parse_header(header: bytes) -> tarfile.TarInfo:
    magic = header[257:265]
    if magic != tarfile.POSIX_MAGIC and (
        magic != tarfile.GNU_MAGIC or any(header[345:500])
    ):
        raise _invalid("unsupported tar header format.")
    try:
        return tarfile.TarInfo.frombuf(header, "utf-8", "strict")
    except (tarfile.HeaderError, ValueError) as exc:
        raise _invalid("invalid tar header (uncompressed tar required).") from exc


def _validate_member(member: tarfile.TarInfo) -> None:
    if member.type == tarfile.DIRTYPE:
        if not _DIRECTORY.fullmatch(member.name) or member.size != 0:
            raise _invalid("unsupported tar directory.")
        return
    if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
        raise _invalid("links, special files and extended headers are unsupported.")
    if not _FILE.fullmatch(member.name) or member.size < 0:
        raise _invalid("unexpected tar member.")


def _scan(stream: BinaryIO) -> dict[str, Member]:
    end = stream.seek(0, 2)
    stream.seek(0)
    files: dict[str, Member] = {}
    seen: set[str] = set()
    for _ in range(MAX_MEMBERS + 1):
        header = stream.read(BLOCK)
        if header == bytes(BLOCK):
            _check_padding(stream, end)
            return files
        if len(seen) == MAX_MEMBERS or len(header) != BLOCK:
            raise _invalid("too many members or truncated tar header.")
        member = _parse_header(header)
        name = member.name
        if name in seen:
            raise _invalid("duplicate tar member.")
        seen.add(name)
        _validate_member(member)
        if member.type == tarfile.DIRTYPE:
            continue
        offset = stream.tell()
        next_header = offset + ((member.size + BLOCK - 1) // BLOCK) * BLOCK
        if next_header > end:
            raise _invalid("truncated tar member.")
        files[name] = Member(offset, member.size)
        stream.seek(next_header)
    raise _invalid("too many tar members.")


def _check_padding(stream: BinaryIO, end: int) -> None:
    remaining = end - stream.tell()
    if remaining < BLOCK or remaining > MAX_PADDING or remaining % BLOCK:
        raise _invalid("missing tar terminator or excessive padding.")
    if any(stream.read(remaining)):
        raise _invalid("non-zero data follows the tar terminator.")


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    seen: set[str] = set()
    for key, value in pairs:
        folded = key.casefold()
        if folded in seen:
            raise _invalid("duplicate JSON metadata key.")
        seen.add(folded)
        result[key] = value
    return result


class Metadata:
    def __init__(self, stream: BinaryIO, files: dict[str, Member]) -> None:
        self.stream = stream
        self.files = files
        self.remaining = MAX_TOTAL_METADATA

    def require(self, name: Any) -> Member:
        if not isinstance(name, str) or name not in self.files:
            raise _invalid("metadata references a missing or invalid file.")
        return self.files[name]

    def read(self, name: str) -> bytes:
        member = self.require(name)
        if member.size > MAX_METADATA or member.size > self.remaining:
            raise _invalid("metadata size limit exceeded.")
        self.remaining -= member.size
        self.stream.seek(member.offset)
        data = self.stream.read(member.size)
        if len(data) != member.size:
            raise _invalid("truncated metadata.")
        return data

    def json(self, name: str, *, digest: str | None = None) -> Any:
        data = self.read(name)
        if digest is not None and _sha256(data) != digest:
            raise _invalid("metadata digest does not match its content.")
        try:
            return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_keys)
        except (ValueError, RecursionError) as exc:
            raise _invalid("invalid JSON metadata.") from exc


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _invalid("expected a JSON object.")
    return value


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise _invalid("expected a JSON array.")
    return value


def _string(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise _invalid("expected a non-empty metadata string.")
    return value


def _config_id(metadata: Metadata, name: str) -> str:
    match = _CONFIG.fullmatch(name)
    if match is None:
        raise _invalid("unsupported image configuration path.")
    digest = f"sha256:{match.group(1) or match.group(2)}"
    config = _object(metadata.json(name, digest=digest))
    if not isinstance(config.get("rootfs"), dict):
        raise _invalid("missing image root filesystem metadata.")
    return digest


def _legacy_tags(metadata: Metadata) -> dict[str, ArchiveTag]:
    tags: dict[str, ArchiveTag] = {}
    for value in _array(metadata.json("manifest.json")):
        entry = _object(value)
        config_id = _config_id(metadata, _string(entry.get("Config")))
        for layer in _array(entry.get("Layers")):
            metadata.require(layer)
        references = _array(entry.get("RepoTags"))
        if not references:
            raise _invalid("untagged images are unsupported.")
        for raw_reference in references:
            reference = _string(raw_reference)
            canonical = canonical_reference(reference)
            if canonical in tags or len(tags) >= MAX_TAGS:
                raise _invalid("duplicate image tag or too many tags.")
            tags[canonical] = ArchiveTag(reference, config_id)
    if not tags:
        raise _invalid("no tagged images in manifest.json.")
    return tags


def _check_repositories(metadata: Metadata, tags: dict[str, ArchiveTag]) -> None:
    if "repositories" not in metadata.files:
        return
    repositories = _object(metadata.json("repositories"))
    for repository, versions in repositories.items():
        for version in _object(versions):
            reference = canonical_reference(f"{repository}:{version}")
            if reference not in tags:
                raise _invalid("repositories contains a tag absent from manifest.json.")


def _blob(metadata: Metadata, descriptor: dict[str, Any]) -> tuple[str, str]:
    digest = _string(descriptor.get("digest"))
    if not _DIGEST.fullmatch(digest):
        raise _invalid("unsupported OCI digest.")
    name = f"blobs/sha256/{digest[7:]}"
    size = descriptor.get("size")
    if (
        not isinstance(size, int)
        or isinstance(size, bool)
        or metadata.require(name).size != size
    ):
        raise _invalid("OCI descriptor size does not match its blob.")
    return name, digest


def _oci_config(metadata: Metadata, descriptor: dict[str, Any]) -> tuple[str, str]:
    if _string(descriptor.get("mediaType")) not in _MANIFEST_TYPES:
        raise _invalid("multi-platform or non-image manifests are unsupported.")
    name, manifest_id = _blob(metadata, descriptor)
    manifest = _object(metadata.json(name, digest=manifest_id))
    if manifest.get("schemaVersion") != 2:
        raise _invalid("unsupported OCI image manifest version.")
    config_name, config_id = _blob(metadata, _object(manifest.get("config")))
    if _config_id(metadata, config_name) != config_id:
        raise _invalid("inconsistent image configuration.")
    for layer in _array(manifest.get("layers")):
        _blob(metadata, _object(layer))
    return config_id, manifest_id


def _oci_tags(metadata: Metadata, tags: dict[str, ArchiveTag]) -> dict[str, ArchiveTag]:
    layout = _object(metadata.json("oci-layout"))
    index = _object(metadata.json("index.json"))
    if layout.get("imageLayoutVersion") != "1.0.0" or index.get("schemaVersion") != 2:
        raise _invalid("unsupported OCI layout version.")
    result: dict[str, ArchiveTag] = {}
    for value in _array(index.get("manifests")):
        descriptor = _object(value)
        annotations = _object(descriptor.get("annotations"))
        reference = canonical_reference(
            _string(annotations.get("io.containerd.image.name"))
        )
        tag = tags.get(reference)
        ref_name = annotations.get("org.opencontainers.image.ref.name")
        expected_tag = reference.rsplit(":", 1)[1]
        if ref_name != expected_tag and isinstance(ref_name, str):
            ref_name = canonical_reference(ref_name)
        if (
            tag is None
            or reference in result
            or ref_name not in (expected_tag, reference)
        ):
            raise _invalid("OCI index tags do not match manifest.json.")
        config_id, manifest_id = _oci_config(metadata, descriptor)
        if config_id != tag.config_id:
            raise _invalid("OCI and Docker image identities disagree.")
        result[reference] = ArchiveTag(tag.reference, config_id, manifest_id)
    if result.keys() != tags.keys():
        raise _invalid("OCI index and Docker manifest have different tags.")
    return result


def inspect(stream: BinaryIO) -> ArchiveContents:
    """Inspect an uncompressed Docker save tar without extracting any members."""
    metadata = Metadata(stream, _scan(stream))
    tags = _legacy_tags(metadata)
    _check_repositories(metadata, tags)
    if "index.json" in metadata.files or "oci-layout" in metadata.files:
        tags = _oci_tags(metadata, tags)
    return ArchiveContents(tags)
