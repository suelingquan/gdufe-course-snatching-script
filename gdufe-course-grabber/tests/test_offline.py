# -*- coding: utf-8 -*-
"""离线自测：完全不碰网络，只验证解析、接口发现与结果判定。

    python tests/test_offline.py

改完代码跑一下，全 PASS 再上。
"""

import contextlib
import io
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jwxt import api, net, reqspec, runner  # noqa: E402

FAILS: list[str] = []
OK: list[str] = []


def check(name, cond, detail=""):
    if cond:
        OK.append(name)
    else:
        FAILS.append(f"{name} :: {detail}")


def eq(name, got, want):
    check(name, got == want, f"got={got!r} want={want!r}")


# ---------------- 编码 ----------------
eq("decode gbk", net.decode("选课成功".encode("gbk")), "选课成功")
eq("decode utf8", net.decode("选课成功".encode("utf-8")), "选课成功")
eq("decode ascii", net.decode(b"true"), "true")
eq("decode empty", net.decode(b""), "")


# ---------------- 解析录制内容 ----------------
CURL_GET = r"""curl 'http://jwxt.gdufe.edu.cn/jsxsd/xsxkkc/ggxxkxkOper?kcid=02114320&cfbs=null&jx0404id=202320242005563&xkzy=&trjf=' \
  -H 'Accept: */*' \
  -H 'Cookie: JSESSIONID=ABC123' \
  -H 'Referer: http://jwxt.gdufe.edu.cn/jsxsd/xsxk/xsxk_index?jx0502zbid=XYZ' \
  -H 'User-Agent: Mozilla/5.0' \
  --compressed"""

spec = reqspec.parse_any(CURL_GET)
eq("curl method", spec.method, "GET")
check("curl url", "jx0404id=202320242005563" in spec.url, spec.url)
eq("curl cookie", spec.headers.get("Cookie"), "JSESSIONID=ABC123")
eq("curl body", spec.body, None)
check("curl referer", "jx0502zbid=XYZ" in spec.headers.get("Referer", ""), spec.headers)

CURL_POST = r"""curl "http://jwxt.gdufe.edu.cn/jsxsd/xsxkkc/xsxkGgxxkxk?kcxx=&sfym=false" ^
  -H "Content-Type: application/x-www-form-urlencoded; charset=UTF-8" ^
  --data-raw "sEcho=1&iColumns=12&iDisplayLength=15" ^
  -X POST"""
spec2 = reqspec.parse_any(CURL_POST)
eq("curl-post method", spec2.method, "POST")
eq("curl-post body", spec2.body, "sEcho=1&iColumns=12&iDisplayLength=15")
eq("curl-post ct", spec2.headers.get("Content-Type"), "application/x-www-form-urlencoded; charset=UTF-8")

FETCH = """fetch("http://jwxt.gdufe.edu.cn/jsxsd/xsxkkc/bxxkOper?jx0404id=123456", {
  "headers": {
    "accept": "*/*",
    "cookie": "JSESSIONID=ZZZ"
  },
  "method": "GET"
});"""
spec3 = reqspec.parse_any(FETCH)
eq("fetch method", spec3.method, "GET")
check("fetch url", spec3.url.endswith("jx0404id=123456"), spec3.url)
eq("fetch cookie", spec3.headers.get("cookie"), "JSESSIONID=ZZZ")

# 带 BOM 的文本（记事本/PowerShell 存出来的）
eq("bom curl", reqspec.parse_any("\ufeff" + CURL_GET).method, "GET")


# ---------------- 结果判定 ----------------
class FakeResp:
    def __init__(self, status=200, body="", headers=None):
        self.status_code = status
        self.content = body.encode("gbk") if isinstance(body, str) else body
        self.headers = headers or {}


CASES = [
    ("选课成功", runner.Verdict.SUCCESS),
    ("选课失败：此课堂选课人数已满！", runner.Verdict.FULL),
    ("该课程已选，请勿重复选课", runner.Verdict.ALREADY),
    ("与已选课程时间冲突", runner.Verdict.CONFLICT),
    ("选课失败：学分已满", runner.Verdict.LIMIT),
    ("选课未开放", runner.Verdict.CLOSED),
    ("请先登录系统", runner.Verdict.AUTH),
    (json.dumps({"success": True, "msg": "选课成功"}), runner.Verdict.SUCCESS),
    (json.dumps({"success": False, "msg": "教学班人数已满"}), runner.Verdict.FULL),
    ("true", runner.Verdict.SUCCESS),
    ("", runner.Verdict.UNKNOWN),
]
for body, want in CASES:
    eq(f"classify {body[:18]!r}", runner.classify(FakeResp(200, body)).verdict, want)

eq(
    "classify 302 login",
    runner.classify(FakeResp(302, "", {"Location": "/jsxsd/"})).verdict,
    runner.Verdict.AUTH,
)
eq("classify 404", runner.classify(FakeResp(404, "not found")).verdict, runner.Verdict.CLOSED)
LOGIN_HTML = '<html><img src="/jsxsd/verifycode.servlet"><input name="RANDOMCODE"></html>'
eq("classify login page", runner.classify(FakeResp(200, LOGIN_HTML)).verdict, runner.Verdict.AUTH)


