"""解析浏览器 DevTools 里复制出来的请求，用于"录制→重放"。

支持三种粘贴格式：
  1. Copy as cURL (bash)   —— 最推荐，兼容性最好
  2. Copy as cURL (cmd)
  3. Copy as fetch         —— Chrome 控制台里的 fetch(...)

为什么不硬编码选课接口？因为强智的选课入口按选课类型分了好几套
（公选课 ggxxkxkOper / 必修 bxxkOper / 选修 xxxkOper ...），
学院和年份之间还会变。与其猜，不如让你录一次，之后脚本照着打。
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field


@dataclass
class RequestSpec:
    """一个可重放的 HTTP 请求。"""

    method: str = "GET"
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    body: str | None = None

    def describe(self) -> str:
        head = f"{self.method} {self.url}"
        if self.body:
            head += f"\n  body: {self.body[:300]}"
        return head


class ParseError(ValueError):
    pass


# ---------------------------------------------------------------- cURL


_CURL_DROP_OPTS = {
    "--compressed",
    "-k",
    "--insecure",
    "-s",
    "--silent",
    "-L",
    "--location",
    "-i",
    "--include",
    "-v",
    "--verbose",
    "--http1.1",
    "--http2",
}

_CURL_VALUE_OPTS = {
    "-H",
    "--header",
    "-d",
    "--data",
    "--data-raw",
    "--data-binary",
    "--data-urlencode",
    "-b",
    "--cookie",
    "-A",
    "--user-agent",
    "-e",
    "--referer",
    "-X",
    "--request",
    "--url",
    "-F",
    "--form",
    "--connect-timeout",
    "-m",
    "--max-time",
    "--retry",
}


def _normalize_curl(text: str) -> str:
    # 去掉行尾续行符：bash 的 "\"、cmd 的 "^"、powershell 的 "`"
    text = re.sub(r"[\\^`]\s*\r?\n", " ", text)
    text = re.sub(r"\r?\n", " ", text)
    return text.strip()


def _strip_prompt(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^\$\s*", "", text)
    # Windows 下有时会带 "curl.exe"
    if text.lower().startswith("curl.exe"):
        text = "curl" + text[8:]
    return text


def parse_curl(text: str) -> RequestSpec:
    raw = _normalize_curl(_strip_prompt(text))
    if not raw.lower().startswith("curl"):
        raise ParseError("不是以 curl 开头的内容")

    try:
        tokens = shlex.split(raw, posix=True)
    except ValueError as exc:  # 单双引号不配对
        raise ParseError(f"命令行引号不匹配：{exc}") from exc

    method = ""
    url = ""
    headers: dict[str, str] = {}
    datas: list[str] = []
    cookie_parts: list[str] = []

    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in _CURL_DROP_OPTS:
            i += 1
            continue
        if tok in _CURL_VALUE_OPTS:
            if i + 1 >= len(tokens):
                break
            val = tokens[i + 1]
            if tok in ("-X", "--request"):
                method = val.upper()
            elif tok in ("--url",):
                url = val
            elif tok in ("-H", "--header"):
                if ":" in val:
                    k, v = val.split(":", 1)
                    headers[k.strip()] = v.strip()
            elif tok in ("-d", "--data", "--data-raw", "--data-binary", "--data-urlencode"):
                datas.append(val)
            elif tok in ("-b", "--cookie"):
                cookie_parts.append(val)
            elif tok in ("-A", "--user-agent"):
                headers["User-Agent"] = val
            elif tok in ("-e", "--referer"):
                headers["Referer"] = val
            i += 2
            continue
        if tok.startswith("-"):
            # 未知开关：如果是 --foo=bar 形式就忽略
            i += 1
            continue
        if not url:
            url = tok
        i += 1

    if not url:
        raise ParseError("没有找到 URL")

    if cookie_parts:
        existing = headers.get("Cookie", "")
        merged = "; ".join([p for p in [existing, *cookie_parts] if p])
        headers["Cookie"] = merged

    body = "&".join(datas) if datas else None
    if body and not method:
        method = "POST"
    if not method:
        method = "GET"
    return RequestSpec(method=method, url=url, headers=headers, body=body)


# ---------------------------------------------------------------- fetch


_FETCH_RE = re.compile(r"fetch\s*\(\s*(['\"])(?P<url>.*?)\1", re.S)
_JS_STR = r'"((?:[^"\\]|\\.)*)"'


def _js_unescape(s: str) -> str:
    try:
        return json.loads('"' + s + '"')
    except ValueError:
        return s


def parse_fetch(text: str) -> RequestSpec:
    m = _FETCH_RE.search(text)
    if not m:
        raise ParseError("没找到 fetch(...) 调用")
    url = m.group("url")

    method = "GET"
    mm = re.search(r'"method"\s*:\s*' + _JS_STR, text)
    if mm:
        method = _js_unescape(mm.group(1)).upper()

    headers: dict[str, str] = {}
    mh = re.search(r'"headers"\s*:\s*\{(.*?)\}', text, re.S)
    if mh:
        for k, v in re.findall(_JS_STR + r"\s*:\s*" + _JS_STR, mh.group(1)):
            headers[_js_unescape(k)] = _js_unescape(v)

    body = None
    mb = re.search(r'"body"\s*:\s*' + _JS_STR, text, re.S)
    if mb:
        body = _js_unescape(mb.group(1))

    return RequestSpec(method=method, url=url, headers=headers, body=body)


def parse_any(text: str) -> RequestSpec:
    """自动判断是 cURL 还是 fetch。"""
    # 记事本 / PowerShell 存出来的文件常带 BOM，先剥掉
    stripped = text.lstrip("\ufeff").strip()
    if not stripped:
        raise ParseError("内容是空的")
    if stripped.lower().startswith(("curl", "$ curl", "curl.exe")):
        return parse_curl(stripped)
    if "fetch(" in stripped:
        return parse_fetch(stripped)
    raise ParseError(
        "无法识别格式。请在 DevTools → Network 里右键请求 → Copy → Copy as cURL (bash)，整段粘进来。"
    )
