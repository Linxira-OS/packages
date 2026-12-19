# Linxira 发布与可复现构建流程

本文件定义如何从"本地编译+手动传递离线包"迁移到**源码在 GitHub、构建脚本自动拉取、任何人可复现**的规范化流程。

## 现状与目标

| 环节 | 现状(临时) | 目标(规范化) |
|---|---|---|
| 源码来源 | 本地 git-archive 打包上传构建机 | 源码 push GitHub,PKGBUILD `source=` 用 codeload URL,makepkg 自动拉取 |
| 自研包获取 | `build-direct-iso.sh --*-package PATH` 传本地编译好的包 | 从 `[linxira]` 仓库/GitHub Releases 拉取签名包 |
| 包签名 | gpg 分离签名(构建机) | 签名子密钥 + `repo-add --sign`,包与 db 全签名 |
| 更新追踪 | linxira-update 报"无仓库"警告 | 装 linxira-keyring 后启用 `[linxira]`,可追踪更新 |
| 构建机 | 原版 Arch 手工维护 | 自研系统内建构建环境,依赖清单化 |

## 可复现构建步骤(第三方或未来开发卡)

1. **拉取源码**:`git clone` 目标仓库(linxira-components 等),commit 由 PKGBUILD `_commit` 固定。
2. **构建包**:在 Arch 环境对 `packages/packages/<pkg>` 目录执行 `makepkg`(PKGBUILD source 指向 codeload,自动下载固定 commit 的源码归档,sha256 校验)。
3. **签名**:发布者用签名子密钥 `D477286C296F1E1C35735E52B22DF3E636274191` 对包生成分离签名(`.sig`)。
4. **入仓库**:`repo-add --sign -R linxira.db.tar.zst <pkg>.pkg.tar.zst` 更新 `[linxira]` 数据库。
5. **发布**:更新后的包 + db + sig 提交到 `Linxira-OS.github.io/public/packages/x86_64/`,push 后 GitHub Pages Actions 自动部署。

## [linxira] 仓库

- URL:按架构发布两份目录树:`https://linxira-os.github.io/linxira-packages/x86_64`
  与 `https://linxira-os.github.io/linxira-packages/aarch64`
- 架构矩阵:除 Zeta 套件(`linxira-zeta*`,仅 x86_64,走独立 `zeta-repo` Release)外,
  21 个包都进入两个架构树;其中 17 个 `arch=('any')` 共享产物,4 个架构相关包
  (`calamares`、`linxira-bio-sdk`、`linxira-hwd-detector`、`shelly`)分别在 x86_64 与
  Arch Linux ARM aarch64 环境中原生构建。`packages.yml` 的 `arm-build` 用 GitHub
  `ubuntu-24.04-arm` runner 与官方 ALARM rootfs 构建，`verify-arm-repo` 用 `repo-add`
  和 `pacman -Sp` 验证 21 包 aarch64 仓库数据库与依赖解析后才允许发布。
- 启用方式:先装 `linxira-keyring`(信任发布密钥),再在 `/etc/pacman.conf` 添加:

```
[linxira]
Server = https://linxira-os.github.io/linxira-packages/$arch
SigLevel = Required DatabaseOptional
```

- 密钥指纹(发布文档固定):`E1A4155F457D1481CA85EE6BF9D157739534BC29`(主密钥)/ 签名子密钥 `D477286C296F1E1C35735E52B22DF3E636274191`;两者均创建于 2026-08-04,到期 2027-08-04

## ISO 构建集成(规范化方向)

- `build-direct-iso.sh` 目前接收本地包路径参数(`--*-package PATH`)。
- 规范化方向:增加"自 `[linxira]` 仓库拉取指定版本自研包"模式(按 `_commit`/版本号解析),本地编译包仅作为开发期回退。
- ISO 内离线仓库仍用固定包集(保证安装离线可用),与 `[linxira]` 仓库保持一致来源(同一构建产物)。

## 发布检查清单(每次发布自研包)

1. 源码 commit 已 push 到 GitHub(`git push origin HEAD`)。
2. PKGBUILD `_commit` 指向该 commit,codeload URL 可访问,sha256 与 codeload 归档一致。
3. `makepkg` 在干净环境构建通过(含 `check()`)。
4. 包已用签名子密钥生成 `.sig`;`repo-add --sign` 更新 db。
5. `[linxira]` 线上可下载 db + 包 + sig;在干净系统验证:`pacman -Sy linxira-artwork` 安装成功。
6. 正式发布前:发布密钥(主密钥)应加口令并离线加密备份;签名子密钥仅存于签名机/CI。

## 安全约定(REPOSITORY_STRATEGY 节选)

- 离线主密钥 cert 专用签名子密钥;CI/构建机仅持有签名子密钥。
- 包与仓库数据库全部签名;公钥指纹 pin 在源码与发布文档。
- 签名密钥永不进入 ISO 源码树或公开构建镜像。
- 签名材料不可用时构建必须失败关闭(fail closed)。

## 任何人可编译(快速开始)

前提:Arch Linux(或 Linxira OS)+ `base-devel`(makepkg)。

