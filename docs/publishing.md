# Publishing packages

## Debian

```bash
forge-publish deb package.deb \
    --distribution bookworm \
    --component main
```

Short forms are available:

```bash
forge-publish deb package.deb -d bookworm -c main
```

`forge-publish` reads the Debian control metadata directly and does not require `dpkg-deb` for publication.

Supported control archive formats:

- `control.tar`
- `control.tar.gz`
- `control.tar.xz`
- `control.tar.zst`
- `control.tar.bz2`
- `control.tar.lzma`

The target endpoint is:

```text
PUT /api/packages/{owner}/debian/pool/{distribution}/{component}/upload
```

## Generic

```bash
forge-publish generic firmware.bin \
    --package firmware \
    --version 2.4.0
```

The source filename is used by default. Override it with:

```bash
forge-publish generic firmware.bin \
    --package firmware \
    --version 2.4.0 \
    --filename firmware-linux.bin
```

The target endpoint is:

```text
PUT /api/packages/{owner}/generic/{package}/{version}/{filename}
```

## NPM

Publish the current directory:

```bash
forge-publish npm
```

or another directory:

```bash
forge-publish npm ./my-package
```

The package must contain a valid `package.json` with a name and version. NPM publishing requires npm 11.0.0 or newer in every mode, including `--allow-pack-scripts`. This minimum ensures that `--ignore-scripts` also disables `prepare` during packing and that command-line publication settings take precedence over `publishConfig` values. npm 10.x is rejected before packing or creating an authentication file. npm 11.0.0 requires a compatible Node.js runtime (`^20.17.0 || >=22.9.0`). Prereleases of the minimum 11.0.0 release are not supported: for example, `11.0.0-rc.0` is rejected. A prerelease of a later version, such as `11.0.1-beta.1`, is accepted because it is newer than the minimum supported version.

Pack lifecycle scripts (`prepack`, `prepare`, and `postpack`) are disabled by default with an explicit `npm pack --ignore-scripts`, even if npm configuration enables them. Packages that generate files in these hooks must build those files before publication, or explicitly enable the hooks for a trusted package:

```bash
forge-publish npm ./my-package --allow-pack-scripts
```

This option passes `--ignore-scripts=false` only to the pack phase, overriding npm configuration that disables scripts. It executes package code with other inherited environment variables. A hook can leave background processes running that may read the Forgejo credentials introduced later; opt-in therefore forfeits that credential-isolation guarantee. The CLI displays a warning and the selected policy, including during `--dry-run`. Authenticated publication always keeps lifecycle scripts disabled. See [NPM credential isolation](security.md#npm-credential-isolation).

The package is first packed without Forgejo credentials. The generated archive is then published from an isolated temporary directory with a temporary `.npmrc` containing the literal `${FORGE_PUBLISH_NPM_AUTH_TOKEN}` reference, the explicitly selected TLS policy (verified by default), lifecycle scripts disabled, and inherited `npm_config_*` settings removed. The token value is supplied only in a copy of the environment for `npm publish`; it is absent from that file and command arguments. All inherited case variants of this internal variable are removed before version detection and packing, and the parent environment is unchanged. Project-local `.npmrc`, environment-level npm configuration, and conflicting `publishConfig.registry` or `publishConfig.strict-ssl` values therefore cannot redirect the authenticated publish or override the selected strict-SSL policy. Processes running under the same account may still inspect process credentials; this isolation is not a sandbox for untrusted pack scripts.

Inherited `npm_config_*` variables are intentionally rejected case-insensitively rather than selectively allowlisted, including proxy, custom-CA, retry, timeout, and cache settings expressed through npm configuration. For supported network or trust customization, use standard environment variables such as `HTTPS_PROXY`, `NO_PROXY`, and `NODE_EXTRA_CA_CERTS`; these remain available to npm. This keeps the registry, authentication file, TLS verification, and authenticated publish behavior deterministic.

## Docker

Publish an already-built, explicitly tagged image:

```bash
forge-publish docker app-api:1.4.0
forge-publish docker app-api:1.4.0 --package renamed-api --version Release-1
forge-publish docker app-api:1.4.0 --dry-run
```

With a full local image ID, supply both `--package` and `--version`.
The last source repository component and explicit source tag are the defaults.
An implicit destination `latest` is refused; specify `--version latest` to
choose it deliberately. Owner and package are lowercased; tag case is preserved.
The destination is `host[:port]/owner/package:tag`. Package names are single
Docker repository components. The Forgejo URL must be canonical HTTPS without
a path prefix, and have a DNS name or IPv4 address with a dot or explicit port.

The Docker CLI and a running local daemon are required, including for dry-run.
The selected local Unix socket or Windows named-pipe endpoint is explicitly
preserved, including Docker Desktop contexts. Remote TCP/SSH contexts, IPv6
registry literals, image builds and explicit
multi-platform publication are outside this command's scope.

Docker checks the source image and any local destination tag before mutation.
A conflicting local tag is never intentionally replaced. New destination tags
are retained after publication, including after a failed push; existing images
and tags are not automatically deleted. The remote version is checked using
Forgejo's package API over verified TLS by default. Existing versions are refused unless
`--allow-existing-tag` is explicitly supplied. This check is not atomic with
the push: concurrent local tag changes or remote writers must be excluded by
the operator or CI concurrency policy. A successful push reports its digest
when Docker returns one.

Install the registry CA in the Docker daemon's trust store (for example
`/etc/docker/certs.d/<host:port>/ca.crt` on Linux) and in the trust store used
by Python requests (or use `REQUESTS_CA_BUNDLE`). Docker must not mark the
target insecure. Custom insecure CIDRs and loopback registry addresses are
refused. Do not configure Docker Desktop or daemon-side DNS differently from
the client for the target registry. Publication TLS options apply only to the Forgejo HTTP preflight, not the Docker daemon.
The token needs package read/write permission. Authentication is isolated
from the user's existing Docker configuration; see [security](security.md#docker-credential-isolation).

