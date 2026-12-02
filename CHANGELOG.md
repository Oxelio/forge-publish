# CHANGELOG

<!-- version list -->

## v2.6.0 (2026-12-02)

### Features

- **cli**: Publish Docker release sets and unify TLS policy
  ([#105](https://github.com/Oxelio/forge-publish/pull/105),
  [`cdd98bc`](https://github.com/Oxelio/forge-publish/commit/cdd98bc5d4561bd71018da4d1000259022804c51))


## v2.5.2 (2026-12-02)

### Bug Fixes

- **tls**: Support system certificate trust stores for private Forgejo registries
  ([`5452e06`](https://github.com/Oxelio/forge-publish/commit/5452e06bd8c52ddb8178d4717b2b2a47e543dcd7))


## v2.5.1 (2026-12-02)

### Bug Fixes

- **cli**: Repair self-update on Windows and personal pip installations
  ([`218866f`](https://github.com/Oxelio/forge-publish/commit/218866f7aa4b1cbe4004036c91784948ebc6ef28))


## v2.5.0 (2026-12-02)

### Features

- **cli**: Publish Docker archives and add self-update
  ([`2fa4be1`](https://github.com/Oxelio/forge-publish/commit/2fa4be176d02245ef45eb6c6c2603186a24dfa4e))


## v2.4.0 (2026-12-02)

### Chores

- **deps**: Align uv 0.13.1 generator and tooling constraints
  ([#82](https://github.com/Oxelio/forge-publish/pull/82),
  [`c183546`](https://github.com/Oxelio/forge-publish/commit/c183546c10fcf136449ee8a00685fb9f230b69e2))

- **deps**: Bump actions/setup-node from 7.0.0 to 7.1.0
  ([#81](https://github.com/Oxelio/forge-publish/pull/81),
  [`acc34f1`](https://github.com/Oxelio/forge-publish/commit/acc34f161a5ae2db29256309c1f1d4dc633add90))

- **deps**: Bump actions/upload-artifact from 7.0.1 to 7.0.2
  ([#79](https://github.com/Oxelio/forge-publish/pull/79),
  [`63f3136`](https://github.com/Oxelio/forge-publish/commit/63f3136548a71942f25ac3932a9cd2c83f99263f))

### Continuous Integration

- Bump actions/create-github-app-token from 3.2.0 to 3.3.0
  ([#80](https://github.com/Oxelio/forge-publish/pull/80),
  [`aa7da82`](https://github.com/Oxelio/forge-publish/commit/aa7da82294ffb9507fa564bbdc2bcc82e51d5287))

- Bump actions/create-github-app-token from 3.3.0 to 3.4.0
  ([#94](https://github.com/Oxelio/forge-publish/pull/94),
  [`94ddb97`](https://github.com/Oxelio/forge-publish/commit/94ddb9789c3b4ba8334d5796df2e3dd8b43a2bce))

- Bump actions/dependency-review-action from 5.0.0 to 5.0.1
  ([#95](https://github.com/Oxelio/forge-publish/pull/95),
  [`f3d258d`](https://github.com/Oxelio/forge-publish/commit/f3d258df77449cc063b47ee64938a54271bbc707))

- Bump actions/setup-python from 7.0.0 to 7.1.0
  ([#86](https://github.com/Oxelio/forge-publish/pull/86),
  [`12cf619`](https://github.com/Oxelio/forge-publish/commit/12cf619aaeab5bdab8d8cd269ade98bcd6152d11))

- Bump pypa/gh-action-pypi-publish from 1.14.2 to 1.14.3
  ([#85](https://github.com/Oxelio/forge-publish/pull/85),
  [`696c96e`](https://github.com/Oxelio/forge-publish/commit/696c96e64889defce54dfbc6c25c89987c360546))

- Bump SonarSource/sonarqube-scan-action from 7.0.0 to 8.3.0
  ([#76](https://github.com/Oxelio/forge-publish/pull/76),
  [`79d1dc7`](https://github.com/Oxelio/forge-publish/commit/79d1dc7b2583fce1b7015cf6ad00874e4c79729c))

- Bump SonarSource/sonarqube-scan-action from 8.3.0 to 8.5.0
  ([#92](https://github.com/Oxelio/forge-publish/pull/92),
  [`f5e740f`](https://github.com/Oxelio/forge-publish/commit/f5e740fe5ad48389cd8a87390905b3e0c471328d))

- Bump the python-tooling group across 1 directory with 13 updates
  ([#93](https://github.com/Oxelio/forge-publish/pull/93),
  [`25ec429`](https://github.com/Oxelio/forge-publish/commit/25ec4298e275961efa8c2d03b9b6dfdc625a4c87))

- Bump the python-tooling group with 2 updates
  ([#96](https://github.com/Oxelio/forge-publish/pull/96),
  [`3651176`](https://github.com/Oxelio/forge-publish/commit/365117665e07d443c07631b2fbf6e2a4a26249e2))

- Enforce Sonar in quality checks ([#74](https://github.com/Oxelio/forge-publish/pull/74),
  [`c23e564`](https://github.com/Oxelio/forge-publish/commit/c23e5649d1d71046317715173bdc08c49f801e05))

- Keep official Dependabot Sonar checks secret-free
  ([#83](https://github.com/Oxelio/forge-publish/pull/83),
  [`0c82cd7`](https://github.com/Oxelio/forge-publish/commit/0c82cd7c4dbbb646bce03865e106ef685aed2b52))

- Prepare non-blocking SonarQube Cloud analysis
  ([#73](https://github.com/Oxelio/forge-publish/pull/73),
  [`77deec0`](https://github.com/Oxelio/forge-publish/commit/77deec02babf997b9ba6f0afeed915f69944431d))

- Update Python tooling dependencies ([#87](https://github.com/Oxelio/forge-publish/pull/87),
  [`fc109e0`](https://github.com/Oxelio/forge-publish/commit/fc109e0bb7734d59c445f811de02f99e5adbc17e))

- Validate coverage artifact downloads with v8.0.2
  ([#78](https://github.com/Oxelio/forge-publish/pull/78),
  [`da95f59`](https://github.com/Oxelio/forge-publish/commit/da95f59c638c43ea256095622ba5ec1f12d79647))

### Documentation

- **readme**: Add live project health badges
  ([#75](https://github.com/Oxelio/forge-publish/pull/75),
  [`28e8612`](https://github.com/Oxelio/forge-publish/commit/28e86125c5de7023d08770381e5974d9cd8c3845))

### Features

- **docker**: Publish local images to Forgejo
  ([`0147947`](https://github.com/Oxelio/forge-publish/commit/0147947ef2f4597ad05dd80c6bcbbed20c2b1215))


## v2.3.0 (2026-10-06)

### Continuous Integration

- Test supported Forgejo lines weekly ([#70](https://github.com/Oxelio/forge-publish/pull/70),
  [`a945794`](https://github.com/Oxelio/forge-publish/commit/a945794dbfa2c7c3c7b23ecc09add5ba5a6fe523))

### Documentation

- **repo**: Document squash-only pull request policy
  ([#71](https://github.com/Oxelio/forge-publish/pull/71),
  [`3156785`](https://github.com/Oxelio/forge-publish/commit/31567857f8334a340d495e845a13eff7c4b0818d))

- **security**: Add private vulnerability reporting policy
  ([#69](https://github.com/Oxelio/forge-publish/pull/69),
  [`ba0a5fd`](https://github.com/Oxelio/forge-publish/commit/ba0a5fd17d02d7f05666572ee3bbeca1a20bfa48))

### Features

- **distribution**: Publish validated releases to PyPI
  ([#72](https://github.com/Oxelio/forge-publish/pull/72),
  [`dabb623`](https://github.com/Oxelio/forge-publish/commit/dabb623b4bbe9326b6c14b0c96cbc26aedce7990))


## v2.2.1 (2026-10-06)

### Bug Fixes

- **security**: Remove plaintext npm token storage and document CodeQL
  ([#68](https://github.com/Oxelio/forge-publish/pull/68),
  [`9cf620d`](https://github.com/Oxelio/forge-publish/commit/9cf620d52c9ff54a63f571b4e51cd8f36277940c))


## v2.2.0 (2026-10-05)

### Build System

- **deps**: Generate universal tooling constraints
  ([`59b5c2b`](https://github.com/Oxelio/forge-publish/commit/59b5c2b31dda78df63b90b1ae10ab8be48042289))

### Chores

- **deps**: Bump actions/attest from 4.2.1 to 4.2.2
  ([`a18bc84`](https://github.com/Oxelio/forge-publish/commit/a18bc845cace871ba678393b8c37470ef1b89b9e))

### Continuous Integration

- **integration**: Restrict Forgejo exposure and token scope
  ([`c136511`](https://github.com/Oxelio/forge-publish/commit/c136511b17a6b34478e931c78c7bbacbfa10cacf))

- **types**: Add a reproducible Pyright baseline
  ([`686835d`](https://github.com/Oxelio/forge-publish/commit/686835d169d7a3f350752bbc246f5600bc3864ea))

### Features

- **release**: Publish a validated runtime SBOM
  ([`c927e77`](https://github.com/Oxelio/forge-publish/commit/c927e77ece1b5e24be7f84d1fd267f1bf78dee0c))


## v2.1.0 (2026-10-05)

### Features

- **release**: Publish checksums and provenance attestations
  ([`58e6aa7`](https://github.com/Oxelio/forge-publish/commit/58e6aa76bd96a4a68d09e896ed018a353c73e3c9))


## v2.0.0 (2026-10-05)

### Bug Fixes

- **npm**: Enforce safe pack scripts with npm 11
  ([`c9971a2`](https://github.com/Oxelio/forge-publish/commit/c9971a2de98717a638cb0e7d5f3d7171919c3baa))

### Chores

- **npm**: Checkpoint issue 40 pending compatibility decision
  ([`6dcffeb`](https://github.com/Oxelio/forge-publish/commit/6dcffeb17f2363694f2e85865f805472d8a61392))


## v1.0.6 (2026-10-04)

### Bug Fixes

- **deb**: Guard parser errors with bounded fuzz coverage
  ([`3a8ff82`](https://github.com/Oxelio/forge-publish/commit/3a8ff8277e5b7c5a289f62f669276cbb9a350352))


## v1.0.5 (2026-10-04)

### Bug Fixes

- **config**: Handle URL parser errors
  ([`83a08b5`](https://github.com/Oxelio/forge-publish/commit/83a08b52dbeaa97a3f3897c3b7772374044a8401))


## v1.0.4 (2026-10-04)

### Bug Fixes

- **deb**: Handle malformed tar extension errors
  ([`db658fa`](https://github.com/Oxelio/forge-publish/commit/db658fa674f41c63ee668a1a0ce39df6b81a6436))


## v1.0.3 (2026-10-04)

### Bug Fixes

- **client**: Reject package API redirects
  ([`08de9db`](https://github.com/Oxelio/forge-publish/commit/08de9db5cbeef57f445ef9259727d9643552ba63))

- **deb**: Bound control archive decoder memory
  ([`9722a32`](https://github.com/Oxelio/forge-publish/commit/9722a32edb2afe660d8e3d9a0d766d3e126b833d))


## v1.0.2 (2026-10-04)

### Bug Fixes

- **deb**: Bound debian-binary member reads
  ([`0621f04`](https://github.com/Oxelio/forge-publish/commit/0621f04aec7a2fdc7dec849d23ddc20986ca6c7f))

### Chores

- Ignore XML coverage report
  ([`fd31172`](https://github.com/Oxelio/forge-publish/commit/fd31172fcc2bd4799845dc984d58f2356ce4a15d))

### Continuous Integration

- Add dependency review gate
  ([`b9b546a`](https://github.com/Oxelio/forge-publish/commit/b9b546a702b32a58e22f1117c7de90783d0e0fd8))

- Export XML coverage report
  ([`78a943f`](https://github.com/Oxelio/forge-publish/commit/78a943f9e5e5d23b1d44b2f6a7905562845db6cb))

### Documentation

- Document dependency review gate
  ([`2fa3049`](https://github.com/Oxelio/forge-publish/commit/2fa30497a0582baebdef25008689b4bf0fb5802b))


## v1.0.1 (2026-10-02)

### Bug Fixes

- Normalize package and config decoding errors
  ([#48](https://github.com/Oxelio/forge-publish/pull/48),
  [`646b436`](https://github.com/Oxelio/forge-publish/commit/646b43629766d9a65c1dfc29dde9ff27b951f9cb))

### Chores

- **deps**: Bump click from 8.1.8 to 8.5.0 ([#25](https://github.com/Oxelio/forge-publish/pull/25),
  [`4e9ea4b`](https://github.com/Oxelio/forge-publish/commit/4e9ea4b679f66f8c4a13951d27e7210ac7727785))

- **deps**: Bump python-semantic-release from 10.6.2 to 10.7.0
  ([#27](https://github.com/Oxelio/forge-publish/pull/27),
  [`c437172`](https://github.com/Oxelio/forge-publish/commit/c43717271be841c9aac7fd5a3fe928bdf575fc83))


## v1.0.0 (2026-09-30)

### Chores

- Make Python tooling reproducible ([#24](https://github.com/Oxelio/forge-publish/pull/24),
  [`c0c533e`](https://github.com/Oxelio/forge-publish/commit/c0c533e017e8438e2eae644c027f909dfddd2739))

- **deps**: Bump actions/setup-node from 6.5.0 to 7.0.0
  ([#20](https://github.com/Oxelio/forge-publish/pull/20),
  [`6952a30`](https://github.com/Oxelio/forge-publish/commit/6952a309c4e636c38a8d812f1c92e4b33832c38f))

- **release**: Prepare 1.0.0 [release:major]
  ([#28](https://github.com/Oxelio/forge-publish/pull/28),
  [`86c018e`](https://github.com/Oxelio/forge-publish/commit/86c018e6e54f02a4861c8081211d44df2bedcb26))

### Documentation

- Clarify npm prerelease version requirements
  ([#21](https://github.com/Oxelio/forge-publish/pull/21),
  [`2e63bf1`](https://github.com/Oxelio/forge-publish/commit/2e63bf19b06256874e9907c4a8516de15f75c1d3))

- **security**: Define npm environment policy
  ([#23](https://github.com/Oxelio/forge-publish/pull/23),
  [`e4d2d0a`](https://github.com/Oxelio/forge-publish/commit/e4d2d0a4668161131f37ccb7ee8b2b6bdc050d49))

### Testing

- Validate minimum and bundled npm versions ([#22](https://github.com/Oxelio/forge-publish/pull/22),
  [`c07780c`](https://github.com/Oxelio/forge-publish/commit/c07780ca078f921ca18dc8657df1657c2b7b5f0f))


## v0.1.0 (2026-09-24)

- Initial Release
