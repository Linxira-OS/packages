#!/usr/bin/env bash
# 把刚构建+签名好的包增量发布到公开仓 Linxira-OS/linxira-packages 并打 Release。
#
# 前置（由 packages.yml 的 publish job 提供）：
#   - ./artifacts/            本轮构建产物（download-artifact 结果）
#   - LINXIRA_CI_TOKEN        PAT，需对 Linxira-OS/linxira-packages 有 contents:write
#   - LINXIRA_GPG_*           签名三件套（见 README「密钥」）
#   - $1                      发布说明（取触发提交的 subject）
#
# 流程：克隆公开仓 → arch 容器内按包架构分发到 x86_64/ 与 aarch64/，
# 去重并清理孤儿包 → 全量重建每个架构的 db/files → 签名 → 提交推送 →
# 为 x86_64 生成 SHA256SUMS 并创建 GitHub Release。
set -euo pipefail

: "${LINXIRA_CI_TOKEN:?缺少 secret LINXIRA_CI_TOKEN（对 linxira-packages 需要 contents:write）}"
: "${LINXIRA_GPG_PRIVATE_KEY:?}" "${LINXIRA_GPG_FINGERPRINT:?}" "${LINXIRA_GPG_PASSPHRASE:?}"
summary=${1:?用法: deploy-to-linxira-packages.sh "<发布说明>"}

TARGET_REPO="Linxira-OS/linxira-packages"
work="$(mktemp -d)"
trap 'rm -rf "$work" || true' EXIT
git clone --depth 1 \
  "https://x-access-token:${LINXIRA_CI_TOKEN}@github.com/${TARGET_REPO}.git" \
  "$work/repo"

