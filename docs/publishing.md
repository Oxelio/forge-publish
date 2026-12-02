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

The package is first packed without Forgejo credentials. The generated archive is then published from an isolated temporary directory with a temporary `.npmrc` containing the literal `${FORGE_PUBLISH_NPM_AUTH_TOKEN}` reference, TLS verification forced on, lifecycle scripts disabled, and inherited `npm_config_*` settings removed. The token value is supplied only in a copy of the environment for `npm publish`; it is absent from that file and command arguments. All inherited case variants of this internal variable are removed before version detection and packing, and the parent environment is unchanged. Project-local `.npmrc`, environment-level npm configuration, and conflicting `publishConfig.registry` or `publishConfig.strict-ssl` values therefore cannot redirect the authenticated publish or disable TLS verification. Processes running under the same account may still inspect process credentials; this isolation is not a sandbox for untrusted pack scripts.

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
registry literals, archives, multi-image manifests, image builds and explicit
multi-platform publication are outside this command's scope.

Docker checks the source image and any local destination tag before mutation.
A conflicting local tag is never intentionally replaced. New destination tags
are retained after publication, including after a failed push; existing images
and tags are not automatically deleted. The remote version is checked using
Forgejo's package API over verified TLS. Existing versions are refused unless
`--allow-existing-tag` is explicitly supplied. This check is not atomic with
the push: concurrent local tag changes or remote writers must be excluded by
the operator or CI concurrency policy. A successful push reports its digest
when Docker returns one.

Install the registry CA in the Docker daemon's trust store (for example
`/etc/docker/certs.d/<host:port>/ca.crt` on Linux) and in the trust store used
by Python requests (or use `REQUESTS_CA_BUNDLE`). Docker must not mark the
target insecure. Custom insecure CIDRs and loopback registry addresses are
refused. Do not configure Docker Desktop or daemon-side DNS differently from
the client for the target registry. No insecure-TLS flag is provided.
The token needs package read/write permission. Authentication is isolated
from the user's existing Docker configuration; see [security](security.md#docker-credential-isolation).

Dry-run performs only local read-only context and image inspection, including
the local destination collision check. It does not resolve a token, contact
the registry, create credentials, tag or push. It cannot certify remote tag
availability or registry TLS/authentication.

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

## Insecure TLS

Debian and Generic publication support `--insecure` for controlled environments using certificates that cannot be validated by the local trust store.

Prefer installing the correct CA certificate instead. NPM and Docker publication do not expose an insecure-TLS option.
