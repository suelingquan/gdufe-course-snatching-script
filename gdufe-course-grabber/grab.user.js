// ==UserScript==
// @name         广财选课助手（强智 jsxsd）
// @namespace    http://jwxt.gdufe.edu.cn/
// @version      1.0.1
// @description  在广东财经大学教务系统选课页上，按课程名自动重复点击「选课」按钮
// @match        http://jwxt.gdufe.edu.cn/jsxsd/*
// @run-at       document-idle
// @grant        none
// ==/UserScript==

/*
 * 用法：
 *   1. 用 Tampermonkey / ScriptCat 安装本脚本
 *   2. 正常登录教务系统，进到选课页面（能看到课程表格和「选课」按钮那一页）
 *   3. 左上角出现面板：填课程名关键词 → 填间隔 → 点「开始抢课」
 *
 * 说明：
 *   - 只在你自己已经登录的页面里点按钮，不碰账号密码，不伪造请求
 *   - 抢到 / 遇到硬性失败（时间冲突、学分超限）会自动停
 *   - 间隔别填太小，1 秒左右就够；太快会被教务挡住，也影响别的同学
 *
 * 实现要点：
 *   强智的选课表格常在 iframe 里，所以脚本在每个 frame 都注入一份，
 *   共享的状态挂在 window.top 上；哪个 frame 找得到按钮就由它来点。
 */