docker run --rm \
  -e LINXIRA_GPG_PRIVATE_KEY -e LINXIRA_GPG_FINGERPRINT -e LINXIRA_GPG_PASSPHRASE \
  -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" \
  -v "$PWD:/workspace" -v "$work/repo:/target" \
  archlinux:base bash -euxo pipefail -c '
    pacman -Syu --noconfirm gnupg pacman >/dev/null
    install -d -m700 /root/.gnupg
    printf "%s\n" "$LINXIRA_GPG_PRIVATE_KEY" | gpg --batch --import
    FP=${LINXIRA_GPG_FINGERPRINT^^}
    [[ "$FP" =~ ^[0-9A-F]{40}$ ]]
    imported=$(gpg --batch --with-colons --fingerprint "$FP" | awk -F: "\$1==\"fpr\" {print toupper(\$10); exit}")
    [[ "$imported" == "$FP" ]]

    sign() { gpg --batch --pinentry-mode loopback --passphrase "$LINXIRA_GPG_PASSPHRASE" \
                   --yes --local-user "$FP" --detach-sign "$1"; }
    pkg_arch() { pacman -Qip "$1" | awk "\$1 == \"Architecture\" { print \$3; exit }"; }
    pkg_name() { pacman -Qp "$1" | awk "{print \$1; exit}"; }

    install -d /target/x86_64 /target/aarch64

    # 1) 按包架构分发本轮新包（any 同进两棵树）；旧包与其 sig 不先动
    while IFS= read -r -d "" src; do
      case "$(pkg_arch "$src")" in
        any)
          cp -f "$src" /target/x86_64/
          cp -f "$src" /target/aarch64/
          ;;
        x86_64)
          cp -f "$src" /target/x86_64/
          ;;
        aarch64)
          cp -f "$src" /target/aarch64/
          ;;
        *)
          echo "unsupported package architecture: $src" >&2
          exit 1
          ;;
      esac
    done < <(find /workspace/artifacts -type f -name "*.pkg.tar.zst" -print0)

    # 本轮构建产出的包名集合；用于两个架构目录的孤儿清理
    find /workspace/artifacts -type f -name "*.pkg.tar.zst" -print0 \
      | xargs -0 -r -n1 pacman -Qp | awk "{print \$1}" | sort -u > /tmp/built-names
    [[ -s /tmp/built-names ]] || { echo "artifacts 为空, 拒绝清理" >&2; exit 1; }

    for arch in x86_64 aarch64; do
      dir="/target/$arch"

      # 1.5) 同名包去重: 每个包名仅保留 vercmp 最新的一个（连 .sig 一起移除旧版）。
      declare -A best_base=() best_ver=()
      for f in "$dir"/*.pkg.tar.zst; do
        [[ -e "$f" ]] || continue
        base=$(basename "$f" .pkg.tar.zst)
        name=${base%-*-*-*}
        rest=${base#"$name"-}
        fullver=${rest%-*}
        prev=${best_base[$name]:-}
        if [[ -z $prev ]] || (( $(vercmp "$fullver" "${best_ver[$name]}") > 0 )); then
          best_base[$name]=$base
          best_ver[$name]=$fullver
        fi
      done
      for f in "$dir"/*.pkg.tar.zst; do
        [[ -e "$f" ]] || continue
        base=$(basename "$f" .pkg.tar.zst)
        name=${base%-*-*-*}
        if [[ $base != "${best_base[$name]}" ]]; then
          rm -f "$f" "$f.sig"
          echo "dropping superseded ($arch): $base"
        fi
      done

      # 1.6) 清理孤儿包: 本轮构建不再产出的包名必须从该架构目录删除。
      for f in "$dir"/*.pkg.tar.zst; do
        [[ -e "$f" ]] || continue
        name=$(pkg_name "$f")
        if ! grep -qx "$name" /tmp/built-names; then
          rm -f "$f" "$f.sig"
          echo "dropping orphan ($arch): $(basename "$f")"
        fi
      done

      # 2) 签本轮包（any 在两棵树各自签一份），再全量重建该架构的 db/files。
      for f in "$dir"/*.pkg.tar.zst; do
        [[ -e "$f" ]] || continue
        sign "$f"
      done
      (
        cd "$dir"
        rm -f linxira.db linxira.db.tar.* linxira.files linxira.files.tar.* \
          linxira.db.sig linxira.files.sig linxira.gpg SHA256SUMS
        repo-add --sign --key "$FP" linxira.db.tar.zst ./*.pkg.tar.zst
        cp --remove-destination -f linxira.db.tar.zst linxira.db
        cp --remove-destination -f linxira.files.tar.zst linxira.files
        for f in linxira.db linxira.db.tar.zst linxira.files linxira.files.tar.zst; do
          sign "$f"
        done
        sha256sum ./*.pkg.tar.zst linxira.db linxira.db.tar.zst \
          linxira.files linxira.files.tar.zst > SHA256SUMS
      )
      gpg --batch --armor --export "$FP" > "$dir/linxira.gpg"
    done

    # The container runs as root; give the mounted clone back to the runner so
    # host-side git cleanup and the EXIT trap can remove every generated file.
    chown -R "$HOST_UID:$HOST_GID" /target
  '

cd "$work/repo"
git config user.name "linxira-sync-bot"
git config user.email "admin@linxira.org"
git add -A
if git diff --cached --quiet; then
  echo "linxira-packages 无变化，跳过发布"
  exit 0
fi
git commit -m "publish(sync): ${summary}"
git push origin HEAD

tag="sync-$(date -u +%Y%m%d-%H%M%S)"
cd x86_64
GH_TOKEN="$LINXIRA_CI_TOKEN" gh release create "$tag" \
  --repo "$TARGET_REPO" --target "$(git -C .. rev-parse HEAD)" \
  --title "$tag" --notes "自动发布：${summary}
来源：Linxira-OS/packages 的 \`chore(bump)\` 合并流水线。
校验：\`sha256sum -c SHA256SUMS\`，验签指纹 E1A4155F457D1481CA85EE6BF9D157739534BC29。" \
  linxira.db linxira.db.sig linxira.db.tar.zst linxira.db.tar.zst.sig SHA256SUMS

echo "已发布 $TARGET_REPO@$tag"
