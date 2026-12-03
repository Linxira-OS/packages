#!/usr/bin/env python3
"""每日上游同步：比对 PKGBUILD pin 与各上游仓的最新正式 Release。

用法：
    python3 scripts/sync-upstream.py                 # 只读，打印计划
    python3 scripts/sync-upstream.py --write         # 应用 PKGBUILD 修改
    python3 scripts/sync-upstream.py --write \
        --summary "$GITHUB_STEP_SUMMARY"             # CI：写 Markdown 汇总
    python3 scripts/sync-upstream.py --package linxira-catalog

行为约定见 upstream-sync.toml 头部注释。只认正式 Release（GitHub
releases/latest 天然排除 draft/prerelease），无 Release 的上游跳过，
绝不追 main HEAD。仅依赖标准库（Python >= 3.11）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
import ipaddress
import socket
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "upstream-sync.toml"
PKGDIR = REPO_ROOT / "packages"
API_BASE = "https://api.github.com"

# ---------------------------------------------------------------- GitHub API

_ALLOWED_HOSTS = {"api.github.com", "codeload.github.com",
                  "objects.githubusercontent.com", "release-assets.githubusercontent.com"}


def _repo_path(repo: str) -> str:
    """校验 owner/name 形态并转义，防止配置或远端数据改写请求路径。"""
    owner, _, name = repo.partition("/")
    if not owner or not name or "/" in name or any(
        ".." in part or not re.fullmatch(r"[A-Za-z0-9._\-]+", part)
        for part in (owner, name)
    ):
        raise ValueError(f"illegal repository identifier: {repo!r}")
    return f"{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"


def _ref_segment(ref: str) -> str:
    if not ref or ".." in ref:
        raise ValueError(f"illegal ref: {ref!r}")
    return urllib.parse.quote(ref, safe="")


def _validate_url(url: str) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS:
        raise ValueError(f"request target outside GitHub hosts: {url!r}")


def _resolve_ok(hostname: str) -> None:
    # 本机开发旁路: hosts 把 GitHub 域名映射到 127.0.0.1(本地反代)的场景,
    # 设 LINXIRA_SYNC_ALLOW_PRIVATE=1 跳过私网校验。CI 恒为防护开启。
    if os.environ.get("LINXIRA_SYNC_ALLOW_PRIVATE") == "1":
        return
    for info in socket.getaddrinfo(hostname, 443):
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            raise ValueError(f"{hostname} resolved to forbidden address: {ip}")


class _RevalidatingRedirectHandler(urllib.request.HTTPRedirectHandler):
    """重定向逐跳重新校验，禁止跳白名单之外的地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_RevalidatingRedirectHandler())


def open_github(url: str, timeout: int, headers: dict[str, str] | None = None):
    """仅允许 https + GitHub 域名；拒绝解析到私网/环回/链路本地的目标。"""
    _validate_url(url)
    _resolve_ok(urllib.parse.urlsplit(url).hostname)
    return _OPENER.open(urllib.request.Request(url, headers=headers or {}), timeout=timeout)


