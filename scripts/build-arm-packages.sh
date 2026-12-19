#!/usr/bin/env bash
# Build the four arch-specific Linxira packages for aarch64 inside an Arch Linux
# ARM rootfs (the workflow imports ArchLinuxARM-aarch64-latest.tar.gz as a
# Docker image and runs this script as root). Zeta packages are built by their
# own release pipeline and are intentionally excluded.
set -euo pipefail

workspace=${1:-/workspace}

# Prefer the official Arch Linux ARM mirror on GitHub's US runners; keep the
# mirror override for local builds. Multiple Server lines let pacman fail over.
if [[ -n "${ALARM_MIRROR:-}" ]]; then
  mirrors=("$ALARM_MIRROR")
else
  mirrors=(
    http://mirror.archlinuxarm.org
    https://mirrors.aliyun.com/archlinuxarm
    https://mirrors.tuna.tsinghua.edu.cn/archlinuxarm
  )
fi
for mirror in "${mirrors[@]}"; do
  printf 'Server = %s/$arch/$repo\n' "$mirror"
done > /etc/pacman.d/mirrorlist

# pacman 7.x download sandbox uses Landlock + the unprivileged alpm user,
# which is not available in an unprivileged Docker container.
sed -i '/^DownloadUser[[:space:]]*=/d' /etc/pacman.conf
if ! grep -q '^DisableSandbox' /etc/pacman.conf; then
  sed -i '/^\[options\]/a DisableSandbox\nDisableSandboxFilesystem\nDisableSandboxSyscalls' /etc/pacman.conf
fi
if ! grep -q '^DisableDownloadTimeout' /etc/pacman.conf; then
  sed -i '/^\[options\]/a DisableDownloadTimeout' /etc/pacman.conf
fi

if ! pacman-key --list-keys > /dev/null 2>&1; then
  pacman-key --init
  pacman-key --populate archlinuxarm
fi

pacman -Syu --noconfirm
pacman -S --noconfirm base-devel git sudo curl icu krb5 xz zstd

# Arch Linux ARM does not package dotnet-sdk-10.0. Install the official
# Microsoft .NET 10 arm64 SDK so shelly can publish its linux-arm64 AOT apps.
if ! command -v dotnet > /dev/null 2>&1; then
  curl -fsSL --retry 3 https://dot.net/v1/dotnet-install.sh -o /tmp/dotnet-install.sh
  bash /tmp/dotnet-install.sh --channel 10.0 --architecture arm64 --install-dir /usr/share/dotnet
  ln -sf /usr/share/dotnet/dotnet /usr/bin/dotnet
fi
dotnet --info | sed -n '1,14p'

useradd --create-home builder 2> /dev/null || true
printf 'builder ALL=(ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/builder
chmod 440 /etc/sudoers.d/builder
artifacts_dir="$workspace/arm-artifacts"
install -d -o builder -g builder "$artifacts_dir"

for package in shelly calamares linxira-bio-sdk linxira-hwd-detector; do
  echo "==> building $package for aarch64"
  package_dir="$workspace/packages/$package"
  chown -R builder:builder "$package_dir"
  # Set PKGDEST explicitly: Arch Linux ARM's makepkg.conf may point elsewhere.
  su -s /bin/bash builder -c \
    "cd '$package_dir' && PKGDEST='$artifacts_dir' makepkg --syncdeps --noconfirm --clean --cleanbuild"
done

# Arch Linux ARM's makepkg.conf defaults to .pkg.tar.xz. Repack to .zst so
# both architectures publish the same package format expected by the
# signing/upload jobs and repository tooling.
shopt -s nullglob
for archive in "$artifacts_dir"/*.pkg.tar.xz; do
  xz -dc "$archive" | zstd -q -T0 -o "${archive%.xz}.zst"
  rm -f "$archive"
done

ls -lh "$workspace/arm-artifacts"