Dry-run performs only local read-only context and image inspection, including
the local destination collision check. It does not resolve a token, contact
the registry, create credentials, tag or push. It cannot certify remote tag
availability or registry TLS/authentication.

### Docker save archives

Publish a tagged image from an uncompressed tar created with `docker save`:

```bash
docker save -o release.tar app-api:1.4.0
forge-publish docker --archive ./release.tar --dry-run
forge-publish docker --archive ./release.tar --package renamed-api --version 2.0.0
```

The filename is not used to determine the image name or version. When the
archive contains more than one tagged reference, select one explicitly:

```bash
forge-publish docker --archive ./release.tar --source app-api:1.4.0
```

The positional local-image argument and `--archive` are mutually exclusive;
`--source` is only available in archive mode. Docker loads all embedded tags,
even when only one is selected for publication. The command refuses existing
local tags (including identical images and the destination tag) before loading,
and rejects a destination that conflicts with another embedded tag. To retry
following a successful load or a partial failure, inspect the daemon and use
the local-image command or resolve the existing tags manually. Images and tags
are not automatically removed.

Supported inputs are regular, uncompressed Docker save tar files containing
`manifest.json`, including single-platform Docker/OCI hybrid archives with
consistent index metadata. Pure OCI layouts, compressed archives, untagged
images, multi-platform indexes, links, special files and extended tar headers
are not supported. Standard USTAR and simple GNU tar headers are supported.
On recent Docker versions, use `docker save --platform` when needed. The archive must
remain unchanged while inspected and loaded; use a trusted producer and a
serialized daemon. See [archive validation](security.md#docker-archive-validation).

Dry-run checks archive metadata and local tag availability without loading,
requesting credentials, contacting the registry or writing files. For real
publication, the registry is checked before load, the archive is streamed to
`docker image load`, and every loaded tag is inspected against its expected
image identity before the existing secure publication pipeline is invoked.
A failed or partial load never triggers a push.

### Release manifests

A TOML manifest lists images in publication order. It may mix local images
and uncompressed Docker save archives:

```toml
[[images]]
source = 'app-api:1.4.0'
package = 'app-api'
version = '1.4.0'

[[images]]
archive = 'artifacts/renamed worker.tar'
package = 'app-worker'
version = '2.1.0'

[[images]]
archive = 'artifacts/broker.tar'
source = 'broker-custom:1.0.0'
package = 'app-broker'
version = '1.0.0'
```

```bash
forge-publish docker --manifest ./images.toml --dry-run
forge-publish docker --manifest ./images.toml
```

The root contains only `[[images]]` tables, up to 32 entries in a 64 KiB
UTF-8 TOML file. Each entry requires explicit `package` and `version`.
Use `source` for a tagged local image or full image ID, `archive` for
a Docker save archive, or both to select one embedded archive tag.
Relative archive paths are resolved against the manifest's directory,
not the current working directory. Use forward slashes for portable paths;
TOML literal strings (single quotes) also accept native Windows backslashes.
The registry, owner and token come exclusively from the standard CLI
configuration. Unknown fields and mixed single-image CLI options are rejected.

All inputs, local image identities, archive metadata, destination tags and
cross-entry read/write tag conflicts are preflighted before credentials
are resolved. Duplicate normalized destinations and overlapping archive
tags are rejected, even when image IDs agree. Dry-run performs the same
local validation but does not authenticate, check remote versions, load,
tag or push.

A real run checks all remote destinations before login or mutation and uses
one temporary Docker credential directory and login for the release.
Images are processed sequentially in manifest order, with fresh remote
version checks and local source verification before each publication.
A failed operation stops the release with a nonzero exit code and a
summary of successful, failed and not-attempted entries. Digests are
reported when returned by Docker. A failed push can still have uploaded
content; verify the remote state before retrying.

Publication is not atomic. Successful pushes are not rolled back; local
tags and loaded images are retained. For a retry, inspect the daemon and
remote registry, remove confirmed successful entries from the manifest,
and replace already-loaded archive entries with their verified local
source tags. Keep the explicit destination package and version unchanged.
Run a new dry-run before retrying. Do not blanket-enable replacement:
`--allow-existing-tag` applies to every entry and should only be used
when replacement of all relevant existing versions is intentional.

In CI, serialize jobs publishing to the same registry namespace or using
the same Docker daemon. Supply `FORGE_PUBLISH_TOKEN` through the CI secret
store, configure the registry and trusted certificates as described above,
and use the manifest as a version-controlled release input. The manifest
does not build images or execute commands.

The same invocation-wide TLS policy applies to all entries. For example:

```bash
forge-publish --ca-bundle company-ca.pem docker --manifest ./images.toml
```

## Dry-run

Every publisher supports `--dry-run`.

Examples:

```bash
forge-publish generic firmware.bin \
    --package firmware \
    --version 2.4.0 \
    --dry-run

forge-publish deb package.deb \
    --distribution bookworm \
    --component main \
    --dry-run

forge-publish npm --dry-run
```

Dry-run validates local metadata and displays the operation without requiring a Forgejo token. Docker additionally requires a running local daemon for read-only inspection.

## TLS policy and private CA certificates

Forgejo HTTP requests use system CA trust by default. Supply a valid PEM file
to override it explicitly:

```bash
forge-publish --ca-bundle company-ca.pem docker frontend:1.4.1
forge-publish docker frontend:1.4.1 --ca-bundle company-ca.pem
forge-publish generic firmware.bin --package firmware --version 1.0 --ca-bundle company-ca.pem
forge-publish npm ./package --ca-bundle company-ca.pem
```

The global and publisher-local forms are equivalent. Existing Debian and
Generic `--insecure` syntax remains supported. Explicit CLI policy takes
precedence over `REQUESTS_CA_BUNDLE`, then `CURL_CA_BUNDLE`, then native
system trust for Requests. No TLS policy is saved to config.toml. npm
uses Node trust and its environment (including `NODE_EXTRA_CA_CERTS`) by
default; an explicit bundle is passed as `--cafile` for publish only.

For controlled testing only, `--insecure` disables certificate and hostname
verification for the Forgejo HTTP requests or authenticated npm publish.
The CLI warns before use. It cannot be combined with `--ca-bundle`.
It never changes Docker daemon settings, which must still trust the registry
and token service. It never changes the PyPI self-update trust policy.
Prefer verified HTTPS even in private networks.

Dry-run validates explicit PEM files locally without resolving credentials,
contacting Forgejo, or modifying files, tags or packages. A successful
dry-run does not confirm the remote certificate or permissions.
