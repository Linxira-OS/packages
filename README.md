# Linxira OS Packages

Official Arch Linux package definitions and repository publishing workflow for
Linxira OS.

Maintainer recovery, workstation rebuild, and release handoff instructions are
in [`docs/MAINTAINER_HANDOFF.md`](docs/MAINTAINER_HANDOFF.md).

## Repository layout

- `packages/`: one pinned PKGBUILD per Linxira-owned package or explicitly
  adopted source-built integration package
- `scripts/check-boundaries.sh`: rejects accidental replacement of upstream
  CachyOS packages and tool identities, and enforces the x86_64/aarch64 support
  matrix (Zeta remains x86_64-only)
- `scripts/build-arm-packages.sh`: builds the 4 aarch64-specific packages inside
  an Arch Linux ARM rootfs
- `scripts/verify-arm-repo.sh`: runs `repo-add` and pacman dependency resolution
  against the full 21-package aarch64 set and Arch Linux ARM core/extra
- `.github/workflows/packages.yml`: isolated Arch + Arch Linux ARM container
  builds, verification, signing, multi-architecture `repo-add`, and GitHub Pages
  deployment

## Architectures

The `[linxira]` repository publishes two architecture trees from the same
21 non-Zeta packages:

- **x86_64**: all 21 packages.
- **aarch64**: 17 `arch=('any')` packages (architecture-independent, shared
  artifacts) plus 4 packages rebuilt natively on Arch Linux ARM:
  `calamares`, `linxira-bio-sdk`, `linxira-hwd-detector`, and `shelly`.

Zeta (`linxira-zeta*`) is x86_64-only and is published through its own
`zeta-repo` release, not the main repository. The ARM build runs on GitHub's
native `ubuntu-24.04-arm` runners inside an imported Arch Linux ARM rootfs;
`aarch64` packages are indexed and dependency-resolved with pacman during CI
before publication. Arch Linux ARM does not ship `dotnet-sdk-10.0`; the ARM
build installs the official Microsoft .NET 10 arm64 SDK for Shelly only.

Repository URLs:

```ini
[linxira]
SigLevel = Required DatabaseOptional
Server = https://linxira-os.github.io/linxira-packages/$arch
```

## Trust model

Every source package is pinned to a Git commit or immutable source archive.
Each CI matrix job starts from a fresh official `archlinux:base-devel` image
and runs a clean `makepkg` build.
Publishing is disabled unless the repository has these secrets:

- `LINXIRA_GPG_PRIVATE_KEY`: armored export of a dedicated package-signing
  subkey
- `LINXIRA_GPG_FINGERPRINT`: full 40-hex fingerprint of that key

The exported CI signing subkey should not have a passphrase. Keep the primary
certification key offline. Package files and repository databases are signed;
GitHub Pages only receives public packages, signatures, databases, and the
public key.

After the key is configured, run the `Build and publish packages` workflow with
`publish` enabled. The repository URL is:

```ini
[linxira]
SigLevel = Required DatabaseOptional
Server = https://linxira-os.github.io/packages/$arch
```

Do not add this stanza to an ISO until `linxira-keyring` is built from the
approved public key and installed before the repository is enabled.

## Software Discovery

Once `[linxira]` is enabled, pacman and supported graphical frontends can
discover Linxira packages through normal repository metadata. Linxira Catalog
provides reviewed workstation and scientific profiles. Linxira Welcome displays
that catalog and fixed system entry points without performing package
transactions. Shelly provides post-install management of Arch packages, AUR
packages, Flatpaks, and AppImages.

Third-party recommended applications are installed from their declared source
(Arch, Flatpak, vendor repository, or reviewed Linxira package). Listing an
application does not make Linxira its binary redistributor or maintainer.

## Shelly Exception

`shelly` is a source-built GPL-3.0 package maintained as an explicit Linxira
packaging exception. Its recipe pins an upstream commit and source checksum,
removes the unsafe GUI action that deletes pacman's lock file, and never uses
CachyOS, AUR, or Seafoam binary repositories as build inputs.

Shelly is optional post-install software. It is not an installer dependency,
does not run during Calamares installation, and does not automatically enable
AUR, Flathub, or any third-party repository.

## Calamares Exception

`calamares` is an explicitly adopted installer framework package. Its recipe
builds the official 3.3.14 release archive pinned by the SHA-256 published
upstream. It does not consume the CachyOS fork, package, or repository.

Distribution-specific storage policy, target package manifests, branding, and
offline repository configuration remain in the Direct-Arch ISO profile. The
Calamares package contains the framework and upstream modules only.

## Linxira Update

