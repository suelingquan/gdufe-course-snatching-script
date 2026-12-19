# 广财选课助手

针对 **广东财经大学综合教务管理系统**（`jwxt.gdufe.edu.cn`）的选课脚本。


---

## 一、先看风险

写这个工具是为了少点几下鼠标，不是鼓励你去跟全校拼谁的循环快。用之前请想清楚：

- **校规**：不少学校在《选课管理办法》里明确写了禁止用程序抢课，真被查到可能取消选课结果甚至给处分。这条你自己判断，我不替你打包票。
- **频率**：默认 1 秒 1 次。把间隔调到 100ms 挂一晚上，轻则 IP 被挡，重则选课服务器扛不住——**受害的是全校同学，也包括你自己**。脚本里已经写死了限速和抖动，建议别改太狠。
- **密码**：这套系统是 **HTTP 明文**，密码在网络上裸奔。别在公共 Wi-Fi 上跑 `login`，宿舍/家里更稳妥。
- **别多开**：同一个账号开一堆进程同时打，教务那边很容易看出异常。一个进程、一门课、一个合理的间隔，够了。

---

## 二、这套系统长什么样（实测）

| 项目 | 实际情况 |
| --- | --- |
| 厂商 | 湖南强智科技，`jsxsd` 框架 |
| 登录页 | `GET /jsxsd/`，下发 `JSESSIONID` |
| 登录接口 | `POST /jsxsd/xk/LoginToXkLdap` |
| 登录字段 | `USERNAME` / `PASSWORD` / `RANDOMCODE`（无前端加密） |
| 验证码 | `GET /jsxsd/verifycode.servlet`，62×22 JPEG，4 位数字+小写字母，噪点很少 |
| 编码 | 响应是 **GBK**（个别出错页是 UTF-8，脚本两种都兼容） |
| 选课入口 | `GET /jsxsd/xsxk/xklc_list` → `GET /jsxsd/xsxk/xsxk_index?jx0502zbid=...` |
| 课程查询 | `POST /jsxsd/xsxkkc/xsxk<类型>` （DataTables 格式，返回 JSON） |
| 选课提交 | `GET /jsxsd/xsxkkc/<类型>Oper?jx0404id=...`，返回一段短文本 |
| 结果样式 | `选课成功` / `选课失败：此课堂选课人数已满！` / `{"success":true,...}` |

两个容易踩的坑：

1. **必须先 GET 一次 `xsxk_index?jx0502zbid=...`**。强智把"你当前在哪个轮次"记在 session 里，跳过这步直接打选课接口会返回 404 或"选课未开放"。
2. **选课接口按类型分了好几套**：公选课 `ggxxkxkOper`、必修 `bxxkOper`、选修 `xxxkOper`……名字在学院/年份之间还会变。所以本工具不硬编码，让你录一次。

---

## 三、安装

```bash
pip install -r requirements.txt
python tests/test_offline.py     # 离线自测，应当全部 PASS
```

只要 Python 3.9+ 和 `requests`。

---

## 四、三条上手路线

### 路线 A：录制 + 重放（最稳，推荐）

只要你会按 F12，这条路基本不会失败，因为它**不依赖任何页面结构假设**——你浏览器里点得通，脚本就点得通。

1. 浏览器登录教务系统，进到**能看见"选课"按钮的课程列表页**。
2. `F12` → **Network** → 清空 → 点一次那门课的「选课」。
3. 在请求列表里找到那个请求（一般叫 `xxxOper`），右键 → **Copy** → **Copy as cURL (bash)**。
4. 新建 `req.txt`，把内容整段粘进去。
5. 跑：

```bash
python grab.py grab --from-curl req.txt
```

脚本会自动从这段 cURL 里取出 Cookie、URL、Referer，然后按 1 秒 ±0.4 秒的节奏反复重放，直到抢到为止。

> 更省事的做法：直接 `python grab.py grab --from-curl -` 然后粘贴，Ctrl+Z 回车（Windows）/ Ctrl+D（Linux）。

### 路线 B：账号密码全自动

```bash
python grab.py login          # 输学号密码 + 验证码，会话存进 .session.json
python grab.py rounds         # 看有哪些选课轮次
python grab.py courses        # 看该轮次的课，顺带列出 jx0404id
python grab.py grab --id 202320242005563 --oper ggxxkxkOper
```

