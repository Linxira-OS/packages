#!/usr/bin/env bash
# Verify that aarch64 artifacts plus the architecture-independent packages can
# be indexed by repo-add and resolved by pacman against Arch Linux ARM repos.
# Runs as root inside an Arch Linux ARM rootfs; artifacts/ is mounted read-only-ish.
set -euo pipefail

workspace=${1:-/workspace}

if [[ -n "${ALARM_MIRROR:-}" ]]; then
  mirrors=("$ALARM_MIRROR")
else
  mirrors=(
    http://mirror.archlinuxarm.org
    https://mirrors.aliyun.com/archlinuxarm
    https://mirrors.tuna.tsinghua.edu.cn/archlinuxarm
  )
fi
server_lines=''
for mirror in "${mirrors[@]}"; do
  server_lines+="Server = $mirror/\$arch/\$repo"$'\n'
done
printf '%s' "$server_lines" > /etc/pacman.d/mirrorlist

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
pacman -Syu --noconfirm > /dev/null

expected=0
for pkgbuild in "$workspace"/packages/*/PKGBUILD; do
  name=$(basename "$(dirname "$pkgbuild")")
  case "$name" in
    linxira-zeta*) continue ;;
  esac
  expected=$((expected + 1))
done

repo=$(mktemp -d)
while IFS= read -r -d '' package; do
  arch=$(pacman -Qip "$package" | awk '$1 == "Architecture" { print $3; exit }')
  case "$arch" in
    any | aarch64) cp -f "$package" "$repo/" ;;
  esac
done < <(find "$workspace/artifacts" -type f -name '*.pkg.tar.zst' -print0)

shopt -s nullglob
packages=("$repo"/*.pkg.tar.zst)
if (( ${#packages[@]} != expected )); then
  echo "expected $expected aarch64-repo packages, found ${#packages[@]}" >&2
  exit 1
fi

repo-add "$repo/linxira.db.tar.zst" "${packages[@]}" > /dev/null
test -s "$repo/linxira.db.tar.zst"

db=$(mktemp -d)
mkdir -p "$db/local" "$db/sync"
cat > "$db/pacman.conf" << EOF
[options]
Architecture = aarch64
SigLevel = Never
DisableDownloadTimeout
[core]
$server_lines
[extra]
$server_lines
[linxira]
Server = file://$repo
EOF

pacman -Sy --noconfirm --config "$db/pacman.conf" --dbpath "$db" --logfile "$db/pacman.log" > /dev/null

for package in "${packages[@]}"; do
  name=$(pacman -Qp "$package" | awk '{ print $1; exit }')
  pacman -Sp --config "$db/pacman.conf" --dbpath "$db" --logfile "$db/pacman.log" "$name" > /dev/null
  echo "OK: $name"
done

echo "verified ${#packages[@]} aarch64-repo packages and repository database indexing"
