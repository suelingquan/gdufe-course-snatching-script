"""抢课主循环与结果判定。

强智的选课接口返回的不是标准 JSON，往往是：
    选课成功
    选课失败：此课堂选课人数已满！
    {"success":true,"msg":"..."}
    true
所以判定逻辑分三层：登录页特征 → JSON 标志位 → 关键词。
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Callable

import requests

from .net import JwSession, decode, looks_like_login_page
from .reqspec import RequestSpec

_TAG_RE = re.compile(r"<[^>]+>")


class Verdict(str, Enum):
    SUCCESS = "success"
    ALREADY = "already"      # 已经选过 → 目标达成
    FULL = "full"            # 人数满 → 继续等退课
    CONFLICT = "conflict"    # 时间冲突 → 重试没用
    LIMIT = "limit"          # 学分/门数超限 → 重试没用
    CLOSED = "closed"        # 未开放/未进入轮次 → 继续等
    AUTH = "auth"            # 会话过期
    CAPTCHA = "captcha"      # 要求验证码
    UNKNOWN = "unknown"
    NETWORK = "network"

    @property
    def is_ok(self) -> bool:
        return self in (Verdict.SUCCESS, Verdict.ALREADY)

    @property
    def is_fatal(self) -> bool:
        return self in (Verdict.AUTH, Verdict.CAPTCHA)


# 顺序很重要："与已选课程冲突" 要先命中 conflict，不能被 "已选" 抢走
_RULES: list[tuple[Verdict, tuple[str, ...]]] = [
    (Verdict.AUTH, ("请先登录", "登录超时", "未登录", "重新登录", "会话失效")),
    (Verdict.CAPTCHA, ("验证码",)),
    (Verdict.CONFLICT, ("冲突",)),
    (Verdict.LIMIT, ("学分", "门数", "上限", "超出")),
    (Verdict.ALREADY, ("已选", "重复选", "已经选过", "已存在", "无需重复")),
    (Verdict.FULL, ("人数已满", "已满", "名额", "容量", "余量", "满员")),
    (Verdict.CLOSED, ("未开放", "不在选课时间", "未开始", "已结束", "没有开放", "无此选课", "选课时间")),
]

_SUCCESS_WORDS = ("选课成功", "成功", "success")


@dataclass
class Result:
    verdict: Verdict
    message: str
    raw: str = ""

    def __str__(self) -> str:
        return f"[{self.verdict.value}] {self.message}"


def _plain(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub(" ", html)).strip()


def _by_keywords(text: str) -> tuple[Verdict, str] | None:
    low = text.lower()
    for verdict, words in _RULES:
        for w in words:
            if w in low:
                return verdict, text
    for w in _SUCCESS_WORDS:
        if w in low:
            return Verdict.SUCCESS, text
    return None


def classify(resp: requests.Response) -> Result:
    status = resp.status_code
    body = decode(resp.content).strip()

    if status in (301, 302, 303, 307, 308):
        location = resp.headers.get("Location", "")
        low = location.lower()
        if "logintoxk" in low or "verifycode" in low or low.rstrip("/").endswith("/jsxsd"):
            return Result(Verdict.AUTH, "被重定向到登录页，会话已过期", location)
        return Result(Verdict.UNKNOWN, f"HTTP {status} → {location}", location)

    if looks_like_login_page(body):
        return Result(Verdict.AUTH, "返回了登录页，会话已过期")

    if status == 404:
        return Result(
            Verdict.CLOSED,
            "HTTP 404：多半是没先进入选课轮次，或该轮次未开放",
            body[:200],
        )
    if status >= 500:
        return Result(Verdict.UNKNOWN, f"服务器错误 HTTP {status}", body[:200])

    raw = body[:300]

    # 纯文本的特殊值
    text = _plain(body)
    if text.lower() in ("true", "1", "ok", "success"):
        return Result(Verdict.SUCCESS, "接口返回 true", raw)

    # JSON
    if text.startswith(("{", "[")):
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            msg = str(
                payload.get("msg")
                or payload.get("message")
                or payload.get("info")
                or payload.get("errmsg")
                or ""
            ).strip()
            flag = None
            for key in ("success", "state", "ok", "result"):
                if key in payload:
                    flag = payload[key]
                    break
            if flag is None and "code" in payload:
                code = str(payload["code"]).lower()
                if code in ("1", "200", "true", "0"):
                    flag = True
            if flag is True or str(flag).lower() in ("true", "1"):
                return Result(Verdict.SUCCESS, msg or "接口返回成功", raw)
            if msg:
                hit = _by_keywords(msg)
                if hit:
                    return Result(hit[0], hit[1], raw)
            if flag is not None:
                return Result(Verdict.UNKNOWN, f"接口返回 {flag}：{msg or '无说明'}", raw)
        elif payload is True:
            return Result(Verdict.SUCCESS, "接口返回 true", raw)

    hit = _by_keywords(text)
    if hit:
        return Result(hit[0], hit[1], raw)
    return Result(Verdict.UNKNOWN, text[:120] or "空响应", raw)


# ---------------------------------------------------------------- 主循环


@dataclass
class Policy:
    interval: float = 1.0
    jitter: float = 0.4
    max_attempts: int = 0          # 0 = 不限
    duration: float = 0.0          # 秒，0 = 不限
    stop_on_conflict: bool = True
    stop_on_limit: bool = True
    start_at: datetime | None = None
    lead: float = 2.0


@dataclass
class Report:
    attempts: int = 0
    elapsed: float = 0.0
    result: Result | None = None
    counts: dict[str, int] = field(default_factory=dict)

    def tally(self, verdict: Verdict) -> None:
        self.counts[verdict.value] = self.counts.get(verdict.value, 0) + 1


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def wait_until(target: datetime) -> None:
    announced = False
    while True:
        remain = (target - datetime.now()).total_seconds()
        if remain <= 0:
            if announced:
                sys.stdout.write("\r" + " " * 60 + "\r")
            print(f"[*] 开始抢课 {_fmt(datetime.now())}")
            return
        announced = True
        if remain > 90:
            print(f"[*] 距离开始还有 {int(remain)} 秒（{_fmt(target)}）")
            time.sleep(min(30.0, remain - 60))
        else:
            sys.stdout.write(f"\r[*] 倒计时 {int(remain):3d} 秒 …  ")
            sys.stdout.flush()
            time.sleep(min(1.0, remain))


class Grabber:
    def __init__(
        self,
        sess: JwSession,
        spec: RequestSpec,
        policy: Policy,
        log: Callable[[str], None] | None = None,
    ):
        self.sess = sess
        self.spec = spec
        self.policy = policy
        self.log = log
        self.report = Report()
        self._last_verdict: Verdict | None = None
        self._dirty = False

    # ---- 输出 ----

    def _report_line(self, res: Result, elapsed: float) -> str:
        n = self.report.attempts
        return f"[{n:>5}] {elapsed:7.1f}s {res.verdict.value:<8} {res.message[:60]}"

    def _show(self, res: Result, elapsed: float) -> None:
        line = self._report_line(res, elapsed)
        if res.verdict != self._last_verdict:
            if self._dirty:
                sys.stdout.write("\n")
                self._dirty = False
            print(line)
            if self.log:
                self.log(line)
            self._last_verdict = res.verdict
        else:
            sys.stdout.write("\r" + line)
            sys.stdout.flush()
            self._dirty = True

    def _finish_line(self) -> None:
        if self._dirty:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self._dirty = False

    # ---- 主逻辑 ----

    def _should_stop(self, res: Result) -> bool:
        p = self.policy
        if res.verdict.is_ok or res.verdict.is_fatal:
            return True
        if res.verdict is Verdict.CONFLICT and p.stop_on_conflict:
            return True
        if res.verdict is Verdict.LIMIT and p.stop_on_limit:
            return True
        if p.max_attempts and self.report.attempts >= p.max_attempts:
            return True
        if p.duration and self.report.elapsed >= p.duration:
            return True
        return False

    def run(self) -> Report:
        p = self.policy
        if p.start_at:
            wait_until(p.start_at - timedelta(seconds=max(0.0, p.lead)))

        started = time.monotonic()
        backoff = 0.0
        headers = dict(self.spec.headers)

        while True:
            self.report.attempts += 1
            try:
                resp = self.sess.request(
                    self.spec.method,
                    self.spec.url,
                    headers=headers,
                    data=self.spec.body,
                )
            except requests.RequestException as exc:
                backoff = min(10.0, backoff * 2 or 1.0)
                res = Result(Verdict.NETWORK, f"{type(exc).__name__}: {exc}")
                if backoff:
                    time.sleep(backoff)
            else:
                backoff = 0.0
                res = classify(resp)

            self.report.elapsed = time.monotonic() - started
            self.report.tally(res.verdict)
            self._show(res, self.report.elapsed)
            self.report.result = res

            if self._should_stop(res):
                break

        self._finish_line()
        return self.report
