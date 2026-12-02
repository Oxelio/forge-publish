# Security

To report a suspected vulnerability privately or check which releases receive
security fixes, see the [security policy](../.github/SECURITY.md). This page
describes the CLI's security behavior.

## Code scanning

GitHub CodeQL default setup analyzes Python on `main`, pull requests and a weekly
schedule. Maintainers review alerts in [Security and quality > Code scanning](https://github.com/Oxelio/forge-publish/security/code-scanning).
See the [development workflow](development.md#codeql-code-scanning) for scan
configuration, baseline verification and evidence-based alert triage.

## Forgejo tokens

Treat Forgejo access tokens as secrets.

Do not commit tokens to source code, scripts, documentation, project configuration, or CI workflow files.

For local use, `forge-publish` stores tokens through the Python `keyring` package. Depending on the platform, this typically maps to Windows Credential Manager, macOS Keychain, or a supported Linux secret-service backend.

For CI/CD, use `FORGE_PUBLISH_TOKEN` from the CI platform's secret store.

If a token is exposed, revoke it and create a new one.

## Configuration file

The TOML configuration contains only non-secret connection information. File permissions are restricted on a best-effort basis where the operating system supports it.

## TLS

TLS certificate verification is enabled by default.

Forgejo API requests (Generic, Debian, and Docker tag checks) use a
session-local `truststore` SSL context for default verified HTTPS. This
recognizes trusted system CAs on Windows, Linux and macOS. Certificate and
hostname validation remain enabled. The ordinary Requests CA handling still
applies when an explicit bundle is configured (for example
`REQUESTS_CA_BUNDLE`, or its fallback `CURL_CA_BUNDLE`); this path does not
reuse the native context. Explicit bundles must contain the trusted CA
certificates needed for the connection.

Forge Publish does not modify the global Python SSL context, system trust
store, or certifi files. Docker and npm subprocesses retain their own TLS trust
configuration. The public PyPI self-update client retains its separate
trust policy.

All publishers accept the invocation-only `--ca-bundle FILE` and
`--insecure` options globally or after the command. The CLI rejects conflicts
and validates explicit CA files before credential resolution. Requests
precedence is: explicit insecure or explicit CA bundle (mutually exclusive),
then `REQUESTS_CA_BUNDLE`, then `CURL_CA_BUNDLE`, then native trust.
No TLS policy is persisted in Forgejo configuration.

Explicit insecure mode disables both certificate and hostname verification
and can expose credentials and artifacts to interception. The CLI warns
even during dry-run. No automatic fallback is allowed. npm receives the
chosen `--strict-ssl` and optional `--cafile` only during authenticated
publish; inherited `NODE_TLS_REJECT_UNAUTHORIZED` is stripped along with
existing npm configuration restrictions. Node's default trust and
`NODE_EXTRA_CA_CERTS` remain independent of Requests' environment CA variables.
Docker's daemon TLS and token-service policy are never weakened: insecure
registries are still refused and remote version checks remain fail-closed.
The updater rejects publication TLS options. Forgejo HTTP response bodies
are omitted from error logs because a server can echo authentication data.

## Debian version marker

The `debian-binary` member is limited to 16 bytes before its payload is read, including during dry-run. The usual `2.0\n` marker and small whitespace variations remain supported; oversized, invalid, or truncated markers produce a package error. This marker limit does not restrict the size of `data.tar*` members, which are skipped while locating the control archive.

## Debian control archive resources

Control archives are limited to 8 MiB of compressed input, 16 MiB of decompressed tar data, and 1 MiB for the control file. XZ and LZMA-alone decoding also has a 128 MiB decoder memory limit. This leaves room for normal dictionaries, including the 64 MiB dictionary used by LZMA preset 9, while rejecting oversized decoder requirements before allocating the dictionary.

Zstandard decoding limits the frame window to 64 MiB. This is a window bound, not a total process memory limit; decoder buffers and the bounded input/output require additional memory. The limit exceeds the allowed control archive output to accommodate normal compressor settings. The supported python-zstandard native backends pass `max_window_size` to libzstd in bytes, despite the API documentation describing KiB. Regression tests exercise real frame windows at and above a small bound to check the effective units.

These checks apply during publication and dry-run. Decoder failures produce a contextual package error and prevent upload. Concatenated XZ/LZMA streams share the same output limit and each decoder receives the memory limit. Valid XZ padding is accepted; truncated streams, invalid padding, and non-stream trailing bytes are rejected. Packages requiring larger dictionaries or windows must have their control archive recompressed with smaller settings.

## NPM credential isolation

NPM publication requires npm 11.0.0 or newer in every mode, including `--allow-pack-scripts`, and uses two phases:

1. `npm pack --ignore-scripts` runs in the package directory before any Forgejo authentication file is created. Pack lifecycle scripts (`prepack`, `prepare`, and `postpack`) are disabled by default through an explicit command-line option.
2. `npm publish` runs from the temporary directory against the packed `.tgz`, receives a temporary `.npmrc`, forces `--registry` and the selected `--strict-ssl` (true by default), and uses `--ignore-scripts`. The `.npmrc` contains the literal reference `${FORGE_PUBLISH_NPM_AUTH_TOKEN}` in the authentication entry scoped to the intended registry; it never contains the token value. Only a separate copy of the environment passed to this authenticated subprocess receives that variable's value. The token is not placed in command arguments or forge-publish messages, and the parent process environment is unchanged.

Before `npm --version` and `npm pack`, forge-publish removes `FORGE_PUBLISH_TOKEN`, `FORGE_PUBLISH_NPM_AUTH_TOKEN`, `NPM_TOKEN`, `NODE_AUTH_TOKEN`, and all inherited `npm_config_*` variables from the subprocess environment, without regard to case. Inherited variants of the dedicated publication variable are also removed before its canonical name is set for publish. Normal network and trust variables such as `HTTPS_PROXY`, `NO_PROXY`, and `NODE_EXTRA_CA_CERTS` remain available. `FORGE_PUBLISH_NPM_AUTH_TOKEN` is an internal subprocess variable, not an alternative way to configure a Forgejo token.

Avoiding plaintext temporary storage does not isolate credentials from processes running under the same account. Depending on operating-system permissions, those processes may inspect the parent process's memory or the authenticated npm process's environment and memory. Use a trusted account and npm installation; forge-publish does not provide a process sandbox. npm handles the token in memory, and its own output/cache/debug logs remain part of that trust boundary. The integration checks inspect npm output and debug logs on both successful and rejected authenticated publications.

`--allow-pack-scripts` explicitly re-enables only pack hooks with `--ignore-scripts=false`. Use it only for trusted packages. Hooks execute arbitrary same-user package code with other inherited environment variables; they can start background processes that outlive packing and access publication credentials through same-account process inspection. Removing tokens from the synchronous pack environment and keeping the temporary `.npmrc` token-free do not prevent that path. This option forfeits the strong credential-isolation guarantee against package lifecycle code; forge-publish does not sandbox hooks or their descendants. The authenticated publish still uses `--ignore-scripts` in every mode. Build generated files separately before publishing when pack hooks are unnecessary.

The `npm_config_*` rejection is intentionally blanket and case-insensitive. forge-publish does not maintain an allowlist for npm configuration variables, because inherited npm configuration can affect publication-sensitive behavior and standard environment variables already cover the required network/trust cases without weakening registry, credential, or TLS isolation. This means npm-style proxy, CA, retry, timeout, or cache variables are stripped when expressed as `npm_config_*`; use standard variables such as `HTTPS_PROXY`, `NO_PROXY`, and `NODE_EXTRA_CA_CERTS` instead.

Running the authenticated publish outside the package directory prevents a project-local `.npmrc` from overriding the temporary Forgejo credentials or TLS policy. Requiring npm 11.0.0 or newer ensures `--ignore-scripts` disables `prepare` during packing and command-line publication settings take precedence over conflicting `publishConfig` values. npm 10.x can execute `prepare` even with `--ignore-scripts` and is rejected before packing or creating authentication files. Prereleases of the minimum 11.0.0 release, such as `11.0.0-rc.0`, are rejected, while prereleases of later versions, such as `11.0.1-beta.1`, satisfy the implemented version check. The temporary archive and authentication file are removed automatically.

## Docker credential isolation

Docker publication resolves the active local socket or Windows named pipe
before switching configuration. Remote Docker TCP/SSH contexts are refused.
The Forgejo token and inherited Docker authentication JSON are removed from
the subprocess environment case-insensitively; login receives the token only
through `--password-stdin`. Every authenticated Docker operation explicitly
uses a newly created temporary Docker configuration directory and the selected
daemon endpoint. The configuration is seeded with a non-secret placeholder
auth entry to prevent automatic credential-helper selection; no existing
Docker configuration or helper settings are copied. The temporary file may
contain base64-encoded credentials written by Docker, and is deleted on normal
success or failure. A forced process termination or filesystem failure may
prevent cleanup.

Only trusted local Docker installations, daemons, DNS and same-user
processes are supported. Temporary directory isolation does not protect
against an administrator or other processes running under the same account.
Docker's output is not echoed on errors, as it can contain registry-provided
data. Errors identify the failed operation and exit status; run independent
Docker diagnostics without exposing credentials when necessary.

The remote tag check uses verified HTTPS and refuses redirects or ambiguous
HTTP status codes. The daemon's insecure-registry policy is checked before
authentication, including explicit target entries and custom CIDRs. Loopback
registries are rejected because Docker implicitly treats them as insecure.
The client and daemon must resolve the registry consistently. Use a trusted
registry certificate trusted by the host and Docker daemon; configure their
certificate trust separately where required.
The tag check and subsequent push are not atomic; serialize writers.

## Docker archive validation

Uncompressed Docker save archives are inspected without extracting their files.
The scanner reads fixed-size tar headers, seeks past layer payloads and rejects
unexpected member names, duplicates, links, extended headers, unsupported tar
header formats and malformed or
truncated tar framing. Limits are 4,096 tar members, 512 unique tags, 4 MiB per
metadata read, 32 MiB total metadata reads and 1 MiB trailing tar padding.
Docker configuration and OCI manifest metadata are verified against their
SHA-256 identifiers; referenced layer members must exist. Hybrid OCI index
and Docker manifest tag mappings must agree. Nested multi-platform indexes
and pure OCI archives are rejected. The Docker daemon performs layer decoding
and loading; forge-publish does not independently hash every layer or sandbox
Docker's archive parser. Only accept archives from trusted producers.

Existing local tags are rejected conservatively even when they reference the
same image. All embedded tags are checked, not just the selected tag. The same
open file is passed to Docker through stdin without an archive-sized Python
allocation. File size and timestamps are checked before and after loading;
this is not protection against a malicious concurrent writer. Use a stable
archive file and serialize daemon operations. No push is attempted if loading
fails or the resulting tag identities disagree. Partial loading can leave
images and tags behind; the CLI does not delete them automatically.


## Docker release manifests

Batch publication shares the single-image Docker source, TLS, tag and
archive validation routines. Manifests have bounded size and entry count
and reject unknown fields, implicit destinations and cross-entry tag
conflicts. All local preflight checks precede token resolution.
Archive streams remain open from inspection through loading; the original
file signatures are checked again. All remote destinations are checked
before mutation and checked again immediately before their corresponding
publication. One temporary authenticated Docker configuration is cleaned
up on success or error. The same daemon and registry are used throughout.

A manifest is not a transaction: serialize daemon access and remote writers,
use trusted stable files, and verify registry state after errors. No
successful remote upload or local tag is deleted for rollback. The summary
records the outcome observed by the CLI, not an atomic registry commit.

The TLS policy is shared by every remote preflight and recheck in the batch.
Per-entry TLS overrides are not supported.

## Self-update

Updates are explicit and use the public PyPI HTTPS index, not Forgejo.
The updater compares PEP 440 versions, requires a compatible non-yanked
stable wheel, refuses downgrades and uses an exact version constraint for
the installation. It verifies the installed distribution version in a
fresh Python process before reporting success. Check and dry-run do not
install packages or create an update constraint file.

Version checks do not require a supported installation manager or write
access. Mutation and update dry-runs require a verified standard pipx
(pip backend), isolated pip virtual environment, personal base Python
installation under the user's home, or an existing standard user-site
installation. The original scope is preserved: only the user-site case
uses `--user`. User-site paths must be enabled and personal; custom
PYTHONUSERBASE paths and externally managed Python (including the PEP 668
marker) are refused. Personal base Python and site-package directories must
be writable and inside the user's home; on POSIX they must be owned by the
non-root user. This is a conservative location check, not an ACL audit.
Editable, direct-URL, pinned, multiple or ambiguous installations, known
private-index or custom trust configurations are refused for mutation. Indexed pip installations do
not record their historical index; only use the command for installations
known to originate from public PyPI. Use your original manager for all
other installations. Package availability and yank status may change
between the check and install.

Package manager subprocesses receive a restricted environment, not
Forgejo tokens, inherited Python injection variables or arbitrary pip
configuration. Pip uses the public index, disables keyring and source
builds, and ignores local pip configuration. The update does not load or
change Forgejo settings. The package manager is responsible for wheel
installation and dependency resolution; this is not a transactional
rollback mechanism. Trusted local interpreters, package managers and
user directories are prerequisites.

On Windows the running executable may be locked. A verified launcher
invocation creates a worker using the active interpreter and a restricted
environment. An inherited process handle identifies the exact launcher
process without relying on PID reuse; the worker waits for exit, revalidates
the installation scope, installed version and selected release, then runs
the package manager. The initial command reports only that the worker
started, not that installation succeeded. Read the displayed temporary
status log for the final success/failure; the file contains no token and can
be deleted after completion. A failed identity check or wait does not update
packages. The direct Python module invocation remains synchronous. No
administrator escalation is used. Do not run multiple updates concurrently.
