from __future__ import annotations

from pathlib import Path

import click

from . import updater
from .client import ForgejoClient
from .config import configure, load_config
from .errors import ForgePublishError
from .publishers import deb, docker, docker_batch, generic, npm


def _create_client(
    *,
    dry_run: bool,
    insecure: bool,
) -> ForgejoClient:
    config = load_config(require_token=not dry_run)

    if insecure and not dry_run:
        click.echo(
            "WARNING: TLS certificate verification is disabled.",
            err=True,
        )

    return ForgejoClient(
        config,
        verify_tls=not insecure,
    )


@click.group()
@click.version_option()
def main():
    """Publish packages to Forgejo package registries."""


@main.command("config")
@click.option(
    "--url",
    prompt="Forgejo URL",
)
@click.option(
    "--owner",
    prompt="Forgejo owner",
)
@click.option(
    "--username",
    prompt="Forgejo username",
)
def config_command(
    url: str,
    owner: str,
    username: str,
):
    """Configure Forgejo credentials."""
    try:
        configure(
            url=url,
            owner=owner,
            username=username,
        )
    except ForgePublishError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("deb")
@click.argument(
    "file",
    type=click.Path(
        exists=True,
        dir_okay=False,
        path_type=Path,
    ),
)
@click.option(
    "--distribution",
    "-d",
    required=True,
)
@click.option(
    "--component",
    "-c",
    required=True,
)
@click.option(
    "--insecure",
    is_flag=True,
    help="Disable TLS certificate verification.",
)
@click.option("--dry-run", is_flag=True)
def deb_command(
    file: Path,
    distribution: str,
    component: str,
    insecure: bool,
    dry_run: bool,
):
    """Publish a Debian package."""
    try:
        client = _create_client(
            dry_run=dry_run,
            insecure=insecure,
        )
        deb.publish(
            client=client,
            file=file,
            distribution=distribution,
            component=component,
            dry_run=dry_run,
        )
    except ForgePublishError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("generic")
@click.argument(
    "file",
    type=click.Path(
        exists=True,
        dir_okay=False,
        path_type=Path,
    ),
)
@click.option(
    "--package",
    "package_name",
    required=True,
    help="Generic package name.",
)
@click.option(
    "--version",
    required=True,
    help="Package version.",
)
@click.option(
    "--filename",
    help="Filename stored in Forgejo.",
)
@click.option(
    "--insecure",
    is_flag=True,
    help="Disable TLS certificate verification.",
)
@click.option("--dry-run", is_flag=True)
def generic_command(
    file: Path,
    package_name: str,
    version: str,
    filename: str | None,
    insecure: bool,
    dry_run: bool,
):
    """Publish a Generic package."""
    try:
        client = _create_client(
            dry_run=dry_run,
            insecure=insecure,
        )

        generic.publish(
            client=client,
            file=file,
            package_name=package_name,
            version=version,
            filename=filename,
            dry_run=dry_run,
        )
    except ForgePublishError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("npm")
@click.argument(
    "directory",
    type=click.Path(
        exists=True,
        file_okay=False,
        path_type=Path,
    ),
    default=".",
)
@click.option(
    "--allow-pack-scripts",
    is_flag=True,
    help=(
        "Execute npm pack lifecycle scripts (disabled by default). "
        "Only use with trusted packages: background processes may access "
        "later publication credentials."
    ),
)
@click.option("--dry-run", is_flag=True)
def npm_command(
    directory: Path,
    allow_pack_scripts: bool,
    dry_run: bool,
):
    """Publish an NPM package (requires npm 11.0.0 or newer)."""
    try:
        client = _create_client(
            dry_run=dry_run,
            insecure=False,
        )
        npm.publish(
            client=client,
            directory=directory,
            dry_run=dry_run,
            allow_pack_scripts=allow_pack_scripts,
        )
    except ForgePublishError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("docker")
@click.argument("source", required=False)
@click.option(
    "--archive",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Load an uncompressed Docker save archive.",
)
@click.option(
    "--manifest",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Publish a release set from a TOML manifest.",
)
@click.option("--source", "archive_source", help="Select an embedded archive tag.")
@click.option("--package", "package_name", help="Destination container package name.")
@click.option("--version", help="Destination tag; defaults to an explicit source tag.")
@click.option(
    "--allow-existing-tag",
    is_flag=True,
    help="Allow replacement of an existing remote package version.",
)
@click.option("--dry-run", is_flag=True)
def docker_command(
    source: str | None,
    archive: Path | None,
    manifest: Path | None,
    archive_source: str | None,
    package_name: str | None,
    version: str | None,
    allow_existing_tag: bool,
    dry_run: bool,
):
    """Publish a local Docker image, Docker save archive or release manifest."""
    if manifest is not None:
        if any(
            value is not None
            for value in (source, archive, archive_source, package_name, version)
        ):
            raise click.UsageError(
                "--manifest cannot be combined with single-image arguments or options."
            )
        try:
            docker_batch.publish(
                load_config(require_token=False),
                manifest,
                dry_run=dry_run,
                allow_existing_tag=allow_existing_tag,
            )
        except ForgePublishError as exc:
            raise click.ClickException(str(exc)) from exc
        return
    if archive is not None and source is not None:
        raise click.UsageError("Use either a positional image or --archive, not both.")
    if archive is None and (source is None or archive_source is not None):
        raise click.UsageError(
            "Specify a local image, or --archive with optional --source."
        )
    try:
        config = load_config(require_token=not dry_run)
        if archive is not None:
            docker.publish_archive(
                config=config,
                archive=archive,
                source=archive_source,
                package=package_name,
                version=version,
                dry_run=dry_run,
                allow_existing_tag=allow_existing_tag,
            )
        elif source is not None:
            docker.publish(
                config=config,
                source=source,
                package=package_name,
                version=version,
                dry_run=dry_run,
                allow_existing_tag=allow_existing_tag,
            )
    except ForgePublishError as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("update")
@click.option("--check", is_flag=True, help="Check for a newer stable release.")
@click.option(
    "--dry-run", is_flag=True, help="Show the planned update without installing."
)
def update_command(check: bool, dry_run: bool) -> None:
    """Check for or install a compatible stable PyPI release."""
    if check and dry_run:
        raise click.UsageError("Choose either --check or --dry-run.")
    try:
        updater.update(check=check, dry_run=dry_run)
    except ForgePublishError as exc:
        raise click.ClickException(str(exc)) from exc
