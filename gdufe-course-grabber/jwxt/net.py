"""HTTP 会话层。

只做四件事：统一请求头、GBK 解码、请求限速、Cookie 存取。
对教务系统的每一次访问都必须经过这里，方便集中控制请求频率，
避免把学校的选课服务器打挂（既害人也害己）。
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

import requests

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
DEFAULT_BASE = "http://jwxt.gdufe.edu.cn"


class JwError(RuntimeError):
    """教务系统相关的可预期错误（用来给用户看人话）。"""


class AuthExpired(JwError):
    """会话已失效，需要重新登录。"""


def decode(body: bytes | str) -> str:
    """强智后端是 GBK，但个别 JSP 出错页是 UTF-8，两种都要能解。

    这里用"UTF-8 优先"：能严格按 UTF-8 解出来的字节流，基本可以断定就是
    UTF-8——GBK 中文碰巧构成合法 UTF-8 序列的概率极低。解不出来再退回
    GBK（gb18030 是 GBK 的超集，能兜住所有字节）。
    """
    if isinstance(body, str):
        return body
    if not body:
        return ""
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        pass
    return body.decode("gb18030", "replace")


def looks_like_login_page(text: str) -> bool:
    """未登录时被重定向回登录页的特征。"""
    return "verifycode.servlet" in text and "RANDOMCODE" in text


class JwSession:
    """带限速的 requests 会话。

    interval/jitter 是"两次请求之间至少隔多久"，默认 1.0s ± 0.4s。
    抢课确实要快，但把 200ms 一次的循环挂上去，轻则被教务系统封 IP，
    重则全校同学一起转圈——所以这里默认给了个比较体面的下限。
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE,
        *,
        interval: float = 1.0,
        jitter: float = 0.4,
        timeout: float = 8.0,
        cookie: str | None = None,
        verbose: bool = False,
    ) -> None:
        self.base = base_url.rstrip("/")
        self.interval = max(0.0, interval)
        self.jitter = max(0.0, jitter)
        self.timeout = timeout
        self.verbose = verbose
        self.sent = 0
        self._last = 0.0

        self.s = requests.Session()
        self.s.headers.update(
            {
                "User-Agent": DEFAULT_UA,
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            }
        )
        if cookie:
            self.set_cookie_header(cookie)

    # ---------- 基本工具 ----------

    def url(self, path: str) -> str:
        """把 /jsxsd/xxx 补成完整地址；已经是完整地址就原样返回。"""
        if path.startswith(("http://", "https://")):
            return path
        if not path.startswith("/"):
            path = "/" + path
        return self.base + path

    def set_cookie_header(self, raw: str) -> None:
        """接受浏览器里复制出来的整条 Cookie 字符串。"""
        for part in raw.split(";"):
            part = part.strip()
            if not part or "=" not in part:
                continue
            name, value = part.split("=", 1)
            self.s.cookies.set(name.strip(), value.strip())

    def cookie_header(self) -> str:
        return "; ".join(f"{c.name}={c.value}" for c in self.s.cookies)

    def save(self, path: str | Path) -> None:
        data = {
            "base_url": self.base,
            "cookies": requests.utils.dict_from_cookiejar(self.s.cookies),
        }
        Path(path).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def load(self, path: str | Path) -> bool:
        p = Path(path)
        if not p.exists():
            return False
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        jar = requests.utils.cookiejar_from_dict(data.get("cookies") or {})
        self.s.cookies.update(jar)
        return bool(data.get("cookies"))

    # ---------- 请求 ----------

    def _pace(self) -> None:
        if self.interval <= 0:
            return
        gap = self.interval
        if self.jitter:
            gap += random.uniform(-self.jitter, self.jitter)
        gap = max(0.0, gap)
        wait = self._last + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def request(
        self,
        method: str,
        path: str,
        *,
        params=None,
        data=None,
        headers=None,
        allow_redirects: bool = False,
        **kwargs,
    ) -> requests.Response:
        target = self.url(path)
        self._pace()
        self.sent += 1
        kwargs.setdefault("timeout", self.timeout)
        hdrs = dict(headers or {})
        hdrs.setdefault("Referer", self.base + "/jsxsd/")
        return self.s.request(
            method.upper(),
            target,
            params=params,
            data=data,
            headers=hdrs,
            allow_redirects=allow_redirects,
            **kwargs,
        )

    def get(self, path: str, **kwargs) -> requests.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> requests.Response:
        return self.request("POST", path, **kwargs)

    def text(self, path: str, **kwargs) -> str:
        resp = self.get(path, **kwargs)
        body = decode(resp.content)
        if looks_like_login_page(body):
            raise AuthExpired("会话已失效，请重新执行 login")
        return body