`linxira-update` is the Linxira-owned continuation of the GPL-3.0
Cachy-Update/Arch-Update code line. It is built from the pinned public Linxira
source commit and installs only Linxira command, desktop, state, icon, and
systemd identities. Official pacman repositories are the default update scope;
AUR and Flatpak updates require explicit user opt-in.

## Gaming Manager

`linxira-gaming-manager` is a user-scoped library and compatibility workspace.
It discovers Steam and imported games, launches through fixed argument arrays,
detects external compatibility tools, and delegates encrypted backups to
restic. It contains no package manager, system service, Polkit policy, or root
helper.

## Completion Agent

`linxira-completion-agent` reads the catalog-bound installer selection receipt
and presents pending online work after first login. It delegates only reviewed
Arch leaves to `linxira-components`; third-party and review-channel providers
remain visible and deferred. The agent accepts no package names, commands, URLs,
or repository definitions from the UI.

## Hardware And Driver Manager

`linxira-hwd-detector` is a GPL-3.0-only, detector-only derivative of CHWD
1.23.0. It reads fixed Linux hardware evidence and emits versioned JSON; it has
no package, hook, command, or mutation surface.

`linxira-hardware-driver-manager` consumes that fixed detector contract and
creates read-only reports and immutable user-state plans for reviewed policy
IDs. The initial package has no privileged apply backend, Polkit policy, system
service, package mutation, or arbitrary command/path input.

## Kernel And Recovery

`linxira-kernel-manager` reports the fixed `linux` and `linux-lts` support
matrix, matching headers, boot images, GRUB entries, exact DKMS state, and
reboot evidence. It saves only fixed-operation review plans.

`linxira-recovery-diagnostics` reports installed/live Btrfs, Timeshift,
grub-btrfs, pacman lock, keyring, boot, and fixed `/mnt` chroot readiness. Its
support bundle is structured, recursively redacted, private, and never
uploaded. Pacman-lock diagnosis and live-chroot readiness use the shared
root-owned transaction service; kernel changes and all mutating recovery
operations remain disabled.

## Upstream Sync

A daily scheduled workflow keeps pinned self-owned packages aligned with
official upstream releases:

- `upstream-sync.toml`: allowlist mapping each package to its source
  repository. Packages absent from the list are never bumped automatically
  (`calamares`, `shelly` are external; `linxira-keyring` has no version pin).
- `scripts/sync-upstream.py`: reads GitHub `releases/latest` for every tracked
  repository, skips draft/prerelease releases and non-version tags, rewrites
  `pkgver` / `_commit` / the matching `sha256sums` entry, resets `pkgrel=1`
  on version changes. Entries with `mode = "assets"` (the Zeta suite) instead
  repack release assets: every `source` entry's checksum is refreshed from
  the release's `SHA256SUMS.txt`, and same-version checksum drift (upstream
  re-upload) bumps `pkgrel`. Run it locally in check mode with
  `python3 scripts/sync-upstream.py`.
- `.github/workflows/auto-bump.yml`: cron (`0 20 * * *` UTC) plus manual
  dispatch; opens one grouped bump PR when pins lag behind releases.

Merge bump PRs with **squash merge** so the commit subject keeps the
`chore(bump)` marker: that marker auto-triggers the signing and publishing
path in `packages.yml`, which additionally syncs artifacts to
`Linxira-OS/linxira-packages` and cuts a `sync-*` release there
(`scripts/deploy-to-linxira-packages.sh`). Regular pushes keep the previous
behavior: build only, publish stays manual.

Required secrets for the automatic publish leg:

- `LINXIRA_CI_TOKEN`: PAT with `contents:write` on
  `Linxira-OS/linxira-packages` (cross-repo push, release creation)
- `LINXIRA_GPG_PRIVATE_KEY`, `LINXIRA_GPG_FINGERPRINT`,
  `LINXIRA_GPG_PASSPHRASE`: already documented above

Caveat: GitHub disables scheduled workflows after ~60 days without repository
activity; run `auto-bump.yml` manually once if it gets disabled.

## Licensing and release evidence

- 每个 PKGBUILD 的 `license=` 必须与上游/本仓声明一致；分发二进制必须安装
  `/usr/share/licenses/<pkg>/`（`scripts/check-boundaries.sh` 不替代这件事）。
- 构建期由 `scripts/generate-notices.py` 生成 `THIRD-PARTY-NOTICES.md`、
  `SOURCE-OFFER`、`license-manifest.json`，写入镜像的 `/usr/share/doc/linxira/`。
- 发布 manifest 必须绑定这三份文件的路径与 SHA-256（见 `linxira-os/docs/RELEASE_STANDARD.md`）。
- 修改过上游代码的包，必须在该包 `UPSTREAM.md` 写明上游、提交与本地改动。