class GitHub:
    def __init__(self, token: str | None):
        self.token = token
        self.calls = 0

    def _get(self, url: str, headers: dict[str, str] | None = None) -> tuple[int, bytes]:
        merged = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "linxira-upstream-sync",
        }
        if headers:
            merged.update(headers)
        headers = merged
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        self.calls += 1
        try:
            with open_github(url, timeout=30, headers=headers) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def latest_release(self, repo: str, tag_pattern: str | None = None) -> tuple[str, str] | None:
        """返回 (tag, 该 tag 指向的 commit SHA)；无正式 release 时 None。

        独立发布线（zetaide / Terminal）不能用 releases/latest：Zeta 主仓的
        最新 release 可能是另一条线。按 tag_pattern 过滤正式 release，选第一条。
        """
        if tag_pattern:
            status, body = self._get(
                f"{API_BASE}/repos/{_repo_path(repo)}/releases?per_page=100"
            )
            if status != 200:
                raise RuntimeError(f"{repo}: releases HTTP {status}: {body[:200]!r}")
            pattern = re.compile(tag_pattern)
            for release in json.loads(body):
                if release.get("draft") or release.get("prerelease"):
                    continue
                tag = release.get("tag_name", "")
                if pattern.fullmatch(tag):
                    return tag, self.commit_of(repo, tag)
            return None
        status, body = self._get(f"{API_BASE}/repos/{_repo_path(repo)}/releases/latest")
        if status == 404:
            return None
        if status != 200:
            raise RuntimeError(f"{repo}: releases/latest HTTP {status}: {body[:200]!r}")
        tag = json.loads(body)["tag_name"]
        return tag, self.commit_of(repo, tag)

    def commit_of(self, repo: str, ref: str) -> str:
        status, body = self._get(f"{API_BASE}/repos/{_repo_path(repo)}/commits/{_ref_segment(ref)}")
        if status != 200:
            raise RuntimeError(f"{repo}: 解析 ref {ref!r} HTTP {status}")
        return json.loads(body)["sha"]

    def release_asset_sha(self, repo: str, tag: str, asset_name: str) -> str | None:
        """从 Release 的 SHA256SUMS.txt 资产里取 asset_name 的 sha256。

        SHA256SUMS.txt 不存在或没有对应行时返回 None（调用方按 skip 处理）。
        """
        status, body = self._get(
            f"{API_BASE}/repos/{_repo_path(repo)}/releases/tags/{_ref_segment(tag)}")
        if status != 200:
            raise RuntimeError(f"{repo}: releases/tags/{tag} HTTP {status}")
        rel = json.loads(body)
        sums = next((a for a in rel.get("assets", [])
                     if a.get("name") == "SHA256SUMS.txt"), None)
        if sums is None:
            return None
        # 资产内容必须 octet-stream; 默认 JSON Accept 会拿到元数据而非文件
        status, data = self._get(sums["url"], headers={"Accept": "application/octet-stream"})
        if status != 200:
            raise RuntimeError(f"{repo}: SHA256SUMS.txt 下载 HTTP {status}")
        for line in data.decode("utf-8", "replace").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].lstrip("*") == asset_name:
                return parts[0]
        return None

    def tarball_sha256(self, repo: str, commit: str) -> str:
        url = f"https://codeload.github.com/{_repo_path(repo)}/tar.gz/{_ref_segment(commit)}"
        h = hashlib.sha256()
        with open_github(url, timeout=120, headers={"User-Agent": "linxira-upstream-sync"}) as resp:
            while chunk := resp.read(1 << 20):
                h.update(chunk)
        return h.hexdigest()


# ------------------------------------------------------------- PKGBUILD 解析

def kv_value(text: str, key: str) -> str | None:
    m = re.search(rf"(?m)^{re.escape(key)}=(.*?)\s*$", text)
    return m.group(1).strip("'\"") if m else None


def block_span(text: str, name: str) -> tuple[int, int] | None:
    """返回 name=(...) 中括号内容的 (start, end) 绝对偏移；支持嵌套/引号。"""
    m = re.search(rf"(?m)^{re.escape(name)}\s*=\s*\(", text)
    if not m:
        return None
    i = m.end() - 1  # 指向 '('
    depth, in_s, in_d = 0, False, False
    while i < len(text):
        c = text[i]
        if c == "'" and not in_d:
            in_s = not in_s
        elif c == '"' and not in_s:
            in_d = not in_d
        elif not in_s and not in_d:
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    return m.end(), i
        i += 1
    raise ValueError(f"{name}=( 括号不闭合")


TOKEN_RE = re.compile(r"'[^']*'|\"[^\"]*\"|[^\s]+")


def tokens_with_spans(text: str, lo: int, hi: int):
    out = []
    for m in TOKEN_RE.finditer(text, lo, hi):
        raw = m.group()
        out.append((raw.strip("'\""), m.start(), m.end()))
    return out


