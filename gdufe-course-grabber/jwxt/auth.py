"""登录：验证码 + /jsxsd/xk/LoginToXkLdap。

广财这套是 LDAP 统一认证的登录入口（表单 action 就是 LoginToXkLdap），
没有前端加密，字段只有 USERNAME / PASSWORD / RANDOMCODE 三个。
验证码是 4 位数字+小写字母，噪点很少：
    - 装了 ddddocr 就自动识别
    - 没装就弹图片让你手输（抢课前登录一次，完全够用）
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from .net import JwError, JwSession, decode, looks_like_login_page

LOGIN_URL = "/jsxsd/xk/LoginToXkLdap"
CAPTCHA_URL = "/jsxsd/verifycode.servlet"
HOME_URL = "/jsxsd/"

_RED_RE = re.compile(r'<font[^>]*color\s*=\s*"?red"?[^>]*>(.*?)</font>', re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")

_ocr = None
_ocr_unavailable = False


class LoginError(JwError):
    """登录过程中的可预期失败。"""


# ---------------------------------------------------------------- 验证码


def _ocr_classify(img: bytes) -> str | None:
    global _ocr, _ocr_unavailable
    if _ocr_unavailable:
        return None
    if _ocr is None:
        try:
            import ddddocr  # type: ignore
        except Exception:
            _ocr_unavailable = True
            return None
        try:
            _ocr = ddddocr.DdddOcr(show_ad=False)
        except Exception:
            _ocr_unavailable = True
            return None
    try:
        return str(_ocr.classification(img)).strip()
    except Exception:
        return None


def _manual_classify(img: bytes) -> str:
    path = Path(".captcha.jpg").resolve()
    path.write_bytes(img)
    opened = False
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
            opened = True
        else:
            subprocess.Popen(
                ["xdg-open", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            opened = True
    except Exception:
        opened = False
    if not opened:
        print(f"    验证码图片已保存：{path}")
    return input("    请输入验证码: ").strip()


def solve_captcha(img: bytes, mode: str = "auto") -> str:
    """mode: auto | ddddocr | manual"""
    if mode == "manual":
        return _manual_classify(img)
    if mode == "ddddocr":
        code = _ocr_classify(img)
        if code is None:
            raise LoginError("ddddocr 不可用，请改成 --captcha manual")
        return code
    code = _ocr_classify(img)
    if code:
        return code
    return _manual_classify(img)


# ---------------------------------------------------------------- 登录


def _error_message(html: str) -> str:
    m = _RED_RE.search(html)
    if m:
        msg = _TAG_RE.sub("", m.group(1)).strip()
        if msg:
            return msg
    m = re.search(r"alert\(\s*['\"]([^'\"]+)['\"]\s*\)", html)
    if m:
        return m.group(1).strip()
    return ""


def login(
    sess: JwSession,
    username: str,
    password: str,
    *,
    captcha_mode: str = "auto",
    retries: int = 6,
) -> None:
    if not username or not password:
        raise LoginError("用户名或密码为空")

    print("[*] 打开登录页，先拿 JSESSIONID")
    sess.get(HOME_URL)

    last_msg = ""
    for attempt in range(1, retries + 1):
        resp = sess.get(CAPTCHA_URL)
        img = resp.content
        if len(img) < 100:
            raise LoginError("验证码图片获取失败（内容太短）")

        code = solve_captcha(img, captcha_mode)
        if not code:
            print("    [!] 验证码为空，重试")
            continue

        resp = sess.post(
            LOGIN_URL,
            data={"USERNAME": username, "PASSWORD": password, "RANDOMCODE": code},
            headers={
                "Referer": sess.url(HOME_URL),
                "Origin": sess.base,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )

        status = resp.status_code
        location = resp.headers.get("Location", "")
        if status in (301, 302, 303, 307, 308) and not looks_like_login_page(location):
            print("[+] 登录成功")
            return

        body = decode(resp.content)
        msg = _error_message(body) or f"HTTP {status}"
        last_msg = msg

        if "验证码" in msg:
            print(f"    [!] 验证码「{code}」不对，重试 {attempt}/{retries}")
            continue
        raise LoginError(f"登录失败：{msg}")

    raise LoginError(f"验证码连续出错 {retries} 次（最后提示：{last_msg}）")


def check_alive(sess: JwSession) -> bool:
    """探一下会话还活着没。不抛异常，只给布尔值。"""
    try:
        html = sess.text("/jsxsd/xsxk/xklc_list")
    except JwError:
        return False
    return bool(html)
