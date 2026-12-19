"""选课轮次、课程列表的发现与解析。

强智系统的页面结构在各校各版本之间并不统一，所以这里一律写成宽松匹配：
  * 轮次：按 href 里的 jx0502zbid 找
  * 接口：按页面源码里的 xsxkkc/ 前缀扫
命名规律（实测与多校脚本一致）：
    xsxkGgxxkxk  ↔  ggxxkxkOper
    xsxkBxxk     ↔  bxxkOper
    xsxkXxxk     ↔  xxxkOper
即去掉 x sxk 前缀、首字母小写、加 Oper。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlencode

from .net import JwError, JwSession, decode, looks_like_login_page

_TAG_RE = re.compile(r"<[^>]+>")
_ROUND_HREF_RE = re.compile(
    r'href\s*=\s*["\']([^"\']*jx0502zbid=([0-9A-Za-z]{6,})[^"\']*)["\']', re.I
)
_EP_SPLIT_RE = re.compile(r"xsxkkc/([A-Za-z0-9_]+)")
# 页面上也可能只出现接口名本身（tab 的 onclick / JS 变量里）
_EP_BARE_RE = re.compile(r"\b(xsxk[A-Z][A-Za-z0-9]{2,}|[a-z][A-Za-z0-9]{2,}Oper)\b")
_EP_BLACKLIST = {
    "xsxkkc",
    "xsxkIndex",
    "xsxkList",
    "xsxkjg",
    "xsxkjgList",
    "xsxkOper",
    "xsxkIndexList",
}

_JX_KV_RE = re.compile(r"jx0404id[^0-9]{0,8}(\d{5,})", re.I)
_KC_KV_RE = re.compile(r"\bkcid[^0-9]{0,8}(\d{5,})", re.I)
_QUOTED_NUM_RE = re.compile(r"['\"](\d{5,})['\"]")
_LONG_NUM_RE = re.compile(r"\d{10,}")

# 强智常见的课程列表接口名。扫不到就按这几个挨个试。
CANDIDATE_LIST_ENDPOINTS = [
    "xsxkGgxxkxk",  # 公共选修课
    "xsxkBxxk",     # 必修课
    "xsxkXxxk",     # 选修课
]

# DataTables 的列顺序，必须和 mDataProp_N 一一对应
PROPS = [
    "kch", "kcmc", "xf", "skls", "sksj", "skdd",
    "xqmc", "xkrs", "syrs", "ctsm", "szkcflmc", "czOper",
]


@dataclass
class Round:
    zbid: str
    name: str
    time_range: str = ""
    href: str = ""


@dataclass
class Course:
    kch: str
    kcmc: str
    xf: str
    skls: str
    sksj: str
    skdd: str
    xkrs: str
    syrs: str
    jx0404id: str = ""
    kcid: str = ""
    oper_html: str = ""

    @property
    def full(self) -> bool:
        """粗略判断是否已满（余量为 0 或无法解析）。"""
        try:
            return int(self.syrs) <= 0
        except (TypeError, ValueError):
            return False


def _plain(html: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub("", html)).strip()


# ---------------------------------------------------------------- 轮次


def list_rounds(sess: JwSession) -> list[Round]:
    html = sess.text("/jsxsd/xsxk/xklc_list")
    rounds: list[Round] = []
    seen: set[str] = set()

    for row_html in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        m = _ROUND_HREF_RE.search(row_html)
        if not m:
            continue
        href, zbid = m.group(1), m.group(2)
        if zbid in seen:
            continue
        seen.add(zbid)

        cells = [
            _plain(c)
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S | re.I)
        ]
        cells = [c for c in cells if c]
        name = cells[1] if len(cells) > 1 else (cells[0] if cells else zbid)
        time_range = cells[2] if len(cells) > 2 else ""
        rounds.append(Round(zbid=zbid, name=name, time_range=time_range, href=href))

    return rounds


def enter_round(sess: JwSession, zbid: str) -> str:
    """进入某个选课轮次。

    这一步不能省：强智把"你当前在哪个轮次"记在 session 里，
    不先 GET 一次 xsxk_index 就直接打选课接口，会返回 404 或者"选课未开放"。
    """
    return sess.text(f"/jsxsd/xsxk/xsxk_index?jx0502zbid={zbid}")


# ---------------------------------------------------------------- 接口发现


def scan_endpoints(html: str) -> dict[str, list[str]]:
    names: set[str] = set()
    names.update(_EP_SPLIT_RE.findall(html))
    names.update(_EP_BARE_RE.findall(html))
    names = {n for n in names if n and n not in _EP_BLACKLIST}
    ordered = sorted(names)
    oper = [n for n in ordered if n.lower().endswith("oper")]
    listing = [n for n in ordered if not n.lower().endswith("oper")]
    return {"oper": oper, "list": listing}


def candidate_list_endpoints(scanned: list[str]) -> list[str]:
    """扫到的优先，再用已知接口名兜底。"""
    out = list(scanned)
    for name in CANDIDATE_LIST_ENDPOINTS:
        if name not in out:
            out.append(name)
    return out


def derive_oper(list_ep: str) -> str:
    core = list_ep[4:] if list_ep.lower().startswith("xsxk") else list_ep
    if not core:
        return ""
    return core[:1].lower() + core[1:] + "Oper"


# ---------------------------------------------------------------- 课程列表


def _guess_jx0404id(oper_html: str, blob: str) -> str:
    """教学任务 id。优先认 jx0404id=xxx，其次取 JS 调用里的第二个长数字。"""
    for text in (oper_html, blob):
        m = _JX_KV_RE.search(text)
        if m:
            return m.group(1)
    for text in (oper_html, blob):
        nums = [n for n in _QUOTED_NUM_RE.findall(text) if len(n) >= 10]
        if nums:
            return nums[-1]
    for text in (oper_html, blob):
        runs = _LONG_NUM_RE.findall(text)
        if runs:
            return max(runs, key=len)
    return ""


def _guess_kcid(oper_html: str, blob: str, kch: str) -> str:
    for text in (oper_html, blob):
        m = _KC_KV_RE.search(text)
        if m:
            return m.group(1)
    if kch.isdigit() and 5 <= len(kch) <= 14:
        return kch
    return ""


def _row_to_course(row: dict) -> Course:
    oper_html = str(row.get("czOper") or "")
    blob = oper_html + " " + " ".join(str(v) for v in row.values())
    kch = str(row.get("kch", "") or "")
    return Course(
        kch=kch,
        kcmc=str(row.get("kcmc", "") or ""),
        xf=str(row.get("xf", "") or ""),
        skls=str(row.get("skls", "") or ""),
        sksj=str(row.get("sksj", "") or ""),
        skdd=str(row.get("skdd", "") or ""),
        xkrs=str(row.get("xkrs", "") or ""),
        syrs=str(row.get("syrs", "") or ""),
        jx0404id=_guess_jx0404id(oper_html, blob),
        kcid=_guess_kcid(oper_html, blob, kch),
        oper_html=oper_html,
    )


def fetch_courses(
    sess: JwSession,
    list_ep: str,
    *,
    keyword: str = "",
    page_size: int = 100,
    max_pages: int = 10,
) -> list[Course]:
    params = {
        "kcxx": keyword,
        "skls": "",
        "skxq": "",
        "skjc": "",
        "sfym": "false",   # false = 把已满的课也返回，抢课就要看这个
        "sfct": "true",
        "szjylb": "",
        "sfxx": "true",
    }

    courses: list[Course] = []
    for page in range(max_pages):
        data: dict[str, object] = {
            "sEcho": page + 1,
            "iColumns": len(PROPS),
            "sColumns": "",
            "iDisplayStart": page * page_size,
            "iDisplayLength": page_size,
        }
        for idx, prop in enumerate(PROPS):
            data[f"mDataProp_{idx}"] = prop

        resp = sess.post(f"/jsxsd/xsxkkc/{list_ep}", params=params, data=data)
        text = decode(resp.content).strip()

        if looks_like_login_page(text):
            raise JwError("会话已失效，请重新执行 login")

        try:
            payload = json.loads(text)
        except ValueError:
            snippet = re.sub(r"\s+", " ", text)[:200]
            raise JwError(
                f"接口 /jsxsd/xsxkkc/{list_ep} 返回的不是 JSON，可能接口名不对。"
                f"返回内容开头：{snippet}"
            ) from None

        rows = payload.get("aaData") or payload.get("rows") or payload.get("data") or []
        if not isinstance(rows, list):
            raise JwError(f"接口返回结构不认识：{list(payload)[:8]}")

        for row in rows:
            if isinstance(row, dict):
                courses.append(_row_to_course(row))
            elif isinstance(row, list):
                courses.append(_row_to_course(dict(zip(PROPS, row))))

        try:
            total = int(payload.get("iTotalRecords") or 0)
        except (TypeError, ValueError):
            total = 0
        if total and len(courses) >= total:
            break
        if len(rows) < page_size:
            break

    return courses


# ---------------------------------------------------------------- 提交选课


def build_oper_url(
    sess: JwSession,
    oper_ep: str,
    jx0404id: str,
    kcid: str = "",
) -> str:
    """按常见格式拼选课 URL。参数不全时，优先用 DevTools 录制的方式。"""
    pairs: list[tuple[str, str]] = []
    if kcid:
        pairs.append(("kcid", kcid))
    pairs += [("jx0404id", str(jx0404id)), ("xkzy", ""), ("trjf", "")]
    return f"{sess.base}/jsxsd/xsxkkc/{oper_ep}?{urlencode(pairs)}"