def detect_source(text: str) -> tuple[int, str]:
    """返回 (source 数组下标, 'codeload'|'git')；找不到可跟踪 source 则抛错。"""
    span = block_span(text, "source")
    if span is None:
        raise ValueError("没有 source=( 数组")
    for idx, (tok, _s, _e) in enumerate(tokens_with_spans(text, *span)):
        if "codeload.github.com" in tok:
            return idx, "codeload"
        if "#commit=$_commit" in tok:
            return idx, "git"
    raise ValueError("source 里没有 codeload URL 或 #commit=$_commit 的可跟踪条目")


def source_asset_names(text: str, ver: str) -> list[str]:
    """source 每个条目的上游资产名(``name::url`` 取 name, 否则取 URL 文件名)。

    assets 模式的 source 全部来自同一个 release，每个条目在 SHA256SUMS.txt 里
    都有一行；校验和必须逐条回填，不能只处理 [0]。
    """
    span = block_span(text, "source")
    if span is None:
        raise ValueError("没有 source=( 数组")
    names = []
    for tok, _start, _end in tokens_with_spans(text, *span):
        name = tok.split("::", 1)[0] if "::" in tok else tok.rsplit("/", 1)[-1]
        name = name.replace("${pkgver}", ver).replace("$pkgver", ver)
        if "${" in name or "$(" in name:
            raise ValueError(f"source 资产名未展开(pkgver={ver}): {name}")
        names.append(name)
    return names


def replace_token(text: str, lo: int, hi: int, index: int, new_raw: str) -> str:
    toks = tokens_with_spans(text, lo, hi)
    _, s, e = toks[index]
    return text[:s] + new_raw + text[e:]


def bump_pkgbuild(path: Path, *, pkgver: str, commit: str, sha256: str | None,
                  mode: str) -> dict:
    """就地改写 PKGBUILD，返回改动说明。纯文本操作，可对 fixture 测试。"""
    text = path.read_text(encoding="utf-8")

    src_idx, detected = detect_source(text)
    if detected != mode:
        raise ValueError(f"source 类型不符：期望 {mode}，实际 {detected}")

    old_ver = kv_value(text, "pkgver")
    old_commit = kv_value(text, "_commit")
    if old_ver is None or old_commit is None:
        raise ValueError("缺少 pkgver 或 _commit")

    new_rel = "1" if pkgver != old_ver else str(int(kv_value(text, "pkgrel") or "0") + 1)

    # 行级替换：pkgver / pkgrel / _commit（锚定行首赋值，不会误伤函数体）
    for key, val in (("pkgver", pkgver), ("pkgrel", new_rel), ("_commit", commit)):
        text, n = re.subn(rf"(?m)^({key}=).*?$", rf"\g<1>{val}", text, count=1)
        if n != 1:
            raise ValueError(f"替换 {key}= 失败")

    # 校验和只动 source 对应下标的那一项
    if mode == "codeload":
        if sha256 is None:
            raise ValueError("codeload source 需要新的 sha256")
        span = block_span(text, "sha256sums")
        toks = tokens_with_spans(text, *span)
        if len(toks) <= src_idx:
            raise ValueError("sha256sums 条目比 source 少，数组错位")
        text = replace_token(text, *span, src_idx, f"'{sha256}'")
        sum_note = f"sha256[{src_idx}] 重算"
    else:
        span = block_span(text, "sha256sums")
        cur = tokens_with_spans(text, *span)[src_idx][0]
        if cur.upper() != "SKIP":
            raise ValueError(f"git source 的校验和是 {cur!r} 而非 SKIP，拒绝自动改")
        sum_note = "git source（SKIP，无需重算）"

    path.write_text(text, encoding="utf-8")
    return {"old_pkgver": old_ver, "new_pkgver": pkgver,
            "old_commit": old_commit[:12], "new_commit": commit[:12],
            "pkgrel": new_rel, "checksum": sum_note}