# ---------------- 接口发现 ----------------
HTML = """
<a href="javascript:void(0)" onclick="query('xsxkGgxxkxk')">公选课</a>
<script>var u='/jsxsd/xsxkkc/ggxxkxkOper?jx0404id=';</script>
<script>var v='/jsxsd/xsxkkc/xsxkBxxk';var w='/jsxsd/xsxkkc/bxxkOper';</script>
"""
eps = api.scan_endpoints(HTML)
eq("scan list", eps["list"], ["xsxkBxxk", "xsxkGgxxkxk"])
eq("scan oper", eps["oper"], ["bxxkOper", "ggxxkxkOper"])
eq("derive ggxxk", api.derive_oper("xsxkGgxxkxk"), "ggxxkxkOper")
eq("derive bxxk", api.derive_oper("xsxkBxxk"), "bxxkOper")
eq("derive xxxk", api.derive_oper("xsxkXxxk"), "xxxkOper")


# ---------------- 轮次 ----------------
ROUNDS_HTML = """
<table id="tbKxkc">
<tr><th>序号</th><th>轮次名称</th><th>选课时间</th><th>操作</th></tr>
<tr><td>1</td><td>文化素质教育课程选课</td><td>2026-12-01 12:00 ~ 2026-12-03 12:00</td>
    <td><a href="xsxk_index?jx0502zbid=C99F1E600A81471C82A92A3F646273C6">进入选课</a></td></tr>
<tr><td>2</td><td>体育课选课</td><td>2026-12-05 12:00 ~ 2026-12-06 12:00</td>
    <td><a href="xsxk_index?jx0502zbid=AAAABBBBCCCCDDDD">进入选课</a></td></tr>
</table>
"""


class FakeSess:
    def __init__(self, html="", post_json=None):
        self._html = html
        self._post_json = post_json
        self.calls = []
        self.base = "http://jwxt.gdufe.edu.cn"

    def text(self, path, **kw):
        self.calls.append(("text", path))
        return self._html

    def post(self, path, **kw):
        self.calls.append(("post", path))
        return FakeResp(200, json.dumps(self._post_json or {}))


fs = FakeSess(html=ROUNDS_HTML)
rounds = api.list_rounds(fs)
eq("rounds count", len(rounds), 2)
eq("rounds name", rounds[0].name, "文化素质教育课程选课")
eq("rounds zbid", rounds[0].zbid, "C99F1E600A81471C82A92A3F646273C6")


# ---------------- 课程列表 ----------------
COURSE_JSON = {
    "iTotalRecords": 2,
    "aaData": [
        ["02114320", "美术赏析", "2.0", "张三", "周三 5-6节", "1教101", "广州校区", "58", "2", "",
         "公选课", '<a href="javascript:void(0)" onclick="xk(\'02114320\',\'202320242005563\')">选课</a>'],
        ["02114321", "音乐鉴赏", "2.0", "李四", "周四 7-8节", "1教202", "广州校区", "60", "0", "",
         "公选课", '<a href="javascript:void(0)" onclick="xk(\'02114321\',\'202320242005564\')">选课</a>'],
    ],
}
fs2 = FakeSess(post_json=COURSE_JSON)
courses = api.fetch_courses(fs2, "xsxkGgxxkxk")
eq("courses count", len(courses), 2)
eq("courses name", courses[0].kcmc, "美术赏析")
eq("courses jx0404id", courses[0].jx0404id, "202320242005563")
eq("courses kcid", courses[0].kcid, "02114320")
eq("courses not full", courses[0].full, False)
eq("courses full", courses[1].full, True)
url = api.build_oper_url(fs2, "ggxxkxkOper", "202320242005563", "02114320")
check(
    "oper url",
    url.startswith("http://jwxt.gdufe.edu.cn/jsxsd/xsxkkc/ggxxkxkOper?")
    and "jx0404id=202320242005563" in url,
    url,
)


# ---------------- 主循环 ----------------
class LoopSess:
    def __init__(self, bodies):
        self.bodies = bodies
        self.n = 0

    def request(self, method, url, **kw):
        body = self.bodies[min(self.n, len(self.bodies) - 1)]
        self.n += 1
        return FakeResp(200, body)


ls = LoopSess(["选课失败：此课堂选课人数已满！"] * 3 + ["选课成功"])
with contextlib.redirect_stdout(io.StringIO()):
    rep = runner.Grabber(ls, reqspec.RequestSpec("GET", "http://x/y"), runner.Policy(interval=0, jitter=0, max_attempts=10)).run()
eq("loop attempts", rep.attempts, 4)
eq("loop result", rep.result.verdict, runner.Verdict.SUCCESS)
eq("loop tally full", rep.counts.get("full"), 3)

ls2 = LoopSess(["与已选课程时间冲突"] * 5)
with contextlib.redirect_stdout(io.StringIO()):
    rep2 = runner.Grabber(ls2, reqspec.RequestSpec("GET", "http://x/y"), runner.Policy(interval=0, jitter=0)).run()
eq("conflict stops", rep2.attempts, 1)
eq("conflict verdict", rep2.result.verdict, runner.Verdict.CONFLICT)


print(f"PASS {len(OK)}  FAIL {len(FAILS)}")
for f in FAILS:
    print("  FAIL:", f)
sys.exit(1 if FAILS else 0)