`login` 的验证码：装了 [`ddddocr`](https://github.com/sml2h3/ddddocr) 就自动识别，没装会弹图片让你手输（抢课前登录一次就行，不用每次输）。

```bash
pip install ddddocr     # 可选，装了就不用每次手输验证码
```

> 注意：`courses` 命令靠扫页面里的接口名 + 已知接口名兜底来猜课程列表接口。我没办法拿你的账号登录实测，
> 所以这一步是**尽力而为**。如果它说"没找到可用的课程列表接口"，别纠结，直接用路线 A。

### 路线 C：油猴脚本（不装 Python）

`grab.user.js` 拖进 Tampermonkey / ScriptCat 就行。登录后进选课页，左上角出现面板，填课程名关键词点「开始抢课」。
它的原理是**在你自己的浏览器里反复点「选课」按钮**，不碰账号密码，也不伪造请求。
缺点是速度受页面渲染限制，比路线 A 慢；好处是出问题一眼能看见。

---

## 五、`grab` 的常用参数

```bash
python grab.py grab --from-curl req.txt \
    --interval 1.0 \        # 请求间隔（秒），别低于 0.5
    --jitter 0.4 \          # 间隔随机抖动，避免形成完美规律的机器流量
    --start-at "12:00" \    # 定时开火，支持 "12:00" / "2026-12-01 12:00:00"
    --lead 2 \              # 比开始时间提前 2 秒开打
    --max-attempts 3000 \   # 最多试多少次，0=不限
    --duration 1800         # 最多抢半小时
```

其他：

| 参数 | 说明 |
| --- | --- |
| `--once` | 只打一次，看看系统到底回什么（**第一次用一定先跑这个**） |
| `--url URL` | 直接给完整选课 URL，不写 cURL |
| `--id` / `--oper` / `--kcid` | 按 id 拼 URL |
| `--retry-conflict` | 时间冲突也继续重试（默认会停，因为重试也没用） |
| `--retry-limit` | 学分超限也继续重试 |
| `--cookie "JSESSIONID=..."` | 直接从 F12 里复制 Cookie，跳过 `login` |
| `--log grab.log` | 日志文件，默认追加写 `grab.log` |

---

## 六、返回消息对照表

脚本会根据返回内容判断该停还是该继续：

| 系统返回 | 判定 | 脚本行为 |
| --- | --- | --- |
| `选课成功` / `{"success":true}` | success | **停，算成功** |
| `该课程已选` / `请勿重复选课` | already | **停，视为已达成** |
| `选课失败：此课堂选课人数已满！` | full | 继续蹲退课 |
| `选课未开放` / `不在选课时间` | closed | 继续等开放 |
| `与已选课程时间冲突` | conflict | 默认停（`--retry-conflict` 可改） |
| `学分已满` / `超过学分上限` | limit | 默认停（`--retry-limit` 可改） |
| 跳回登录页 / `请先登录` | auth | 停，提示重新登录 |
| 要求验证码 | captcha | 停，只能手动选 |

---

## 七、常见问题

**Q：`--once` 返回 `HTTP 404`？**
A：十有八九是没先进入选课轮次。用路线 A 的话，录制时请**先点进选课页面再点选课按钮**；
用路线 B 的话，先跑一次 `python grab.py courses --round <zbid>` 把 session 带进轮次。

**Q：`--once` 返回登录页 / 提示会话过期？**
A：Cookie 过期了。重跑 `login`，或重新 `Copy as cURL` 一次。

**Q：`login` 一直说验证码错误？**
A：验证码和 `JSESSIONID` 是绑定的，中间别用别的工具去碰同一个会话。脚本每次重试都会重新拉一张图。

**Q：会不会被学校发现？**
A：不知道，也没法保证。教务系统有访问日志，频率异常是很容易看出来的。这也是为什么默认限速 1 秒、带随机抖动。

**Q：能同时抢好几门吗？**
A：可以开多个进程，但**不建议**——请求量翻倍，也没必要。真要备选，优先选一门，抢不到再手动换。

---

## 八、目录结构

```
gdufe-course-grabber/
├── grab.py            # 命令行入口
├── grab.user.js       # 油猴脚本（路线 C）
├── jwxt/
│   ├── net.py         # 会话、GBK 解码、限速、Cookie 存取
│   ├── auth.py        # 验证码 + 登录
│   ├── api.py         # 轮次 / 课程列表 / 选课 URL
│   ├── reqspec.py     # 解析 Copy as cURL / fetch
│   └── runner.py      # 抢课主循环 + 结果判定
├── tests/
│   └── test_offline.py  # 离线自测（不联网）
├── requirements.txt
└── README.md
```

## 九、免责声明

仅供个人学习 HTTP 协议、会话管理与网页自动化之用。是否使用、如何使用由你决定，
因违反校纪校规或影响他人选课造成的一切后果，由使用者自行承担。