```bash
# 1. 拉取构建配方(所有自研包 PKGBUILD + 边界校验 + 发布脚本)
git clone https://github.com/Linxira-OS/packages.git
cd packages

# 2. 构建单个包(自动从 codeload 拉取固定 commit 源码 + sha256 校验)
cd packages/linxira-components
makepkg -f            # 产出 linxira-components-0.7.0-4-any.pkg.tar.zst

# 3. 或构建全部包 + 生成签名仓库(发布者专用,需要签名子密钥)
cd ../../
./scripts/check-boundaries.sh   # 边界校验(CI 同款)
LINXIRA_GPG_PRIVATE_KEY="$(cat signing-subkey.asc)" \
LINXIRA_GPG_FINGERPRINT=D477286C296F1E1C35735E52B22DF3E636274191 \
./scripts/publish-repo.sh ~/linxira-repo
```

## 镜像(ISO)托管方案

早期测试版 ISO 的托管选择(按 REPOSITORY_STRATEGY:GitHub Releases 承载早期 ISO + 分离签名):

1. **GitHub Releases(首选)**:给 `linxira-os`(或独立 `linxira-iso` 仓库)打 tag 发 Release,上传 ISO + SHA256SUMS + 分离签名(.sig)。URL 稳定、自带下载统计、支持断点。
   - ISO 签名用发布签名子密钥 `gpg --detach-sign --armor linxira-*.iso`,下载者用公钥指纹验证。
2. GitHub Pages `packages/` 目录(仅托管 pacman 包仓库,不托管大体积 ISO)。
3. 正式发布后:迁移到自有 CDN/对象存储(规划项)。

下载校验示例:

```bash
curl -L -O https://github.com/Linxira-OS/<repo>/releases/download/<tag>/linxira-*.iso
curl -L -O https://github.com/Linxira-OS/<repo>/releases/download/<tag>/linxira-*.iso.sig
gpg --keyserver keyserver.ubuntu.com --recv-keys E1A4155F457D1481CA85EE6BF9D157739534BC29
gpg --verify linxira-*.iso.sig linxira-*.iso
```

## 密钥管理(口令与备份)

发布密钥分层:

| 密钥 | 用途 | 口令 | 存放 |
|---|---|---|---|
| 主密钥 `E1A4155F457D1481CA85EE6BF9D157739534BC29`(创建 2026-08-04,到期 2027-08-04) | 证书/撤销/签发子密钥 | **有口令** | 构建机 `~/.gnupg-linxira` + 本地加密备份 `.keys/linxira-master-secret.asc` |
| 签名子密钥 `D477286C296F1E1C35735E52B22DF3E636274191`(创建 2026-08-04,到期 2027-08-04) | 包/db 签名 | 与主密钥同链(签名需传口令) | 构建机 keyring + 本地 `.keys/linxira-signing-subkey.asc` |
| 公钥 `linxira.gpg` | 分发信任 | — | `linxira-keyring` 包 + 本仓库 |

> **历史记录(旧代,已停用)**:`7CE0D31F...`(主密钥)/ `31156EC1...`(签名子密钥)是上一代密钥的指纹,已被上表当前密钥取代。仅保留作历史审计,不得用于签名、验签或写入 keyring。当前事实以 `linxira-keys/README.md` 和公钥文件 `linxira-keys/linxira.asc` 为准。

- **自动化签名**(CI `publish-repo.sh`):需提供 `LINXIRA_GPG_PRIVATE_KEY` + `LINXIRA_GPG_FINGERPRINT` + `LINXIRA_GPG_PASSPHRASE` 三个 secret。
- **主密钥口令**存放于本地 `.keys/master-passphrase.txt`(24 位随机)。**必须立即转移到密码管理器/离线介质**,本地副本仅作过渡。
- 主密钥离线加密备份在 `.keys/linxira-master-secret.asc`(导入需口令)。
- 轮换/撤销:使用主密钥 + 撤销证书(`openpgp-revocs.d/`)。签名子密钥泄露时,用主密钥签发新子密钥并吊销旧的。
- 安全约定:签名密钥永不进入 ISO 源码树/公开镜像;CI secret 仅给签名子密钥 + 口令。

### 轮换日历

- **2027-08-04**:当前主密钥与签名子密钥同日到期。到期前必须完成签名子密钥轮换,并发布携带新公钥的 `linxira-keyring`。
- 轮换前提:同时持有**主密钥**与**撤销证书**;缺一不可。
- 撤销证书位置以 `.recovery/` 下的恢复说明为准。当前工作区实际文件是 `.recovery/20261110/README.md`,其 §1 记载 `keys/plaintext-old-key-backup/linxira-revocation-certificate.rev`;该文件属于**旧代**密钥,使用前必须先核对指纹,不得直接套用到当前密钥。
- 主流程:主密钥签发新签名子钥 → 更新本文件与 `linxira-keys/README.md` → 重建并发布 `linxira-keyring` → 用旧子钥签名最后一次 db → 吊销旧子钥。
- **状态:轮换尚未完成。** 本文件只记录计划,不得据此声称轮换或吊销已执行。
