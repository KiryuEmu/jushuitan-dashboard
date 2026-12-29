(function () {
  "use strict";

  var COLORS = ["#2f6fed", "#18a058", "#f59e0b", "#8b5cf6", "#06b6d4",
                "#ef476f", "#64748b", "#0ea5e9", "#84cc16", "#f97316"];

  var state = {
    src: "",
    sources: [],
    overview: null,
    page: 1,
    pageSize: 20,
    q: "",
    sort: "",
    dir: "desc",
    start: "",
    end: "",
    date: "",
    amount: "",
    category: "",
    category2: "",
    mapMode: "map",
    options: null,
    jobId: null,
    jobTimer: null,
    reqSeq: 0,
    bsTimer: null,
    bsFull: false
  };

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) { node.className = cls; }
    if (text !== undefined && text !== null) { node.textContent = text; }
    return node;
  }

  function fmtNum(value, digits) {
    if (value === null || value === undefined || isNaN(value)) { return "—"; }
    var d = digits || 0;
    return Number(value).toLocaleString("zh-CN", {
      minimumFractionDigits: d, maximumFractionDigits: d
    });
  }

  function isRateField(data) {
    return !!(data && data.fields && data.fields.amount_kind === "rate");
  }

  function fmtPct(value, digits) {
    if (value === null || value === undefined || value === "" || isNaN(value)) { return "—"; }
    return (Number(value) * 100).toFixed(digits === undefined ? 2 : digits) + "%";
  }

  function isNumericText(text) {
    return /^-?\d+(\.\d+)?$/.test(String(text).trim());
  }

  function toast(message, bad) {
    var node = $("toast");
    node.textContent = message;
    node.className = "toast" + (bad ? " bad" : "");
    node.hidden = false;
    clearTimeout(node._timer);
    node._timer = setTimeout(function () { node.hidden = true; }, bad ? 5200 : 3000);
  }

  function loading(on) { $("loading").hidden = !on; }

  function api(path, options) {
    return fetch(path, options).then(function (resp) {
      return resp.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!resp.ok) {
          var msg = (data && data.error) ? data.error : ("HTTP " + resp.status);
          throw new Error(msg);
        }
        return data;
      });
    });
  }

  function debounce(fn, wait) {
    var timer = null;
    return function () {
      var args = arguments, self = this;
      clearTimeout(timer);
      timer = setTimeout(function () { fn.apply(self, args); }, wait);
    };
  }

  // ---------- 数据源 ----------
  function loadSources(force) {
    return api("/api/sources" + (force ? "?refresh=1" : "")).then(function (data) {
      state.sources = data.items || [];
      fillReportSources();
      $("server-time").textContent = "服务时间 " + data.server_time;
      $("source-count").textContent = " (" + state.sources.length + ")";
      var dirsBox = $("dirs");
      dirsBox.innerHTML = "";
      var dirs = data.dirs || [];
      if (dirs.length) {
        dirsBox.appendChild(document.createTextNode("目录: "));
        dirs.forEach(function (d) {
          var dirBtn = el("button", "link dir-link", (d.exists ? "✓ " : "✗ ") + d.path);
          dirBtn.type = "button";
          dirBtn.title = "点击在资源管理器里打开这个目录";
          dirBtn.addEventListener("click", function () { openDataDir(d.path); });
          dirsBox.appendChild(dirBtn);
        });
      }

      var list = $("source-list");
      list.innerHTML = "";
      if (!state.sources.length) {
        list.appendChild(el("li", "empty", "还没有数据。用下面的面板抓一次，或把 Excel 放进 Daily IO。"));
        $("source-pill").textContent = "无数据源";
        $("source-pill").className = "pill";
        state.src = "";
        renderEmptyMain();
        return;
      }
      state.sources.forEach(function (item) {
        var li = document.createElement("li");
        var btn = el("button", "source-item" + (item.id === state.src ? " active" : ""));
        btn.type = "button";
        btn.dataset.id = item.id;
        var tag = el("span", "tag " + item.kind,
          item.kind === "merged" ? "合并" : item.kind === "sqlite" ? "DB" : "XLSX");
        btn.appendChild(tag);
        btn.appendChild(el("span", "name", item.label));
        btn.title = item.path + (item.sheet ? " · " + item.sheet : "");
        btn.addEventListener("click", function () {
          if (state.src === item.id) { return; }
          state.src = item.id;
          state.page = 1;
          state.sort = "";
          state.q = "";
          $("search").value = "";
          refreshActiveSource();
          loadOverview().then(loadRows);
        });
        li.appendChild(btn);
        var openBtn = el("button", "source-open", "打开");
        openBtn.type = "button";
        openBtn.title = "在资源管理器里打开并定位: " + item.path;
        openBtn.addEventListener("click", function (ev) { openSourcePath(item.id, ev); });
        li.appendChild(openBtn);
        list.appendChild(li);
      });

      var exists = state.sources.some(function (i) { return i.id === state.src; });
      if (!exists) {
        state.src = state.sources[0].id;
        refreshActiveSource();
      }
      $("source-pill").textContent = "数据源 " + state.sources.length + " 个";
      $("source-pill").className = "pill on";
    });
  }

  function refreshActiveSource() {
    var found = null;
    state.sources.forEach(function (i) { if (i.id === state.src) { found = i; } });
    $("current-source").textContent = found ? found.label : "—";
    var buttons = document.querySelectorAll(".source-item");
    for (var k = 0; k < buttons.length; k++) {
      buttons[k].classList.remove("active");
    }
    if (found) {
      var all = $("source-list").querySelectorAll(".source-item");
      for (var j = 0; j < all.length; j++) {
        if (all[j].dataset.id === found.id) { all[j].classList.add("active"); }
      }
    }
  }

  function renderEmptyMain() {
    if ($("bigscreen") && !$("bigscreen").hidden) { closeBigScreen(); }
    $("kpis").innerHTML = "";
    ["chart-trend", "chart-donut", "chart-bars", "chart-map"].forEach(function (id) {
      $(id).innerHTML = '<div class="empty">暂无数据</div>';
    });
    $("map-card").hidden = true;
    $("map-meta").textContent = "";
    if ($("profit-hint")) { $("profit-hint").hidden = true; $("profit-hint").textContent = ""; }
    $("data-table").querySelector("thead").innerHTML = "";
    $("data-table").querySelector("tbody").innerHTML = "";
    $("table-count").textContent = "";
    $("page-info").textContent = "";
  }

  // ---------- 概览 ----------
  function queryString(extra) {
    var params = new URLSearchParams();
    params.set("src", state.src);
    if (state.start) { params.set("start", state.start); }
    if (state.end) { params.set("end", state.end); }
    if (state.date) { params.set("date", state.date); }
    if (state.amount) { params.set("amount", state.amount); }
    if (state.category) { params.set("category", state.category); }
    if (state.category2) { params.set("category2", state.category2); }
    if (extra) {
      Object.keys(extra).forEach(function (key) {
        var value = extra[key];
        if (value !== "" && value !== null && value !== undefined) { params.set(key, value); }
      });
    }
    return params.toString();
  }

  function loadOverview() {
    if (!state.src) { return Promise.resolve(); }
    var seq = ++state.reqSeq;
    return api("/api/overview?" + queryString()).then(function (data) {
      if (seq !== state.reqSeq) { return; }
      state.overview = data;
      fillFieldSelects(data);
      renderKpis(data);
      renderTrend(data);
      renderDonut(data);
      renderBars(data);
      renderProvince(data);
      renderProfitHint(data);
      if ($("bigscreen") && !$("bigscreen").hidden) { renderBigScreen(data); }
    }).catch(function (err) { toast("读取概览失败: " + err.message, true); });
  }

  function fillFieldSelects(data) {
    function fill(id, candidates, current) {
      var sel = $(id);
      var list = candidates || [];
      var keep = sel.value;
      sel.innerHTML = "";
      var auto = document.createElement("option");
      auto.value = "";
      auto.textContent = "自动识别" + (data.fields && data.fields[id.replace("f-", "")] ?
        " (" + data.fields[id.replace("f-", "")] + ")" : "");
      sel.appendChild(auto);
      list.forEach(function (name) {
        var opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        sel.appendChild(opt);
      });
      // 只有仍在候选列表里的值才会选中; 旧的非法选择(例如把数量当金额)自动回到"自动识别"
      var pick = "";
      if (current && list.indexOf(current) >= 0) { pick = current; }
      else if (keep && list.indexOf(keep) >= 0) { pick = keep; }
      sel.value = pick;
    }
    var cands = data.candidates || {};
    fill("f-date", cands.date, state.date);
    fill("f-amount", cands.amount, state.amount);
    fill("f-category", cands.category, state.category);
    if (state.date && (cands.date || []).indexOf(state.date) < 0) { state.date = ""; }
    if (state.amount && (cands.amount || []).indexOf(state.amount) < 0) { state.amount = ""; }
    if (state.category && (cands.category || []).indexOf(state.category) < 0) { state.category = ""; }
  }

  function kpiItems(data) {
    var kpis = data.kpis || {};
    var f = data.fields || {};
    if (isRateField(data)) {
      // 比率字段(利润率/毛利率): 不是求和, 是加权平均 Σ(比率×收入)/Σ收入
      return [
        { label: "记录数", value: fmtNum(kpis.rows), sub: f.date ? "按 " + f.date + " 过滤" : "全部记录" },
        { label: "平均" + f.amount, value: f.amount ? fmtPct(kpis.amount) : "—",
          sub: "加权平均 = Σ(" + f.amount + "×收入) ÷ Σ收入" },
        { label: "有效记录", value: fmtNum(kpis.valued), sub: "有" + f.amount + "数值的记录数" },
        { label: "分类数", value: fmtNum(kpis.categories), sub: f.category ? f.category : "未识别到分类列" },
        { label: "覆盖天数", value: fmtNum(kpis.days), sub: "有数据的日期数量" }
      ];
    }
    return [
      { label: "记录数", value: fmtNum(kpis.rows), sub: f.date ? "按 " + f.date + " 过滤" : "全部记录" },
      { label: "金额合计", value: f.amount ? fmtNum(kpis.amount, 2) : "—", sub: f.amount ? f.amount : "未识别到金额列" },
      { label: "单均金额", value: f.amount ? fmtNum(kpis.avg, 2) : "—", sub: "金额 ÷ 记录数" },
      { label: "分类数", value: fmtNum(kpis.categories), sub: f.category ? f.category : "未识别到分类列" },
      { label: "覆盖天数", value: fmtNum(kpis.days), sub: "有数据的日期数量" }
    ];
  }

  function fillKpiBox(box, data) {
    box.innerHTML = "";
    kpiItems(data).forEach(function (item) {
      var card = el("div", "kpi");
      card.appendChild(el("div", "k-label", item.label));
      card.appendChild(el("div", "k-value", item.value));
      card.appendChild(el("div", "k-sub", item.sub));
      box.appendChild(card);
    });
  }

  function renderKpis(data) {
    fillKpiBox($("kpis"), data);
    var f = data.fields || {};
    $("title-cat").textContent = f.category ? "分类占比 · " + f.category : "分类占比";
    $("title-cat2").textContent = f.category2
      ? (isRateField(data) ? f.amount + " · " + f.category2
        : (f.amount ? "金额贡献 · " : "数量贡献 · ") + f.category2)
      : "金额贡献";
  }

  // 成本/利润/利润率的数据来源提示: 没抓商品成本价或还有订单缺成本价时显示
  function renderProfitHint(data) {
    var box = $("profit-hint");
    if (!box) { return; }
    var p = data.profit || {};
    if (!p.reason) { box.hidden = true; box.textContent = ""; return; }
    if (!p.available) {
      box.textContent = "提示: " + (p.message || "成本/利润/利润率暂不可用, 请先抓取「商品成本价」。");
      box.hidden = false;
      return;
    }
    if (p.missing_cost_rows > 0) {
      box.textContent = "成本/利润/利润率已按「商品成本价」计算: 还有 " + fmtNum(p.missing_cost_rows) +
        " 行缺成本价, 成本/利润/利润率留空(不用 0 充数)。";
      box.hidden = false;
      return;
    }
    box.hidden = true;
    box.textContent = "";
  }

  // ---------- 图表 ----------
  // 生成趋势图 SVG(主界面与大屏共用; fs 控制字号, 大屏用更大的字号)
  function trendSvgHtml(data, w, h, fs) {
    var trend = data.trend || [];
    if (!trend.length) {
      return { html: '<div class="empty">没有可用的日期数据</div>', meta: "" };
    }
    var hasAmount = !!(data.fields && data.fields.amount);
    var rate = isRateField(data);
    function fmtAmount(v) { return rate ? fmtPct(v) : fmtNum(v, 2); }
    var maxCount = 1;
    var minAmount = 0, maxAmount = 0, hasValue = false;
    trend.forEach(function (row) {
      if (row.count > maxCount) { maxCount = row.count; }
      var v = row.amount;
      if (v !== null && v !== undefined && !isNaN(v)) {
        hasValue = true;
        if (v > maxAmount) { maxAmount = v; }
        if (v < minAmount) { minAmount = v; }
      }
    });
    if (!hasValue) { maxAmount = 1; }
    else if (maxAmount === minAmount) { maxAmount = minAmount + (rate ? 0.1 : 1); }
    var amountRange = (maxAmount - minAmount) || 1;

    var padL = Math.max(32, Math.round(fs * 4.2));
    var padR = hasAmount ? Math.max(36, Math.round(fs * 5.4)) : 12;
    var padT = Math.max(10, fs + 4), padB = Math.max(22, fs + 18);
    var innerW = w - padL - padR;
    var innerH = h - padT - padB;
    var n = trend.length;
    var slot = innerW / n;
    var barW = Math.max(2, Math.min(fs * 2.6, slot * 0.62));
    var labelY = Math.round(fs * 0.4);
    function amountValue(row) {
      var v = row.amount;
      return (v === null || v === undefined || isNaN(v)) ? 0 : v;
    }
    function amountY(row) {
      return padT + innerH * (maxAmount - amountValue(row)) / amountRange;
    }
    var parts = [];
    parts.push('<svg viewBox="0 0 ' + w + ' ' + h + '" preserveAspectRatio="xMidYMid meet">');
    for (var g = 0; g <= 4; g++) {
      var y = padT + innerH * g / 4;
      parts.push('<line x1="' + padL + '" y1="' + y + '" x2="' + (w - padR) + '" y2="' + y +
        '" stroke="#eef2f9" stroke-width="1"/>');
      parts.push('<text x="' + (padL - 7) + '" y="' + (y + labelY) +
        '" text-anchor="end" font-size="' + fs + '" fill="#8b95a7">' +
        fmtNum(Math.round(maxCount * (4 - g) / 4)) + '</text>');
      if (hasAmount) {
        var tick = hasValue ? (maxAmount - amountRange * g / 4) : 0;
        parts.push('<text x="' + (w - padR + 8) + '" y="' + (y + labelY) +
          '" font-size="' + fs + '" fill="#b48a3a">' + fmtAmount(tick) + '</text>');
      }
    }

    trend.forEach(function (row, i) {
      var x = padL + slot * i + (slot - barW) / 2;
      var barH = innerH * row.count / maxCount;
      parts.push('<rect x="' + x.toFixed(1) + '" y="' + (padT + innerH - barH).toFixed(1) +
        '" width="' + barW.toFixed(1) + '" height="' + barH.toFixed(1) +
        '" rx="' + Math.max(2, Math.round(fs * 0.3)) + '" fill="#2f6fed" opacity="0.82"><title>' + row.date + ": " +
        row.count + ' 条</title></rect>');
    });

    if (hasAmount) {
      var points = trend.map(function (row, i) {
        return (padL + slot * (i + 0.5)).toFixed(1) + "," + amountY(row).toFixed(1);
      }).join(" ");
      parts.push('<polyline points="' + points +
        '" fill="none" stroke="#e0a23c" stroke-width="2" stroke-linejoin="round"/>');
      trend.forEach(function (row, i) {
        var cx = padL + slot * (i + 0.5);
        var cy = amountY(row);
        var tip = (row.amount === null || row.amount === undefined || isNaN(row.amount))
          ? row.date + ": —" : row.date + ": " + fmtAmount(row.amount);
        parts.push('<circle cx="' + cx.toFixed(1) + '" cy="' + cy.toFixed(1) +
          '" r="2.6" fill="#fff" stroke="#e0a23c" stroke-width="1.6"><title>' +
          tip + '</title></circle>');
      });
    }

    var step = Math.ceil(n / 8);
    trend.forEach(function (row, i) {
      if (i % step !== 0 && i !== n - 1) { return; }
      var x = padL + slot * (i + 0.5);
      parts.push('<text x="' + x.toFixed(1) + '" y="' + (h - Math.max(6, Math.round(fs * 0.8))) +
        '" text-anchor="middle" font-size="' + fs + '" fill="#8b95a7">' +
        row.date.slice(5) + '</text>');
    });
    parts.push('</svg>');
    return {
      html: parts.join(""),
      meta: "共 " + n + " 天 · 柱=记录数" + (hasAmount ? " · 线=" + (rate ? data.fields.amount : "金额") : "")
    };
  }

  function renderTrend(data) {
    var box = $("chart-trend");
    var res = trendSvgHtml(data, Math.max(420, box.clientWidth || 760), 236, 10);
    box.innerHTML = res.html;
    $("trend-meta").textContent = res.meta;
  }

  function drawDonut(box, data) {
    box.innerHTML = "";
    var rows = data.category || [];
    if (!rows.length) {
      box.appendChild(el("div", "empty", "没有分类字段"));
      return;
    }
    var total = rows.reduce(function (sum, r) { return sum + r.count; }, 0) || 1;
    var size = 180, r = 66, c = 2 * Math.PI * r, offset = 0;
    var parts = [];
    parts.push('<svg viewBox="0 0 ' + size + ' ' + size + '">');
    parts.push('<g transform="rotate(-90 ' + size / 2 + ' ' + size / 2 + ')">');
    parts.push('<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r +
      '" fill="none" stroke="#eef2f9" stroke-width="18"/>');
    rows.forEach(function (row, i) {
      var len = c * row.count / total;
      var color = COLORS[i % COLORS.length];
      parts.push('<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r +
        '" fill="none" stroke="' + color + '" stroke-width="18" stroke-dasharray="' +
        Math.max(0, len - 1.5).toFixed(2) + ' ' + (c - len + 1.5).toFixed(2) +
        '" stroke-dashoffset="' + (-offset).toFixed(2) + '"><title>' + row.name +
        ": " + row.count + " 条 (" + (row.count / total * 100).toFixed(1) + '%)</title></circle>');
      offset += len;
    });
    parts.push('</g>');
    parts.push('<text x="' + size / 2 + '" y="' + (size / 2 - 1) +
      '" text-anchor="middle" font-size="20" font-weight="700" fill="#1b2437">' +
      fmtNum(total) + '</text>');
    parts.push('<text x="' + size / 2 + '" y="' + (size / 2 + 17) +
      '" text-anchor="middle" font-size="11" fill="#8b95a7">记录数</text>');
    parts.push('</svg>');
    box.innerHTML = parts.join("");

    var legend = el("div", "legend");
    rows.slice(0, 8).forEach(function (row, i) {
      var line = el("div", "legend-row");
      var dot = el("span", "legend-dot");
      dot.style.background = COLORS[i % COLORS.length];
      line.appendChild(dot);
      line.appendChild(el("span", "bar-name", row.name));
      line.appendChild(el("span", "v", fmtNum(row.count) + " · " +
        (row.count / total * 100).toFixed(1) + "%"));
      legend.appendChild(line);
    });
    box.appendChild(legend);
  }

  function renderDonut(data) {
    drawDonut($("chart-donut"), data);
  }

  function drawBars(box, data) {
    box.innerHTML = "";
    var rows = data.category2 || [];
    if (!rows.length) {
      box.appendChild(el("div", "empty", "没有第二分类字段"));
      return;
    }
    var useAmount = !!(data.fields && data.fields.amount);
    var rate = useAmount && isRateField(data);
    var maxValue = 0;
    rows.forEach(function (row) {
      var value = useAmount ? (row.amount === null || row.amount === undefined ? 0 : row.amount) : row.count;
      if (value > maxValue) { maxValue = value; }
    });
    if (maxValue <= 0) { maxValue = 1; }
    function shown(row) {
      if (!useAmount) { return fmtNum(row.count); }
      return rate ? fmtPct(row.amount) : fmtNum(row.amount, 2);
    }
    var wrap = el("div", "bars");
    rows.forEach(function (row) {
      var value = useAmount ? (row.amount === null || row.amount === undefined ? 0 : row.amount) : row.count;
      var item = el("div", "bar-row");
      item.appendChild(el("div", "bar-name", row.name));
      var track = el("div", "bar-track");
      var fill = el("div", "bar-fill");
      fill.style.width = Math.max(2, Math.max(0, value) / maxValue * 100).toFixed(1) + "%";
      track.appendChild(fill);
      track.title = row.name + ": " + (useAmount ? shown(row) : fmtNum(value) + " 条");
      item.appendChild(track);
      item.appendChild(el("div", "bar-value", shown(row)));
      wrap.appendChild(item);
    });
    box.appendChild(wrap);
  }

  function renderBars(data) {
    drawBars($("chart-bars"), data);
  }

  // ---------- 收货地分布(地图 / 饼图) ----------
  var MAP_RAMP = ["#bfdbfe", "#93c5fd", "#60a5fa", "#3b82f6", "#1d4ed8"];
  var MAP_EMPTY = "#e5eaf3";

  function escHtml(text) {
    return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function provinceColor(count, maxCount) {
    if (!count || !maxCount) { return MAP_EMPTY; }
    var ratio = Math.min(1, count / maxCount);
    var level = Math.min(4, Math.floor(Math.sqrt(ratio) * 4.999));
    return MAP_RAMP[level];
  }

  function setMapMode(mode) {
    state.mapMode = mode === "pie" ? "pie" : "map";
    ["map-mode", "bs-map-mode"].forEach(function (id) {
      var seg = $(id);
      if (!seg) { return; }
      var buttons = seg.querySelectorAll("button[data-mode]");
      for (var i = 0; i < buttons.length; i++) {
        buttons[i].classList.toggle("active", buttons[i].getAttribute("data-mode") === state.mapMode);
      }
    });
    if (state.overview) {
      renderProvince(state.overview);
      if ($("bigscreen") && !$("bigscreen").hidden) { renderBigProvince(state.overview); }
    }
  }

  // 把收货省份统计整理成结构, 主界面和大屏共用; 没有省份列/没有数据时返回 null
  function provinceData(data) {
    var prov = data.province || {};
    var items = prov.items || [];
    var col = prov.column;
    if (!col || !items.length) { return null; }
    var total = prov.total || 0;
    var blank = prov.blank || 0;
    var map = (window.CHINA_MAP && window.CHINA_MAP.provinces) ? window.CHINA_MAP : null;
    var known = {};
    var knownItems = [];
    items.forEach(function (item) {
      if (map && item.known && Object.prototype.hasOwnProperty.call(map.provinces, item.name)) {
        known[item.name] = item;
        knownItems.push(item);
      }
    });
    var knownCount = knownItems.reduce(function (s, it) { return s + it.count; }, 0);
    var counted = items.reduce(function (s, it) { return s + it.count; }, 0);
    var unknownCount = counted - knownCount;
    var text = "共 " + fmtNum(total) + " 条订单 · 覆盖 " + knownItems.length + " 个省/区/市";
    if (unknownCount > 0) { text += " · 未识别 " + fmtNum(unknownCount) + " 条"; }
    if (blank > 0) { text += " · 无省份信息 " + fmtNum(blank) + " 条未计入"; }
    return {
      col: col, items: items, total: total, blank: blank, map: map,
      known: known, knownItems: knownItems, knownCount: knownCount,
      counted: counted, unknownCount: unknownCount, text: text
    };
  }

  function renderProvince(data) {
    var card = $("map-card");
    var box = $("chart-map");
    var meta = $("map-meta");
    if (!card || !box) { return; }
    var info = provinceData(data);
    if (!info) {
      // 这类数据没有收货省份列(例如成本表/销售日报), 或一行省份都没有, 不展示这张卡片
      card.hidden = true;
      box.innerHTML = "";
      if (meta) { meta.textContent = ""; }
      return;
    }
    card.hidden = false;
    $("title-map").textContent = "收货地分布 · 按" + info.col;
    if (meta) { meta.textContent = info.text; }
    if (state.mapMode === "pie") { renderProvincePie(box, info.items, info.counted); return; }
    if (!info.map) {
      box.innerHTML = "";
      box.appendChild(el("div", "empty", "地图数据未加载(china-map.js), 可切换到饼图查看"));
      return;
    }
    renderProvinceMap(box, info.map, info.items, info.known, info.counted);
  }

  function renderBigProvince(data) {
    var card = $("bs-map-card");
    var box = $("bs-map");
    var overlay = $("bigscreen");
    if (!card || !box || !overlay) { return; }
    var info = provinceData(data);
    if (!info) {
      card.hidden = true;
      overlay.classList.add("no-map");
      box.innerHTML = "";
      $("bs-map-meta").textContent = "";
      return;
    }
    card.hidden = false;
    overlay.classList.remove("no-map");
    $("bs-map-title").textContent = "收货地分布 · 按" + info.col;
    $("bs-map-meta").textContent = info.text;
    if (state.mapMode === "pie") { renderProvincePie(box, info.items, info.counted); return; }
    if (!info.map) {
      box.innerHTML = "";
      box.appendChild(el("div", "empty", "地图数据未加载(china-map.js), 可切换到饼图查看"));
      return;
    }
    renderProvinceMap(box, info.map, info.items, info.known, info.counted);
  }

  function renderProvinceMap(box, map, items, known, total) {
    box.innerHTML = "";
    var maxCount = 1;
    items.forEach(function (item) { if (item.count > maxCount) { maxCount = item.count; } });

    var parts = ['<svg viewBox="' + map.viewBox +
      '" preserveAspectRatio="xMidYMid meet" role="img" aria-label="各省订单数量分布地图">'];
    Object.keys(map.provinces).forEach(function (name) {
      var item = known[name];
      var count = item ? item.count : 0;
      var title = name + ": " + (item ? fmtNum(count) + " 条" : "无订单");
      if (item && total) { title += " (" + (count / total * 100).toFixed(1) + "%)"; }
      parts.push('<path d="' + map.provinces[name] + '" fill="' + provinceColor(count, maxCount) +
        '"><title>' + escHtml(title) + '</title></path>');
    });
    parts.push('</svg>');

    var wrap = el("div", "map-layout");
    var svgWrap = el("div", "map-svg");
    svgWrap.innerHTML = parts.join("");
    wrap.appendChild(svgWrap);

    var legend = el("div", "map-legend");
    legend.appendChild(el("div", "map-legend-title", "订单数量最多的省份(悬停地图省份查看数量与占比)"));
    items.slice(0, 12).forEach(function (item) {
      var line = el("div", "legend-row");
      var dot = el("span", "legend-dot");
      dot.style.background = known[item.name] ? provinceColor(item.count, maxCount) : "#cbd5e1";
      dot.style.border = "1px solid rgba(20, 30, 60, .12)";
      line.appendChild(dot);
      line.appendChild(el("span", "bar-name", item.name));
      line.appendChild(el("span", "v", fmtNum(item.count) + " · " +
        (total ? (item.count / total * 100).toFixed(1) : "0.0") + "%"));
      legend.appendChild(line);
    });
    if (items.length > 12) {
      legend.appendChild(el("div", "map-legend-title", "… 其余 " + (items.length - 12) + " 项可在饼图里查看"));
    }
    var scale = el("div", "map-scale");
    scale.appendChild(el("span", "", "少"));
    MAP_RAMP.forEach(function (color) {
      var chip = el("i");
      chip.style.background = color;
      scale.appendChild(chip);
    });
    scale.appendChild(el("span", "", "多  颜色越深, 订单越多"));
    legend.appendChild(scale);
    wrap.appendChild(legend);
    box.appendChild(wrap);
  }

  function renderProvincePie(box, items, total) {
    box.innerHTML = "";
    // 只画前 9 个省份, 其余合并为"其他"
    var top = items.slice(0, 9).map(function (i) { return { name: i.name, count: i.count }; });
    var rest = items.slice(9);
    if (rest.length) {
      top.push({ name: "其他(" + rest.length + " 项)",
        count: rest.reduce(function (s, i) { return s + i.count; }, 0) });
    }
    var sum = top.reduce(function (s, i) { return s + i.count; }, 0) || 1;
    var size = 200, r = 74, c = 2 * Math.PI * r, offset = 0;
    var parts = [];
    parts.push('<svg viewBox="0 0 ' + size + ' ' + size + '" role="img" aria-label="各省订单数量占比饼图">');
    parts.push('<g transform="rotate(-90 ' + size / 2 + ' ' + size / 2 + ')">');
    parts.push('<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r +
      '" fill="none" stroke="#eef2f9" stroke-width="20"/>');
    top.forEach(function (row, i) {
      var len = c * row.count / sum;
      var color = COLORS[i % COLORS.length];
      parts.push('<circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r +
        '" fill="none" stroke="' + color + '" stroke-width="20" stroke-dasharray="' +
        Math.max(0, len - 1.5).toFixed(2) + ' ' + (c - len + 1.5).toFixed(2) +
        '" stroke-dashoffset="' + (-offset).toFixed(2) + '"><title>' + escHtml(row.name) +
        ": " + row.count + " 条 (" + (row.count / sum * 100).toFixed(1) + '%&#37;)</title></circle>');
      offset += len;
    });
    parts.push('</g>');
    parts.push('<text x="' + size / 2 + '" y="' + (size / 2 - 1) +
      '" text-anchor="middle" font-size="20" font-weight="700" fill="#1b2437">' +
      fmtNum(sum) + '</text>');
    parts.push('<text x="' + size / 2 + '" y="' + (size / 2 + 17) +
      '" text-anchor="middle" font-size="11" fill="#8b95a7">订单数</text>');
    parts.push('</svg>');

    var wrap = el("div", "pie-layout");
    var svgWrap = el("div", "pie-svg");
    svgWrap.innerHTML = parts.join("");
    wrap.appendChild(svgWrap);

    var legend = el("div", "legend");
    top.forEach(function (row, i) {
      var line = el("div", "legend-row");
      var dot = el("span", "legend-dot");
      dot.style.background = COLORS[i % COLORS.length];
      line.appendChild(dot);
      line.appendChild(el("span", "bar-name", row.name));
      line.appendChild(el("span", "v", fmtNum(row.count) + " · " + (row.count / sum * 100).toFixed(1) + "%"));
      legend.appendChild(line);
    });
    wrap.appendChild(legend);
    box.appendChild(wrap);
  }

  // ---------- 大屏展示 ----------
  var BS_W = 1920, BS_H = 1080;

  function formatFilterLabel() {
    var found = null;
    (state.sources || []).forEach(function (item) { if (item.id === state.src) { found = item; } });
    var parts = [];
    if (found) { parts.push("数据源: " + found.label); }
    if (state.start || state.end) {
      parts.push("日期: " + (state.start || "最早") + " ~ " + (state.end || "最新"));
    }
    if (state.date) { parts.push("指定日期: " + state.date); }
    return parts.join("  ·  ");
  }

  function updateBsClock() {
    var node = $("bs-clock");
    if (!node) { return; }
    var now = new Date();
    node.textContent = now.toLocaleString("zh-CN", { hour12: false });
  }

  // 1920x1080 设计稿按窗口大小等比缩放并居中, 适配任意分辨率(含超宽/竖屏/高分屏)
  function fitBigScreen() {
    var stage = $("bs-stage");
    if (!stage) { return; }
    var vw = window.innerWidth || BS_W;
    var vh = window.innerHeight || BS_H;
    var scale = Math.min(vw / BS_W, vh / BS_H);
    var left = Math.round((vw - BS_W * scale) / 2);
    var top = Math.round((vh - BS_H * scale) / 2);
    stage.style.transform = "translate(" + left + "px," + top + "px) scale(" + scale + ")";
  }

  function renderBigScreen(data) {
    if (!data) { return; }
    var f = data.fields || {};
    $("bs-sub").textContent = formatFilterLabel();
    fillKpiBox($("bs-kpis"), data);
    var trendRes = trendSvgHtml(data, 1780, 300, 15);
    $("bs-trend").innerHTML = trendRes.html;
    $("bs-trend-meta").textContent = trendRes.meta;
    $("bs-cat-title").textContent = f.category ? "分类占比 · " + f.category : "分类占比";
    $("bs-bars-title").textContent = f.category2
      ? (f.amount ? "金额贡献 · " : "数量贡献 · ") + f.category2
      : "金额贡献";
    drawDonut($("bs-donut"), data);
    drawBars($("bs-bars"), data);
    renderBigProvince(data);
    fitBigScreen();
  }

  function openBigScreen() {
    if (!state.overview) { toast("还没有可展示的数据", true); return; }
    var overlay = $("bigscreen");
    if (!overlay) { return; }
    overlay.hidden = false;
    document.body.classList.add("bs-open");
    renderBigScreen(state.overview);
    updateBsClock();
    if (state.bsTimer) { clearInterval(state.bsTimer); }
    state.bsTimer = setInterval(updateBsClock, 1000);
    fitBigScreen();
    var req = overlay.requestFullscreen || overlay.webkitRequestFullscreen;
    if (req) {
      try {
        var maybe = req.call(overlay);
        if (maybe && typeof maybe.catch === "function") { maybe.catch(function () {}); }
      } catch (err) { /* 浏览器不支持或拒绝全屏时仍以覆盖层展示 */ }
    }
  }

  function closeBigScreen() {
    var overlay = $("bigscreen");
    if (!overlay || overlay.hidden) { return; }
    overlay.hidden = true;
    document.body.classList.remove("bs-open");
    if (state.bsTimer) { clearInterval(state.bsTimer); state.bsTimer = null; }
    state.bsFull = false;
    try {
      if (document.fullscreenElement || document.webkitFullscreenElement) {
        var exit = document.exitFullscreen || document.webkitExitFullscreen;
        if (exit) {
          var maybe = exit.call(document);
          if (maybe && typeof maybe.catch === "function") { maybe.catch(function () {}); }
        }
      }
    } catch (err) { /* ignore */ }
  }

  function onFullscreenChange() {
    var overlay = $("bigscreen");
    if (!overlay) { return; }
    var active = document.fullscreenElement || document.webkitFullscreenElement;
    if (active === overlay) { state.bsFull = true; return; }
    if (!active && state.bsFull) {
      // 用户按 Esc / 浏览器自带方式退出全屏时, 一并关闭大屏
      state.bsFull = false;
      if (!overlay.hidden) { closeBigScreen(); }
    }
  }

  // ---------- 明细表 ----------
  function loadRows() {
    if (!state.src) { return Promise.resolve(); }
    var extra = {
      page: state.page,
      page_size: state.pageSize,
      q: state.q,
      sort: state.sort,
      dir: state.dir
    };
    return api("/api/rows?" + queryString(extra)).then(function (data) {
      renderTable(data);
    }).catch(function (err) { toast("读取明细失败: " + err.message, true); });
  }

  function renderTable(data) {
    var table = $("data-table");
    var thead = table.querySelector("thead");
    var tbody = table.querySelector("tbody");
    thead.innerHTML = "";
    tbody.innerHTML = "";
    $("table-count").textContent = " (" + fmtNum(data.total) + " 条)";

    if (!data.rows.length) {
      var tr = document.createElement("tr");
      var td = document.createElement("td");
      td.colSpan = Math.max(1, data.columns.length);
      td.className = "empty";
      td.textContent = data.total ? "当前页没有数据" : "没有匹配的数据";
      tr.appendChild(td);
      tbody.appendChild(tr);
    }

    var headRow = document.createElement("tr");
    data.columns.forEach(function (name) {
      var th = el("th", "", name);
      if (state.sort === name) {
        th.appendChild(el("span", "arrow", state.dir === "asc" ? "▲" : "▼"));
      }
      th.addEventListener("click", function () {
        if (state.sort === name) {
          state.dir = state.dir === "asc" ? "desc" : "asc";
        } else {
          state.sort = name;
          state.dir = "desc";
        }
        state.page = 1;
        loadRows();
      });
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);

    data.rows.forEach(function (row) {
      var tr = document.createElement("tr");
      data.columns.forEach(function (name) {
        var raw = row[name];
        var text = (raw === null || raw === undefined) ? "" : String(raw);
        var td = el("td", isNumericText(text) ? "num" : "", text);
        td.title = text;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });

    $("page-info").textContent = "第 " + data.page + " / " + data.pages + " 页";
    $("prev").disabled = data.page <= 1;
    $("next").disabled = data.page >= data.pages;
  }

  // ---------- 打开数据源路径 / 数据目录 ----------
  function openSourcePath(src, ev) {
    if (ev) { ev.preventDefault(); ev.stopPropagation(); }
    api("/api/open-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ src: src })
    }).then(function (res) {
      toast("已在资源管理器中打开: " + res.path);
    }).catch(function (err) {
      toast("打开路径失败: " + err.message, true);
    });
  }

  function openDataDir(path) {
    api("/api/open-dir", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: path })
    }).then(function (res) {
      toast("已打开目录: " + res.dir);
    }).catch(function (err) {
      toast("打开目录失败: " + err.message, true);
    });
  }

  // ---------- 抓取前自检 ----------
  var PREFLIGHT_STATUS = { ok: "通过", warn: "提醒", fail: "失败", skipped: "跳过" };

  function preflightPayload() {
    return {
      engine: $("scrape-engine").value,
      dataset: $("scrape-dataset").value,
      days: parseInt($("scrape-days").value, 10) || 7,
      max_pages: parseInt($("scrape-pages").value, 10) || 200
    };
  }

  function hidePreflight() {
    $("preflight-box").hidden = true;
    $("preflight-summary").textContent = "";
    $("preflight-list").innerHTML = "";
  }

  function setPreflightBadge(text, cls) {
    var badge = $("preflight-badge");
    badge.textContent = text;
    badge.className = "badge" + (cls ? " " + cls : "");
  }

  function renderPreflight(res) {
    $("preflight-box").hidden = false;
    var sum = $("preflight-summary");
    sum.textContent = (res.ok ? "✓ " : "✗ ") + res.summary +
      (res.elapsed != null ? " · 用时 " + res.elapsed + " 秒" : "");
    sum.className = "hint preflight-summary " + (res.ok ? "ok" : "bad");
    setPreflightBadge(res.ok ? "通过" : "未通过", res.ok ? "ok" : "bad");
    var list = $("preflight-list");
    list.innerHTML = "";
    (res.checks || []).forEach(function (c) {
      var li = el("li", "preflight-item " + (c.status || "skipped"));
      li.appendChild(el("span", "pf-dot", ""));
      li.appendChild(el("span", "pf-name", c.name || c.id || ""));
      li.appendChild(el("span", "pf-detail", c.detail || ""));
      li.title = (PREFLIGHT_STATUS[c.status] || c.status || "") + " · " + (c.detail || "");
      list.appendChild(li);
    });
  }

  function runPreflight(payload) {
    $("preflight-box").hidden = false;
    setPreflightBadge("自检中…", "");
    var sum = $("preflight-summary");
    sum.textContent = "正在抓取前自检(网页版会用无头浏览器只读实测一次接口, 通常几秒到二十秒)…";
    sum.className = "hint preflight-summary";
    $("preflight-list").innerHTML = "";
    return api("/api/scrape/preflight", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (res) {
      renderPreflight(res);
      return res;
    }).catch(function (err) {
      setPreflightBadge("出错", "bad");
      sum.textContent = "自检请求失败: " + err.message;
      sum.className = "hint preflight-summary bad";
      throw err;
    });
  }

  function preflightClick() {
    var engine = currentEngine();
    if (!engine) { return; }
    var payload = preflightPayload();
    if (!payload.dataset) { toast("请先选择数据集", true); return; }
    var btn = $("preflight-run");
    btn.disabled = true;
    btn.textContent = "自检中…";
    runPreflight(payload).then(function (res) {
      toast(res.ok ? "自检通过" : res.summary, !res.ok);
    }).catch(function (err) {
      toast("自检失败: " + err.message, true);
    }).then(function () {
      btn.disabled = false;
      btn.textContent = "抓取前自检";
    });
  }

  // ---------- 抓取 ----------
  function loadOptions() {
    return api("/api/scrape/options").then(function (data) {
      state.options = data;
      var sel = $("scrape-engine");
      var prev = sel.value;
      sel.innerHTML = "";
      data.engines.forEach(function (engine) {
        var opt = document.createElement("option");
        opt.value = engine.id;
        opt.textContent = engine.name + (engine.state ? " · " + engine.state : (engine.ready ? "" : " · 未就绪"));
        sel.appendChild(opt);
      });
      var readyOne = data.engines.filter(function (e) { return e.ready; })[0];
      sel.value = data.engines.some(function (e) { return e.id === prev; })
        ? prev : (readyOne ? readyOne.id : data.engines[0].id);
      onEngineChange();
      var defaults = data.defaults || {};
      if (defaults.days) { $("scrape-days").value = defaults.days; }
      if (defaults.max_pages) { $("scrape-pages").value = defaults.max_pages; }
    }).catch(function (err) { toast("读取抓取配置失败: " + err.message, true); });
  }

  function currentEngine() {
    if (!state.options) { return null; }
    var id = $("scrape-engine").value;
    var found = null;
    state.options.engines.forEach(function (e) { if (e.id === id) { found = e; } });
    return found;
  }

  function onEngineChange() {
    var engine = currentEngine();
    var dataset = $("scrape-dataset");
    var prevDataset = dataset.value;
    dataset.innerHTML = "";
    if (!engine) { return; }
    var hasPrev = false;
    (engine.datasets || []).forEach(function (item) {
      var opt = document.createElement("option");
      opt.value = item.id;
      opt.textContent = item.id.charAt(0) === "@"
        ? item.label : (item.label + (item.id !== item.label ? " (" + item.id + ")" : ""));
      dataset.appendChild(opt);
      if (item.id === prevDataset) { hasPrev = true; }
    });
    if (hasPrev) { dataset.value = prevDataset; }
    var hint = $("engine-hint");
    hint.textContent = engine.hint + " · " + engine.ready_hint;
    hint.style.color = engine.ready ? "" : "#d97706";
    $("scrape-inc-wrap").hidden = !engine.supports_incremental;
    $("scrape-start").disabled = !engine.ready || !(engine.datasets || []).length;
    var isWeb = engine.id === "web";
    $("web-login").hidden = !isWeb;
    hidePreflight();
    if (isWeb) { loadLoginStatus(); loadRecordStatus(); }
  }

  function startScrape() {
    var engine = currentEngine();
    if (!engine) { return; }
    var dataset = $("scrape-dataset").value;
    if (!dataset) { toast("请先选择数据集", true); return; }
    if (!engine.ready) { toast(engine.ready_hint, true); return; }
    var payload = preflightPayload();
    payload.engine = engine.id;
    payload.dataset = dataset;
    var startBtn = $("scrape-start");
    startBtn.disabled = true;
    startBtn.textContent = "自检中…";
    // 先自检(环境/登录态/数据集/接口实测), 通过才真正开始抓取, 避免白等一轮才发现失败
    runPreflight(payload).then(function (res) {
      if (!res.ok) {
        startBtn.disabled = false;
        startBtn.textContent = "开始抓取";
        toast("未开始抓取 — " + res.summary, true);
        return;
      }
      startBtn.textContent = "开始抓取…";
      return api("/api/scrape", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload)
      }).then(function (data) {
        attachJob(data.job);
        toast("自检通过, 抓取已开始");
      });
    }).catch(function (err) {
      startBtn.disabled = false;
      startBtn.textContent = "开始抓取";
      toast("启动抓取失败: " + err.message, true);
    });
  }

  function attachJob(job) {
    if (!job) { return; }
    state.jobId = job.id;
    $("job-box").hidden = false;
    renderJob(job);
    if (job.status === "running") { schedulePoll(); }
  }

  function renderJob(job) {
    var badge = $("job-status");
    badge.className = "badge" + (job.status === "ok" ? " ok" : (job.status === "failed" || job.status === "cancelled") ? " bad" : "");
    badge.textContent = { running: "运行中", ok: "完成", failed: "失败", cancelled: "已取消" }[job.status] || job.status;
    var log = $("job-log");
    log.textContent = (job.log || []).join("\n");
    log.scrollTop = log.scrollHeight;
    $("job-cancel").hidden = job.status !== "running";
    if (job.status === "running") {
      $("scrape-start").disabled = true;
      $("scrape-start").textContent = "抓取中…";
    } else {
      $("scrape-start").disabled = false;
      $("scrape-start").textContent = "再抓一次";
    }
  }

  function schedulePoll() {
    clearTimeout(state.jobTimer);
    state.jobTimer = setTimeout(pollJob, 700);
  }

  function pollJob() {
    if (!state.jobId) { return; }
    api("/api/jobs/" + state.jobId).then(function (job) {
      renderJob(job);
      if (job.status === "running") {
        schedulePoll();
      } else {
        if (job.status === "ok") {
          toast("抓取完成, 正在刷新数据源");
          loadSources(true).then(function () {
            return loadOverview();
          }).then(loadRows);
        } else if (job.status === "failed") {
          toast("抓取失败, 看看日志里的错误信息", true);
        }
      }
    }).catch(function (err) {
      toast("查询任务失败: " + err.message, true);
      $("scrape-start").disabled = false;
    });
  }

  function cancelJob() {
    if (!state.jobId) { return; }
    api("/api/jobs/" + state.jobId + "/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (data) {
      renderJob(data.job);
      toast("已请求取消");
    }).catch(function (err) { toast("取消失败: " + err.message, true); });
  }

  // ---------- 网页版: 聚水潭官方登录 ----------
  var LOGIN_MODE_TEXT = { password: "账号密码", qr: "扫码", sms: "短信验证码", manual: "手动" };
  var LOGIN_MODE_HINT = {
    password: "填好账号密码点「打开登录窗口」, 脚本会在弹出的浏览器窗口里自动填表并提交; 需要短信验证码/滑块时在窗口里补完。",
    qr: "点「打开登录窗口」, 用微信或钉钉扫弹出的浏览器窗口里的二维码, 扫码成功会自动检测并保存登录态。",
    sms: "点「打开登录窗口」, 在窗口里填手机号/账号, 收到短信验证码后登录。",
    manual: "点「打开登录窗口」后自己操作(账号密码、扫码都行), 登录进 ERP 后点「我已登录完成」。"
  };

  function loadLoginStatus() {
    return api("/api/web/status").then(function (st) {
      state.webLogin = st;
      renderLogin(st);
      return st;
    }).catch(function (err) { return null; });
  }

  function renderLogin(st) {
    if (!st) { return; }
    var badge = $("login-badge");
    badge.textContent = st.running ? "正在登录…" : (st.logged_in ? "已登录" : "未登录");
    badge.className = "badge" + (st.running ? "" : (st.logged_in ? " ok" : " bad"));

    var detail = $("login-detail");
    if (st.running) {
      detail.textContent = "浏览器窗口已打开(" + (LOGIN_MODE_TEXT[st.mode] || "官方") +
        "): 在窗口里完成登录后会自动保存登录态; 拿不准就点「我已登录完成」。";
    } else if (st.logged_in) {
      detail.textContent = "已保存 " + st.cookies + " 个 Cookie, 保存于 " + st.saved_at +
        "(" + st.age_days + " 天前)。过期就重新登录一次。";
    } else {
      detail.textContent = LOGIN_MODE_HINT[$("login-mode").value] || "登录态只保存在本机。";
    }
    $("login-actions").hidden = !st.running;
    $("login-start").disabled = false;
    $("login-start").textContent = st.running ? "登录窗口已打开"
      : (st.logged_in ? "重新登录" : "打开登录窗口");
    var log = $("login-log");
    var lines = st.log || [];
    // 只在正在登录、或上次登录失败时展示日志; 否则把上一次的旧日志藏起来, 免得看着像刚失败
    log.hidden = !lines.length || !(st.running || st.status === "failed");
    log.textContent = lines.join("\n");
    log.scrollTop = log.scrollHeight;

    clearTimeout(state.loginTimer);
    if (st.running) { state.loginTimer = setTimeout(pollLogin, 1200); }
  }

  function pollLogin() {
    loadLoginStatus().then(function (st) {
      if (!st || st.running) { return; }
      if (st.status === "ok") {
        toast("登录成功, 登录态已保存");
        loadOptions();
      } else if (st.status === "failed") {
        toast("登录没成功, 看看下面的日志", true);
      } else if (st.status === "cancelled") {
        toast("已取消登录");
      }
    });
  }

  function onLoginModeChange() {
    var mode = $("login-mode").value;
    $("login-cred").hidden = mode !== "password";
    var st = state.webLogin;
    if (!st || (!st.running && !st.logged_in)) {
      $("login-detail").textContent = LOGIN_MODE_HINT[mode] || "登录态只保存在本机。";
    }
  }

  function startLogin() {
    if (state.webLogin && state.webLogin.running) { return; }
    var mode = $("login-mode").value;
    var payload = { mode: mode, timeout: parseInt($("login-timeout").value, 10) || 300 };
    if (mode === "password") {
      payload.user = $("login-user").value.trim();
      payload.password = $("login-pass").value;
      if (!payload.user || !payload.password) { toast("请先填写账号和密码", true); return; }
    }
    $("login-start").disabled = true;
    api("/api/web/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (data) {
      $("login-pass").value = "";
      state.webLogin = data.login;
      renderLogin(data.login);
    }).catch(function (err) {
      $("login-start").disabled = false;
      toast("启动登录窗口失败: " + err.message, true);
    });
  }

  function confirmLogin() {
    api("/api/web/login/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (data) {
      renderLogin(data.login);
      toast("已通知脚本保存登录态");
    }).catch(function (err) { toast("确认失败: " + err.message, true); });
  }

  function cancelLogin() {
    api("/api/web/login/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (data) {
      renderLogin(data.login);
      toast("已请求取消登录");
    }).catch(function (err) { toast("取消失败: " + err.message, true); });
  }

  // ---------- 网页版: 录制列表 ----------
  function loadRecordStatus() {
    return api("/api/web/record").then(function (st) {
      state.webRecord = st;
      renderRecord(st);
      return st;
    }).catch(function (err) { return null; });
  }

  function renderRecord(st) {
    if (!st) { return; }
    var badge = $("record-badge");
    var names = (st.profiles || []).map(function (p) { return p.id; });
    var labels = { running: "录制中…", ok: "已保存", failed: "失败", cancelled: "已取消" };
    if (st.running || st.status === "failed" || st.status === "cancelled") {
      badge.hidden = false;
      badge.textContent = labels[st.status] || st.status;
      badge.className = "badge" + (st.running ? "" : " bad");
    } else {
      badge.hidden = true;
    }

    var detail = $("record-detail");
    if (st.running) {
      detail.textContent = "录制窗口已打开: 在弹出的浏览器窗口里登录(如果还没登录)并点开要抓的列表, 翻一页确认能翻页, 然后回来点「完成录制」。";
    } else if (names.length) {
      detail.textContent = "已录制 " + names.length + " 个列表: " + names.slice(0, 4).join(", ") +
        (names.length > 4 ? " 等" : "") + "。换列表就再录一次, 名字不同即可。";
    } else {
      detail.textContent = "还没有录制数据集: 点「打开录制窗口」, 在弹出的浏览器里点开要抓的列表, 再点「完成录制」。";
    }
    $("record-actions").hidden = !st.running;
    $("record-start").disabled = false;
    $("record-start").textContent = st.running ? "录制窗口已打开" : "打开录制窗口";

    var log = $("record-log");
    var lines = st.log || [];
    log.hidden = !lines.length || !(st.running || st.status === "failed");
    log.textContent = lines.join("\n");
    log.scrollTop = log.scrollHeight;

    clearTimeout(state.recordTimer);
    if (st.running) { state.recordTimer = setTimeout(pollRecord, 1200); }
  }

  function pollRecord() {
    loadRecordStatus().then(function (st) {
      if (!st || st.running) { return; }
      if (st.status === "ok") {
        toast("录制完成: " + (st.name || "") + ", 数据集已刷新");
        loadOptions();
      } else if (st.status === "failed") {
        toast("录制失败, 看看下面的日志", true);
      } else if (st.status === "cancelled") {
        toast("已取消录制");
      }
    });
  }

  function startRecord() {
    if (state.webRecord && state.webRecord.running) { return; }
    var name = $("record-name").value.trim();
    if (!name) { toast("给要录制的列表起个名字", true); return; }
    var payload = { name: name, start_url: $("record-start-url").value.trim() };
    $("record-start").disabled = true;
    api("/api/web/record", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (data) {
      state.webRecord = data.record;
      renderRecord(data.record);
    }).catch(function (err) {
      $("record-start").disabled = false;
      toast("启动录制窗口失败: " + err.message, true);
    });
  }

  function confirmRecord() {
    api("/api/web/record/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (data) {
      renderRecord(data.record);
      toast("已通知脚本保存录制结果");
    }).catch(function (err) { toast("确认失败: " + err.message, true); });
  }

  function cancelRecord() {
    api("/api/web/record/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}"
    }).then(function (data) {
      renderRecord(data.record);
      toast("已请求取消录制");
    }).catch(function (err) { toast("取消失败: " + err.message, true); });
  }

  // ---------- 销售日报 ----------
  // 成本表固定文件名: 后端自动读取 Daily IO\商品成本价.xlsx, 这里只提示是否已有该文件
  function fillReportSources() {
    var sel = $("report-source");
    if (!sel) { return; }
    var prev = sel.value;
    sel.innerHTML = "";
    state.sources.forEach(function (item) {
      var o1 = document.createElement("option");
      o1.value = item.id; o1.textContent = item.label;
      sel.appendChild(o1);
    });
    sel.value = state.sources.some(function (i) { return i.id === prev; })
      ? prev : (state.sources.length ? state.sources[0].id : "");
    var note = $("report-cost-note");
    if (note) {
      var hasCost = state.sources.some(function (i) {
        return i.kind === "xlsx" && i.label === "商品成本价.xlsx";
      });
      note.textContent = hasCost
        ? "自动读取固定成本表 商品成本价.xlsx(每次抓取成功后直接替换旧文件, 无需手动选择)。"
        : "当前还没有 商品成本价.xlsx: 先在左侧「抓取数据」选「商品成本价」抓一次; 没有成本表时按订单自带成本字段计算。";
    }
  }

  function runReport() {
    var source = $("report-source").value;
    if (!source) { toast("请先选择订单数据源", true); return; }
    var payload = {
      source: source,
      date: $("report-date").value || "",
      all_dates: $("report-scope").value === "all",
      exclude_cancelled: $("report-exclude").checked
    };
    var btn = $("report-run");
    btn.disabled = true;
    btn.textContent = "正在生成…";
    api("/api/report", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    }).then(function (data) {
      renderReport(data.report);
      toast("销售日报已生成: " + data.report.name);
      loadSources(true).then(function () { return loadOverview(); }).then(loadRows);
    }).catch(function (err) {
      toast("生成销售日报失败: " + err.message, true);
    }).then(function () {
      btn.disabled = false;
      btn.textContent = "生成销售日报 Excel";
    });
  }

  function renderReport(r) {
    var box = $("report-result");
    box.innerHTML = "";
    box.hidden = false;
    box.appendChild(el("strong", "", "已生成: " + r.name));
    box.appendChild(el("div", "report-meta",
      "数据源: " + (r.source || "—") + " · 日期: " + (r.date || "—") + " · 明细 " +
      r.detail_count + " 行 · 商品 " + r.product_count + " 种 · 排除取消单 " +
      (r.excluded_cancelled || 0) + " 单"));
    var table = el("table", "report-table");
    var thead = document.createElement("thead");
    var trh = document.createElement("tr");
    ["日期", "店铺", "销售额", "利润", "毛利率"].forEach(function (h) { trh.appendChild(el("th", "", h)); });
    thead.appendChild(trh);
    table.appendChild(thead);
    var tbody = document.createElement("tbody");
    (r.summary || []).forEach(function (row) {
      var tr = document.createElement("tr");
      tr.appendChild(el("td", "", row.date || ""));
      tr.appendChild(el("td", "", row.shop || ""));
      tr.appendChild(el("td", "num", fmtNum(row.amount, 2)));
      tr.appendChild(el("td", "num", row.profit === null || row.profit === undefined ? "缺成本" : fmtNum(row.profit, 2)));
      tr.appendChild(el("td", "num", row.margin === null || row.margin === undefined ? "—" : (row.margin * 100).toFixed(1) + "%"));
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    box.appendChild(table);
    var total = r.total;
    if (total) {
      box.appendChild(el("div", "report-total",
        "合计: 销售额 " + fmtNum(total.amount, 2) +
        " · 成本 " + (total.cost_total === null || total.cost_total === undefined ? "缺成本" : fmtNum(total.cost_total, 2)) +
        " · 利润 " + (total.profit === null || total.profit === undefined ? "缺成本" : fmtNum(total.profit, 2)) +
        " · 毛利率 " + (total.margin === null || total.margin === undefined ? "—" : (total.margin * 100).toFixed(1) + "%")));
    }
    if (r.entries_without_cost) {
      box.appendChild(el("div", "report-warn",
        "有 " + r.entries_without_cost + " 条商品记录缺成本价: 对应成本/利润/毛利率留空(不用 0 代替), 可在左侧「抓取数据」重新抓取「商品成本价」补齐。"));
    }
  }

  // ---------- 事件绑定 ----------
  function bind() {
    $("refresh-sources").addEventListener("click", function () {
      loadSources(true).then(function () { return loadOverview(); }).then(loadRows)
        .then(function () { toast("已重新扫描"); });
    });

    $("f-start").addEventListener("change", function () {
      state.start = this.value; state.page = 1; loadOverview(); loadRows();
    });
    $("f-end").addEventListener("change", function () {
      state.end = this.value; state.page = 1; loadOverview(); loadRows();
    });
    $("f-date").addEventListener("change", function () {
      state.date = this.value; state.page = 1; loadOverview(); loadRows();
    });
    $("f-amount").addEventListener("change", function () {
      state.amount = this.value; state.page = 1; loadOverview(); loadRows();
    });
    $("f-category").addEventListener("change", function () {
      state.category = this.value; state.page = 1; loadOverview(); loadRows();
    });
    $("f-reset").addEventListener("click", function () {
      state.start = ""; state.end = ""; state.date = ""; state.amount = "";
      state.category = ""; state.category2 = ""; state.q = ""; state.sort = "";
      state.dir = "desc"; state.page = 1;
      $("f-start").value = ""; $("f-end").value = ""; $("search").value = "";
      loadOverview(); loadRows();
    });

    $("search").addEventListener("input", debounce(function () {
      state.q = this.value.trim();
      state.page = 1;
      loadRows();
    }, 320));

    $("page-size").addEventListener("change", function () {
      state.pageSize = parseInt(this.value, 10) || 20;
      state.page = 1;
      loadRows();
    });
    $("prev").addEventListener("click", function () {
      if (state.page > 1) { state.page -= 1; loadRows(); }
    });
    $("next").addEventListener("click", function () {
      state.page += 1; loadRows();
    });
    $("export").addEventListener("click", function () {
      if (!state.src) { toast("还没有选择数据源", true); return; }
      var extra = { q: state.q, sort: state.sort, dir: state.dir };
      window.location.href = "/api/export?" + queryString(extra);
    });

    $("scrape-engine").addEventListener("change", onEngineChange);
    $("scrape-dataset").addEventListener("change", hidePreflight);
    $("preflight-run").addEventListener("click", preflightClick);
    $("scrape-start").addEventListener("click", startScrape);
    $("job-cancel").addEventListener("click", cancelJob);
    $("login-mode").addEventListener("change", onLoginModeChange);
    $("login-start").addEventListener("click", startLogin);
    $("login-confirm").addEventListener("click", confirmLogin);
    $("login-cancel").addEventListener("click", cancelLogin);
    $("record-start").addEventListener("click", startRecord);
    $("record-confirm").addEventListener("click", confirmRecord);
    $("record-cancel").addEventListener("click", cancelRecord);
    $("report-run").addEventListener("click", runReport);

    $("map-mode").addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("button[data-mode]") : null;
      if (!btn) { return; }
      setMapMode(btn.getAttribute("data-mode"));
    });
    $("bs-map-mode").addEventListener("click", function (ev) {
      var btn = ev.target && ev.target.closest ? ev.target.closest("button[data-mode]") : null;
      if (!btn) { return; }
      setMapMode(btn.getAttribute("data-mode"));
    });
    $("screen-btn").addEventListener("click", openBigScreen);
    $("bs-exit").addEventListener("click", closeBigScreen);
    document.addEventListener("keydown", function (ev) {
      if ((ev.key === "Escape" || ev.key === "Esc") && $("bigscreen") && !$("bigscreen").hidden) {
        closeBigScreen();
      }
    });
    document.addEventListener("fullscreenchange", onFullscreenChange);
    document.addEventListener("webkitfullscreenchange", onFullscreenChange);

    var resize = debounce(function () {
      if (state.overview) { renderTrend(state.overview); }
      if ($("bigscreen") && !$("bigscreen").hidden) { fitBigScreen(); }
    }, 240);
    window.addEventListener("resize", resize);
  }

  function boot() {
    bind();
    onLoginModeChange();
    loadOptions();
    api("/api/jobs").then(function (data) {
      var running = (data.jobs || []).filter(function (j) { return j.status === "running"; })[0];
      if (running) { attachJob(running); }
    }).catch(function () {});
    loadSources(false).then(function () {
      return loadOverview();
    }).then(loadRows);
    setInterval(function () {
      api("/api/health").then(function (data) {
        $("server-time").textContent = "服务时间 " + new Date().toLocaleTimeString("zh-CN");
        $("source-pill").className = "pill on";
      }).catch(function () {
        $("source-pill").textContent = "后台已断开";
        $("source-pill").className = "pill";
      });
    }, 30000);
  }

  document.addEventListener("DOMContentLoaded", boot);
})();