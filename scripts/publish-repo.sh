#!/usr/bin/env bash
# Build both architecture trees of the public [linxira] repository in one run.
# `any` packages are architecture-independent and are copied into both trees;
# x86_64 and aarch64 artifacts go only into their own tree.
set -euo pipefail

: "${LINXIRA_GPG_PRIVATE_KEY:?LINXIRA_GPG_PRIVATE_KEY is required}"
: "${LINXIRA_GPG_FINGERPRINT:?LINXIRA_GPG_FINGERPRINT is required}"

if [[ ! "$LINXIRA_GPG_FINGERPRINT" =~ ^[0-9A-Fa-f]{40}$ ]]; then
  echo "LINXIRA_GPG_FINGERPRINT must be a full 40-hex fingerprint" >&2
  exit 1
fi

install -d -m700 "$HOME/.gnupg"
printf '%s\n' "$LINXIRA_GPG_PRIVATE_KEY" | gpg --batch --import

imported_fingerprint=$(gpg --batch --with-colons --fingerprint "$LINXIRA_GPG_FINGERPRINT" \
  | awk -F: '$1 == "fpr" { print toupper($10); exit }')
expected_fingerprint=${LINXIRA_GPG_FINGERPRINT^^}

if [[ "$imported_fingerprint" != "$expected_fingerprint" ]]; then
  echo "Imported signing key does not match LINXIRA_GPG_FINGERPRINT" >&2
  exit 1
fi

repo_dir=${1:?repository output directory is required}
staging=$(mktemp -d)
trap 'rm -rf "$staging"' EXIT
mkdir -p "$repo_dir/x86_64" "$repo_dir/aarch64"

find artifacts -type f -name '*.pkg.tar.zst' -exec cp -f {} "$staging/" \;
shopt -s nullglob
staged=("$staging"/*.pkg.tar.zst)
if (( ${#staged[@]} == 0 )); then
  echo "No packages were downloaded" >&2
  exit 1
fi

for package in "${staged[@]}"; do
  arch=$(pacman -Qip "$package" | awk -F': ' '$1 == "Architecture" { print $2; exit }')
  case "$arch" in
    any)
      cp -f "$package" "$repo_dir/x86_64/"
      cp -f "$package" "$repo_dir/aarch64/"
      ;;
    x86_64)
      cp -f "$package" "$repo_dir/x86_64/"
      ;;
    aarch64)
      cp -f "$package" "$repo_dir/aarch64/"
      ;;
    *)
      echo "Unsupported package architecture: $arch ($package)" >&2
      exit 1
      ;;
  esac
done

: "${LINXIRA_GPG_PASSPHRASE:?LINXIRA_GPG_PASSPHRASE is required for signing}"

for arch in x86_64 aarch64; do
  mapfile -t packages < <(find "$repo_dir/$arch" -maxdepth 1 -type f -name '*.pkg.tar.zst' -print | sort)
  if (( ${#packages[@]} == 0 )); then
    echo "No $arch packages were selected" >&2
    exit 1
  fi

  for package in "${packages[@]}"; do
    gpg --batch --yes --pinentry-mode loopback --passphrase "$LINXIRA_GPG_PASSPHRASE" \
      --local-user "$expected_fingerprint" --detach-sign "$package"
  done

  (
    cd "$repo_dir/$arch"
    rm -f linxira.db linxira.db.tar.* linxira.files linxira.files.tar.* \
      linxira.db.sig linxira.files.sig linxira.gpg SHA256SUMS
    repo-add --sign --key "$expected_fingerprint" linxira.db.tar.zst ./*.pkg.tar.zst
    cp --remove-destination -f linxira.db.tar.zst linxira.db
    cp --remove-destination -f linxira.files.tar.zst linxira.files
    for file in linxira.db linxira.db.tar.zst linxira.files linxira.files.tar.zst; do
      gpg --batch --yes --pinentry-mode loopback --passphrase "$LINXIRA_GPG_PASSPHRASE" \
        --local-user "$expected_fingerprint" --detach-sign "$file"
    done
    sha256sum ./*.pkg.tar.zst linxira.db linxira.db.tar.zst \
      linxira.files linxira.files.tar.zst > SHA256SUMS
  )
  gpg --batch --armor --export "$expected_fingerprint" > "$repo_dir/$arch/linxira.gpg"
done