(function () {
  'use strict';

  var TOP = window.top;
  var IS_TOP = window === TOP;
  var PANEL_ID = 'gdufe-grab-panel';
  var POLL_MS = 200;

  var state;
  try {
    state = TOP.__GDUFE_GRAB__;
    if (!state) {
      state = TOP.__GDUFE_GRAB__ = {
        running: false,
        keyword: '',
        interval: 1200,
        attempts: 0,
        lastClick: 0,
        status: '待机',
        log: []
      };
    }
  } catch (e) {
    return; // 跨域就退出
  }

  function stamp() {
    var d = new Date();
    function p(n) { return ('0' + n).slice(-2); }
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }

  function pushLog(text) {
    state.log.push(stamp() + '  ' + text);
    while (state.log.length > 40) state.log.shift();
  }

  // ---------------------------------------------------------------- 结果判定

  var HARD_STOP = [/冲突/, /学分/, /上限/, /门数/, /未开放/, /不在选课时间/, /请先登录/];

  function stop(reason) {
    state.running = false;
    if (reason) state.status = reason;
    if (IS_TOP) render();
  }

  function handleMessage(raw) {
    var msg = String(raw || '').replace(/\s+/g, ' ').trim();
    if (!msg) return;
    pushLog('返回：' + msg);

    // 满了就继续蹲，这条最常见
    if (/满|人数/.test(msg) && /失败|已满/.test(msg)) {
      state.status = '满了，继续蹲（已点 ' + state.attempts + ' 次）';
      return;
    }
    for (var i = 0; i < HARD_STOP.length; i++) {
      if (HARD_STOP[i].test(msg)) {
        stop('停下：' + msg);
        return;
      }
    }
    if (/成功/.test(msg) && !/失败/.test(msg)) {
      stop('抢到了！' + msg);
      return;
    }
    state.status = msg;
  }

  // 强智用 alert 播报结果，这里拦下来，别一直弹窗
  var rawAlert = window.alert;
  window.alert = function (msg) {
    if (state.running) {
      handleMessage(msg);
      return;
    }
    return rawAlert.apply(window, arguments);
  };

  var rawConfirm = window.confirm;
  window.confirm = function (msg) {
    if (state.running) {
      handleMessage(msg);
      return true;
    }
    return rawConfirm.apply(window, arguments);
  };

  // ---------------------------------------------------------------- 找按钮

  function rowOf(el) {
    if (el.closest) return el.closest('tr');
    var node = el.parentElement;
    var depth = 0;
    while (node && depth < 6) {
      if (node.tagName === 'TR') return node;
      node = node.parentElement;
      depth += 1;
    }
    return el.parentElement;
  }

  function findSelectButtons(keyword) {
    var found = [];
    var nodes = document.querySelectorAll('a, button, input[type="button"], input[type="submit"]');
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var text = (el.textContent || el.value || '').replace(/\s+/g, '');
      if (text !== '选课') continue;          // 只点「选课」，绝不动「退选」
      if (keyword) {
        var row = rowOf(el);
        var rowText = row ? (row.textContent || '') : '';
        if (rowText.indexOf(keyword) === -1) continue;
      }
      found.push(el);
    }
    return found;
  }

  function maybeTick() {
    if (!state.running) return;

    var now = Date.now();
    var gap = Math.max(400, Number(state.interval) || 1200);
    if (now - state.lastClick < gap) return;

    var buttons = findSelectButtons(state.keyword);
    if (!buttons.length) {
      if (IS_TOP) state.status = '没找到「选课」按钮，等待中…';
      return;
    }

    state.lastClick = now;
    state.attempts += 1;
    try {
      buttons[0].click();
      if (IS_TOP) state.status = '第 ' + state.attempts + ' 次点击，等返回…';
    } catch (e) {
      state.status = '点击失败：' + e.message;
    }
  }

  setInterval(maybeTick, POLL_MS);

  // ---------------------------------------------------------------- 面板

  function render() {
    if (!IS_TOP) return;
    var panel = document.getElementById(PANEL_ID);
    if (!panel) return;

    var status = panel.querySelector('[data-role="status"]');
    if (status) status.textContent = '状态：' + state.status;

    var count = panel.querySelector('[data-role="count"]');
    if (count) count.textContent = '已点击：' + state.attempts;

    var logBox = panel.querySelector('[data-role="log"]');
    if (logBox) {
      logBox.textContent = state.log.slice(-8).join('\n');
      logBox.scrollTop = logBox.scrollHeight;
    }

    var startBtn = panel.querySelector('[data-role="start"]');
    if (startBtn) {
      startBtn.disabled = state.running;
      startBtn.style.opacity = state.running ? 0.45 : 1;
    }
    var stopBtn = panel.querySelector('[data-role="stop"]');
    if (stopBtn) {
      stopBtn.disabled = !state.running;
      stopBtn.style.opacity = state.running ? 1 : 0.45;
    }
  }

  function buildPanel() {
    if (!IS_TOP || document.getElementById(PANEL_ID)) return;
    if (!document.body) return;

    var box = document.createElement('div');
    box.id = PANEL_ID;
    box.style.cssText = [
      'position:fixed', 'top:10px', 'left:10px', 'z-index:2147483647',
      'width:270px', 'padding:10px', 'border-radius:8px',
      'background:rgba(28,32,38,.95)', 'color:#eaeef3',
      'font:12px/1.6 "Segoe UI","Microsoft YaHei",sans-serif',
      'box-shadow:0 6px 24px rgba(0,0,0,.35)', 'text-align:left'
    ].join(';');

    box.innerHTML = [
      '<div style="font-weight:600;margin-bottom:6px">广财选课助手</div>',
      '<div style="display:flex;gap:6px;margin-bottom:6px">',
      '  <input data-role="kw" placeholder="课程名关键词（可空）" style="flex:1;min-width:0;padding:4px 6px;border-radius:4px;border:1px solid #3a414b;background:#1b1f25;color:#eaeef3">',
      '  <input data-role="itv" type="number" min="400" step="100" style="width:66px;padding:4px;border-radius:4px;border:1px solid #3a414b;background:#1b1f25;color:#eaeef3">',
      '</div>',
      '<div style="display:flex;gap:6px;margin-bottom:6px">',
      '  <button data-role="start" style="flex:1;padding:5px;border:0;border-radius:4px;background:#2f855a;color:#fff;cursor:pointer">开始抢课</button>',
      '  <button data-role="stop" disabled style="flex:1;padding:5px;border:0;border-radius:4px;background:#9b2c2c;color:#fff;cursor:pointer;opacity:.45">停止</button>',
      '</div>',
      '<div data-role="status">状态：待机</div>',
      '<div data-role="count">已点击：0</div>',
      '<pre data-role="log" style="margin:6px 0 0;max-height:96px;overflow:auto;white-space:pre-wrap;font-size:11px;color:#9aa5b1"></pre>'
    ].join('');

    document.body.appendChild(box);

    var kw = box.querySelector('[data-role="kw"]');
    var itv = box.querySelector('[data-role="itv"]');
    kw.value = state.keyword;
    itv.value = state.interval;

    kw.addEventListener('input', function () {
      state.keyword = kw.value.trim();
    });
    itv.addEventListener('change', function () {
      var v = parseInt(itv.value, 10);
      state.interval = isNaN(v) ? 1200 : Math.max(400, v);
      itv.value = state.interval;
    });

    box.querySelector('[data-role="start"]').addEventListener('click', function () {
      state.keyword = kw.value.trim();
      state.attempts = 0;
      state.lastClick = 0;
      state.running = true;
      state.status = '开始抢课';
      pushLog('开始，关键词「' + (state.keyword || '不限') + '」，间隔 ' + state.interval + 'ms');
      render();
    });

    box.querySelector('[data-role="stop"]').addEventListener('click', function () {
      stop('已手动停止');
    });

    render();
  }

  if (IS_TOP) {
    buildPanel();
    // 页面/iframe 刷新后面板可能被冲掉，定期补挂
    setInterval(function () {
      buildPanel();
      render();
    }, 800);
  }
})();
