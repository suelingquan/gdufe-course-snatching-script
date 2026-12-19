"""广东财经大学综合教务（强智 jsxsd）选课工具包。

模块划分：
    net      —— HTTP 会话、GBK 解码、请求限速、Cookie 存取
    auth     —— 验证码 + 登录
    api      —— 选课轮次 / 课程列表发现
    reqspec  —— 解析 DevTools 里"Copy as cURL"的内容
    runner   —— 抢课主循环与结果判定
"""

__version__ = "1.0.0"
