#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""广东财经大学选课助手（强智 jsxsd 教务系统）。

用法速查：
    python grab.py login                    # 登录一次，会话存到 .session.json
    python grab.py rounds                   # 看有哪些选课轮次
    python grab.py courses                  # 看某轮次的课，顺手列出 jx0404id
    python grab.py grab --from-curl req.txt # 用 DevTools 录下来的请求反复抢

详细说明见 README.md。
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

from jwxt import api, auth, net, reqspec, runner

SESSION_FILE = ".session.json"
LOG_FILE = "grab.log"

_DEBUG = False


# ---------------------------------------------------------------- 小工具


def _width(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s: str, n: int) -> str:
    s = str(s)
    return s + " " * max(0, n - _width(s))


def print_table(headers: list[str], rows: list[list[str]]) -> None:
    widths = [_width(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            if i < len(widths):
                widths[i] = max(widths[i], _width(str(cell)))
    print("  ".join(_pad(h, widths[i]) for i, h in enumerate(headers)).rstrip())
    print("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        print("  ".join(_pad(c, widths[i]) for i, c in enumerate(row)).rstrip())


def build_session(args) -> net.JwSession:
    sess = net.JwSession(
        args.base,
        interval=args.interval,
        jitter=args.jitter,
        timeout=args.timeout,
        cookie=args.cookie,
        verbose=args.verbose,
    )
    if not args.cookie and sess.load(args.session):
        print(f"[*] 已载入会话：{args.session}")
    return sess


def require_login(sess: net.JwSession) -> None:
    if not sess.cookie_header():
        raise SystemExit("没有可用会话。先跑：python grab.py login")


def parse_start_at(value: str) -> datetime:
    value = value.strip()
    now = datetime.now()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m-%d %H:%M", "%H:%M"):
        try:
            dt = datetime.strptime(value, fmt)
        except ValueError:
            continue
        if fmt == "%H:%M":
            dt = now.replace(hour=dt.hour, minute=dt.minute, second=0, microsecond=0)
            if dt <= now:
                dt += timedelta(days=1)
        elif fmt == "%m-%d %H:%M":
            dt = dt.replace(year=now.year)
            if dt <= now:
                dt = dt.replace(year=now.year + 1)
        return dt
    raise SystemExit(f"看不懂的时间格式：{value}（示例：2026-12-01 12:00:00）")


# ---------------------------------------------------------------- 子命令


def cmd_login(args) -> int:
    sess = build_session(args)

    username = args.user or input("学号: ").strip()
    password = args.password or os.environ.get("JWXT_PASSWORD") or getpass.getpass("密码: ")

    try:
        auth.login(sess, username, password, captcha_mode=args.captcha, retries=args.retries)
    except auth.LoginError as exc:
        print(f"[x] {exc}")
        return 1

    if auth.check_alive(sess):
        print("[+] 会话校验通过（能读到选课页面）")
    else:
        print("[!] 登录成功，但读不到选课页面——可能还没到选课时间，先继续")

    sess.save(args.session)
    print(f"[+] 会话已保存到 {args.session}，之后不用重复登录")
    return 0


def cmd_rounds(args) -> int:
    sess = build_session(args)
    require_login(sess)
    rounds = api.list_rounds(sess)

    if not rounds:
        print("[!] 没解析到选课轮次。可能：还没到选课时间 / 页面结构变了。")
        print("    可以打开浏览器手动看一眼 /jsxsd/xsxk/xklc_list。")
        return 1

    print_table(
        ["#", "轮次名称", "选课时间", "jx0502zbid"],
        [[str(i + 1), r.name, r.time_range, r.zbid] for i, r in enumerate(rounds)],
    )
    print("\n下一步：python grab.py courses --round " + rounds[0].zbid)
    return 0


def _pick_list_endpoint(
    sess: net.JwSession, candidates: list[str], keyword: str
) -> tuple[str, list[api.Course] | None]:
    """挨个试课程列表接口，返回第一个能返回 JSON 的。

    接口名在页面里不一定扫得到，所以扫到的之外还会用已知名字兜底。
    """
    fallback = ""
    for ep in candidates:
        try:
            courses = api.fetch_courses(sess, ep, keyword=keyword, page_size=18, max_pages=1)
        except net.JwError as exc:
            if _DEBUG:
                print(f"    [debug] {ep} 不可用：{exc}")
            continue
        if courses:
            return ep, courses
        if not fallback:
            fallback = ep  # 能返回 JSON 但结果为空，也算这个接口是对的
    return fallback, None


_DEBUG = False


def cmd_courses(args) -> int:
    global _DEBUG
    _DEBUG = args.verbose
    sess = build_session(args)
    require_login(sess)

    zbid = args.round
    if not zbid:
        rounds = api.list_rounds(sess)
        if not rounds:
            print("[!] 没解析到选课轮次，请用 --round 手动指定 jx0502zbid")
            return 1
        zbid = rounds[0].zbid
        print(f"[*] 没指定 --round，默认用第一个：{rounds[0].name} ({zbid})")

    print(f"[*] 进入选课轮次 {zbid}")
    html = api.enter_round(sess, zbid)

    eps = api.scan_endpoints(html)
    print(f"[*] 页面里扫到的接口：list={eps['list'] or '无'}  oper={eps['oper'] or '无'}")

    list_ep = args.list_ep
    if list_ep:
        courses = api.fetch_courses(sess, list_ep, keyword=args.keyword)
    else:
        candidates = api.candidate_list_endpoints(eps["list"])
        if _DEBUG:
            print(f"    [debug] 依次尝试：{candidates}")
        list_ep, courses = _pick_list_endpoint(sess, candidates, args.keyword)
        if list_ep and courses is None:
            courses = api.fetch_courses(sess, list_ep, keyword=args.keyword)

    if not list_ep:
        print("[!] 没找到可用的课程列表接口。")
        print("    最靠谱的办法：DevTools 里抓一次「查询课程」的请求，")
        print("    Copy as cURL，然后 python grab.py grab --from-curl req.txt")
        return 1

    print(f"[*] 课程列表接口：{list_ep}")
    if not courses:
        print("[!] 这个轮次/关键词下没查到课。")
        return 1
    if args.limit:
        courses = courses[: args.limit]

    rows = []
    for c in courses:
        cap = "?"
        if c.xkrs.isdigit() and c.syrs.lstrip("-").isdigit():
            cap = str(int(c.xkrs) + int(c.syrs))
        rows.append([c.kch, c.kcmc, c.xf, c.skls, c.sksj, f"{c.xkrs}/{cap}", c.jx0404id or "（未解析到）"])

    print_table(
        ["课程号", "课程名称", "学分", "教师", "上课时间", "已选/容量", "jx0404id"],
        rows,
    )

    if _DEBUG and any(not c.jx0404id for c in courses):
        print("\n[debug] 有课程没解析出 jx0404id，下面是它的操作列原始 HTML：")
        for c in courses:
            if not c.jx0404id:
                print(f"  {c.kcmc}: {c.oper_html[:400]}")
                break

    oper = api.derive_oper(list_ep)
    print(f"\n[*] 推测的选课接口：{oper}")
    print("    抢课示例：")
    print(f"    python grab.py grab --id <jx0404id> --oper {oper}")
    print("    （更稳的做法是 DevTools 里 Copy as cURL，用 --from-curl）")
    return 0


def _load_spec(args, sess: net.JwSession) -> reqspec.RequestSpec:
    if args.from_curl:
        if args.from_curl == "-":
            raw = sys.stdin.read()
        else:
            # utf-8-sig 顺手吃掉记事本的 BOM
            raw = Path(args.from_curl).read_text(encoding="utf-8-sig")
        spec = reqspec.parse_any(raw)
    elif args.url:
        spec = reqspec.RequestSpec(method="GET", url=args.url)
    elif args.id:
        if not args.oper:
            raise SystemExit("用 --id 时必须同时给 --oper，例如 --oper ggxxkxkOper（漏了就先跑 courses 看提示）")
        spec = reqspec.RequestSpec(
            method="GET",
            url=api.build_oper_url(sess, args.oper, args.id, args.kcid or ""),
        )
    else:
        raise SystemExit("至少要给 --from-curl / --url / --id 其中一个")

    # 录制内容里的 Cookie 挪到 session 上，避免和 session 里的重复
    for key in list(spec.headers):
        if key.lower() == "cookie":
            sess.set_cookie_header(spec.headers.pop(key))
        elif key.lower() in ("host", "content-length"):
            spec.headers.pop(key)
    return spec


def cmd_grab(args) -> int:
    sess = build_session(args)
    spec = _load_spec(args, sess)  # 先解析录制内容，里面可能带着 Cookie
    require_login(sess)

    start_at = parse_start_at(args.start_at) if args.start_at else None

    policy = runner.Policy(
        interval=args.interval,
        jitter=args.jitter,
        max_attempts=1 if args.once else args.max_attempts,
        duration=args.duration,
        stop_on_conflict=not args.retry_conflict,
        stop_on_limit=not args.retry_limit,
        start_at=start_at,
        lead=args.lead,
    )

    log_path = Path(args.log)
    log_file = log_path.open("a", encoding="utf-8")

    def log(line: str) -> None:
        log_file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {line}\n")
        log_file.flush()

    print("=" * 70)
    print(f"目标：{spec.url}")
    if args.id:
        print(f"课程 id：{args.id}")
    print(f"间隔：{policy.interval:.2f}s ±{policy.jitter:.2f}s    上限：{policy.max_attempts or '不限'} 次")
    if start_at:
        print(f"定时：{start_at:%Y-%m-%d %H:%M:%S}（提前 {policy.lead:g}s 开火）")
    print(f"日志：{log_path.resolve()}")
    print("=" * 70)

    grabber = runner.Grabber(sess, spec, policy, log=log)
    try:
        report = grabber.run()
    except KeyboardInterrupt:
        print("\n[!] 手动中断")
        report = grabber.report
        if report.result is None:
            return 130

    print("\n" + "=" * 70)
    print(f"尝试次数：{report.attempts}    耗时：{report.elapsed:.1f}s    请求总数：{sess.sent}")
    if report.result:
        print(f"最终结果：{report.result}")
    if report.counts:
        summary = "  ".join(f"{k}={v}" for k, v in sorted(report.counts.items()))
        print(f"返回分布：{summary}")
    print("=" * 70)
    log(f"FINISH attempts={report.attempts} elapsed={report.elapsed:.1f}s result={report.result}")

    result = report.result
    if result and result.verdict.is_ok:
        print("[√] 抢到了，去教务系统刷新确认一下。")
        return 0
    if result and result.verdict is runner.Verdict.AUTH:
        print("[x] 会话过期了。重新跑 login，或者重新抓一次 Cookie。")
        return 2
    if result and result.verdict is runner.Verdict.CAPTCHA:
        print("[x] 系统要求验证码，脚本没法自动过，请手动选这门课。")
        return 2
    print("[!] 没抢到。可以调大 --max-attempts 继续蹲。")
    return 1


# ---------------------------------------------------------------- 入口


def add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--base", default=net.DEFAULT_BASE, help="教务系统地址")
    p.add_argument("--interval", type=float, default=1.0, help="两次请求的间隔秒数（默认 1.0）")
    p.add_argument("--jitter", type=float, default=0.4, help="间隔的随机抖动（默认 0.4）")
    p.add_argument("--timeout", type=float, default=8.0, help="单次请求超时秒数")
    p.add_argument("--cookie", default="", help="直接给一条 Cookie 字符串，绕过 login")
    p.add_argument("--session", default=SESSION_FILE, help=f"会话文件（默认 {SESSION_FILE}）")
    p.add_argument("-v", "--verbose", action="store_true", help="打印调试信息")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="grab.py",
        description="广东财经大学选课助手（强智 jsxsd）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("login", help="登录并保存会话")
    add_common(p)
    p.add_argument("--user", help="学号")
    p.add_argument("--password", help="密码（不给则交互输入，更安全）")
    p.add_argument("--captcha", choices=["auto", "ddddocr", "manual"], default="auto")
    p.add_argument("--retries", type=int, default=6, help="验证码最多重试次数")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("rounds", help="列出选课轮次")
    add_common(p)
    p.set_defaults(func=cmd_rounds)

    p = sub.add_parser("courses", help="列出某轮次的课程")
    add_common(p)
    p.add_argument("--round", default="", help="jx0502zbid，不给则用第一个轮次")
    p.add_argument("--keyword", default="", help="按课程名/教师搜索")
    p.add_argument("--list-ep", default="", help="指定课程列表接口名，如 xsxkGgxxkxk")
    p.add_argument("--limit", type=int, default=0, help="最多显示多少条")
    p.set_defaults(func=cmd_courses)

    p = sub.add_parser("grab", help="开始抢课")
    add_common(p)
    p.add_argument("--from-curl", metavar="FILE", help="DevTools 录制的 cURL/fetch（用 - 从标准输入读）")
    p.add_argument("--url", help="选课接口完整 URL")
    p.add_argument("--id", help="教学任务 id（jx0404id）")
    p.add_argument("--oper", help="选课接口名，如 ggxxkxkOper / bxxkOper")
    p.add_argument("--kcid", default="", help="课程 id，拼 URL 时会带上")
    p.add_argument("--once", action="store_true", help="只打一次，看看返回什么")
    p.add_argument("--max-attempts", type=int, default=0, help="最多尝试次数，0=不限")
    p.add_argument("--duration", type=float, default=0.0, help="最多抢多少秒，0=不限")
    p.add_argument("--start-at", default="", help='定时开始，如 "2026-12-01 12:00:00" 或 "12:00"')
    p.add_argument("--lead", type=float, default=2.0, help="比开始时间提前多少秒开火")
    p.add_argument("--retry-conflict", action="store_true", help="时间冲突也继续重试")
    p.add_argument("--retry-limit", action="store_true", help="学分超限也继续重试")
    p.add_argument("--log", default=LOG_FILE, help=f"日志文件（默认 {LOG_FILE}）")
    p.set_defaults(func=cmd_grab)

    args = parser.parse_args(argv)
    if args.interval < 0.3 and not getattr(args, "once", False):
        print("[!] 警告：间隔 < 0.3s 已经很像在打服务器了，容易被封 IP，也可能影响其他同学。")

    try:
        return args.func(args)
    except reqspec.ParseError as exc:
        print(f"[x] 录制内容解析失败：{exc}")
        return 1
    except net.AuthExpired as exc:
        print(f"[x] {exc}")
        return 2
    except net.JwError as exc:
        print(f"[x] {exc}")
        return 1
    except KeyboardInterrupt:
        print("\n[!] 已中断")
        return 130


if __name__ == "__main__":
    sys.exit(main())