def bump_assets(path: Path, *, pkgver: str, shas: list[str]) -> dict:
    """assets 模式：source 全部来自同一 release，重写 pkgver/pkgrel 与每条校验和。

    以前只回填 sha256sums[0]，LICENSE 之类的附加资产永远停在旧版本 —— 实际事故：
    zeta 的 LICENSE 在 1.4.11 变更后，zeta-c-bin / zeta-ide 一直校验失败被静默跳过。
    """
    text = path.read_text(encoding="utf-8")
    old_ver = kv_value(text, "pkgver")
    if old_ver is None:
        raise ValueError("缺少 pkgver")
    new_rel = "1" if pkgver != old_ver else str(int(kv_value(text, "pkgrel") or "0") + 1)
    for key, val in (("pkgver", pkgver), ("pkgrel", new_rel)):
        text, n = re.subn(rf"(?m)^({key}=).*?$", rf"\g<1>{val}", text, count=1)
        if n != 1:
            raise ValueError(f"替换 {key}= 失败")
    span = block_span(text, "sha256sums")
    if span is None:
        raise ValueError("没有 sha256sums=( 数组")
    toks = tokens_with_spans(text, *span)
    if len(toks) != len(shas):
        raise ValueError(f"sha256sums {len(toks)} 条与 source {len(shas)} 条不一致")
    for idx, sha in enumerate(shas):
        span = block_span(text, "sha256sums")  # 每次替换后偏移会移动，逐条重算
        text = replace_token(text, *span, idx, f"'{sha}'")
    path.write_text(text, encoding="utf-8")
    return {"old_pkgver": old_ver, "new_pkgver": pkgver, "pkgrel": new_rel,
            "checksum": "sha256[*] 取自上游 SHA256SUMS.txt"}


# ---------------------------------------------------------------------- 主流程

VALID_PKGVER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+:~-]*$")


def load_track(config: Path, only: str | None) -> list[dict]:
    data = tomllib.loads(config.read_text(encoding="utf-8"))
    track = []
    for t in data.get("track", []):
        track.append({
            "package": t["package"],
            "repo": t["repo"],
            "mode": t.get("mode", "codeload"),
            "asset": t.get("asset", ""),
            "tag_pattern": t.get("tag_pattern"),
        })
    if only:
        track = [t for t in track if t["package"] == only]
        if not track:
            sys.exit(f"upstream-sync.toml 里没有包 {only!r}")
    return track


def release_version(tag: str) -> str:
    """`v1.5.21` / `zetaide-v1.5.21` / `zeta-terminal-v1.5.21` -> `1.5.21`."""
    return tag.rsplit("v", 1)[-1]


def scan_one(gh: GitHub, package: str, repo: str, pkgbuild: Path,
             write: bool, mode: str = "codeload",
             tag_pattern: str | None = None) -> dict:
    """扫描一个包并（可选）写入 bump。返回结果行；异常转成 error 行。"""
    row: dict = {"package": package, "repo": repo}
    try:
        if not pkgbuild.exists():
            raise FileNotFoundError(f"{pkgbuild} 不存在")
        text = pkgbuild.read_text(encoding="utf-8")
        rel = gh.latest_release(repo, tag_pattern)
        if rel is None:
            reason = "上游无正式 release"
            if tag_pattern:
                reason = f"上游无匹配 {tag_pattern} 的正式 release"
            row.update(status="skip", reason=reason)
            return row

        tag, commit = rel
        if mode == "assets":
            ver = release_version(tag)
            if not ver[:1].isdigit():
                row.update(status="skip",
                           reason=f"release tag `{tag}` 不是版本号")
                return row
            cur = kv_value(text, "pkgver")
            # 版本没变也要核对校验和: 上游可能在同一 tag 下重建/替换资产。
            # 实际事故: v1.4.10 的 pkg.tar.zst 上传后又被替换, PKGBUILD 里的旧
            # sha 让 zeta-stack 每次构建都失败; 旧逻辑见 cur == ver 就报 ok。
            shas = []
            for asset_name in source_asset_names(text, ver):
                sha = gh.release_asset_sha(repo, tag, asset_name)
                if sha is None:
                    row.update(status="skip",
                               reason=f"SHA256SUMS.txt 里还没有 {asset_name}（上游尚未上传）")
                    return row
                shas.append(sha)
            sums_span = block_span(text, "sha256sums")
            cur_sums = ([tok[0] for tok in tokens_with_spans(text, *sums_span)]
                        if sums_span else [])
            if cur == ver and cur_sums == shas:
                row.update(status="ok", tag=tag, current=cur)
                return row
            info: dict | None = None
            if write:
                info = bump_assets(pkgbuild, pkgver=ver, shas=shas)
            row.update(status="bump", tag=tag, mode="assets",
                       old=(cur or "?")[:12], new=ver,
                       applied=bool(info), **(info or {}))
            return row
        # 版本防线：只认 vX.Y.Z / 数字开头的 tag，test-20260804 之类直接跳过
        ver = release_version(tag)
        if not ver[:1].isdigit():
            row.update(status="skip",
                       reason=f"release tag `{tag}` 不是版本号，请在上游打规范 tag")
            return row
        if not VALID_PKGVER.match(ver):
            raise ValueError(f"tag {tag!r} 无法转成合法 pkgver")

        current_commit = kv_value(text, "_commit")
        if current_commit is None:
            raise ValueError("PKGBUILD 缺少 _commit")
        if commit == current_commit:
            row.update(status="ok", tag=tag, current=kv_value(text, "pkgver"))
            return row

        _idx, mode = detect_source(text)
        sha = gh.tarball_sha256(repo, commit) if mode == "codeload" else None
        info: dict | None = None
        if write:
            info = bump_pkgbuild(pkgbuild, pkgver=ver, commit=commit,
                                 sha256=sha, mode=mode)
        row.update(status="bump", tag=tag, mode=mode,
                   old=current_commit[:12], new=commit[:12],
                   applied=bool(info), **(info or {}))
    except Exception as e:  # 单个包失败不影响其余包
        row.update(status="error", reason=str(e))
    return row


def render_report(rows: list[dict]) -> str:
    lines = ["## 上游同步报告", "",
             "| 包 | 上游 release | 状态 |",
             "|---|---|---|"]
    for r in rows:
        if r["status"] == "bump":
            if not r.get("applied"):
                note = (f"`{r.get('old', '?')}…` → `{r.get('new', '?')}`"
                        f"（未写入，dry-run）")
            elif "new_commit" in r:
                # codeload 模式：pkgver + _commit + sha256 三改
                note = (f"→ `{r['new_pkgver']}` (rel={r['pkgrel']}, "
                        f"{r['old_commit']}…{r['new_commit']})")
            else:
                # assets 模式：只有 pkgver/sha256 变化，没有 _commit 概念
                note = f"→ `{r['new_pkgver']}` (rel={r['pkgrel']}, 资产模式)"
            url = f"https://github.com/{r['repo']}/releases/tag/{r['tag']}"
            lines.append(f"| {r['package']} | [`{r['tag']}`]({url}) | {note} |")
        elif r["status"] == "ok":
            lines.append(f"| {r['package']} | `{r['tag']}` | 已是最新 |")
        elif r["status"] == "skip":
            lines.append(f"| {r['package']} | — | {r['reason']} |")
        else:
            lines.append(f"| {r['package']} | — | ⚠️ 错误：{r['reason']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="应用修改（默认只读检查）")
    ap.add_argument("--package", help="只处理指定包")
    ap.add_argument("--summary", help="把 Markdown 汇总写入该文件")
    ap.add_argument("--json", action="store_true", help="逐行输出 JSON 结果")
    args = ap.parse_args()

    gh = GitHub(os.environ.get("GITHUB_TOKEN") or None)
    rows = [scan_one(gh, t["package"], t["repo"],
                     PKGDIR / t["package"] / "PKGBUILD", args.write,
                     mode=t["mode"], tag_pattern=t["tag_pattern"])
            for t in load_track(CONFIG_PATH, args.package)]

    for r in rows:
        if args.json:
            print(json.dumps(r, ensure_ascii=False))

    report = render_report(rows)
    if args.summary:
        Path(args.summary).parent.mkdir(parents=True, exist_ok=True)
        Path(args.summary).write_text(report, encoding="utf-8")
    if not args.json:
        bumps = sum(1 for r in rows if r["status"] == "bump")
        print(report, end="")
        print(f"# 扫描 {len(rows)} 个包：落后 {bumps} 个，API 调用 {gh.calls} 次\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
