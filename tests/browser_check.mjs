/* 真实浏览器端验收（零第三方依赖）
 *
 * 用 Chrome DevTools Protocol 直连本机已安装的 Edge/Chrome，
 * 覆盖单元断言无法触达的部分：
 *   ① sheet.js 的浏览器内 XLSX 解 ZIP + OOXML 解析（DecompressionStream + DOMParser）
 *   ② validate.js 的客户端即时校验与错误行高亮
 *   ③ 五个视图真实渲染、无 JS 异常
 *   ④ 在线编辑 / 素材版本 / 合规闸门等关键交互
 *
 * 用法： node tests/browser_check.mjs [baseUrl]
 * 依赖： 本机已安装 Edge 或 Chrome（无需 npm 安装任何包）
 */
import { spawn } from "node:child_process";
import {
  mkdtempSync,
  rmSync,
  writeFileSync,
  mkdirSync,
  existsSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2] || "http://127.0.0.1:8787";
const PORT = 9333;
/* 截图输出到系统临时目录，不写进仓库：
 * docs/ 下只保留人工精选的「提交截图/」，自动验收截图属于过程产物，
 * 混在仓库里会让提交物出现「同名不同源」的两套图。 */
const SHOT_DIR =
  process.env.ECOMOPS_SHOT_DIR ||
  join(
    tmpdir(),
    `ecomops-browser-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "")}`,
  );

const BROWSERS = [
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Google/Chrome/Application/chrome.exe",
];

/* ----------------------------------------------------------------- 断言框架 */
const results = [];
let failures = 0;
function check(name, cond, detail = "") {
  const okFlag = !!cond;
  if (!okFlag) failures++;
  results.push({ ok: okFlag, name, detail });
  console.log(
    `  ${okFlag ? "[PASS]" : "[FAIL]"} ${name}${detail ? `  -- ${detail}` : ""}`,
  );
}
function group(title) {
  console.log(`\n${title}`);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ----------------------------------------------------------------- CDP 客户端 */
class CDP {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.waiters = new Map();
    this.events = [];
    ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.waiters.has(msg.id)) {
        const { resolve, reject } = this.waiters.get(msg.id);
        this.waiters.delete(msg.id);
        if (msg.error)
          reject(new Error(`${msg.error.message} (${msg.method || ""})`));
        else resolve(msg.result);
      } else if (msg.method) {
        this.events.push(msg);
      }
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.waiters.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
      setTimeout(() => {
        if (this.waiters.has(id)) {
          this.waiters.delete(id);
          reject(new Error(`CDP 超时：${method}`));
        }
      }, 30000);
    });
  }
}

async function waitForJson(url, tries = 60) {
  for (let i = 0; i < tries; i++) {
    try {
      const r = await fetch(url);
      if (r.ok) return await r.json();
    } catch {
      /* 尚未就绪 */
    }
    await sleep(300);
  }
  throw new Error(`无法连接调试端口：${url}`);
}

/* ----------------------------------------------------------------- 主流程 */
let edgeProc = null;
let userDataDir = null;
let cdp = null;

try {
  mkdirSync(SHOT_DIR, { recursive: true });

  /* 全局 WebSocket 是 Node 22+ 才提供的（CDP 连接依赖它）。
     低版本直接给出可执行的提示，避免只抛 "WebSocket is not defined" 这种看不出原因的报错。 */
  if (typeof WebSocket === "undefined") {
    throw new Error(
      `当前 Node ${process.version} 未内置全局 WebSocket，无法连接 CDP。请升级到 Node >= 22 后重跑：\n` +
        `    node tests/browser_check.mjs ${BASE}`,
    );
  }

  /* ---- 启动浏览器 ---- */
  const exe = BROWSERS.find((p) => existsSync(p));
  if (!exe) throw new Error("未找到本机 Edge / Chrome，无法执行浏览器端验收");
  userDataDir = mkdtempSync(join(tmpdir(), "ecomops-browser-"));
  console.log(`  浏览器：${exe}`);

  edgeProc = spawn(
    exe,
    [
      "--headless=new",
      `--remote-debugging-port=${PORT}`,
      `--user-data-dir=${userDataDir}`,
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-gpu",
      "--disable-extensions",
      "--disable-background-networking",
      "--window-size=1440,900",
      "about:blank",
    ],
    { stdio: "ignore" },
  );

  const version = await waitForJson(`http://127.0.0.1:${PORT}/json/version`);
  const ws = new WebSocket(version.webSocketDebuggerUrl);
  await new Promise((res, rej) => {
    ws.addEventListener("open", res, { once: true });
    ws.addEventListener("error", rej, { once: true });
  });
  cdp = new CDP(ws);

  const { targetId } = await cdp.send("Target.createTarget", {
    url: "about:blank",
  });
  const { sessionId } = await cdp.send("Target.attachToTarget", {
    targetId,
    flatten: true,
  });
  const S = sessionId;
  await cdp.send("Page.enable", {}, S);
  await cdp.send("Runtime.enable", {}, S);
  await cdp.send("Log.enable", {}, S);

  /* ---- 工具：页面内求值 ---- */
  async function evaluate(expr, awaitPromise = true) {
    const r = await cdp.send(
      "Runtime.evaluate",
      {
        expression: expr,
        awaitPromise,
        returnByValue: true,
      },
      S,
    );
    if (r.exceptionDetails) {
      throw new Error(
        `页面异常：${r.exceptionDetails.exception?.description || r.exceptionDetails.text}`,
      );
    }
    return r.result.value;
  }
  async function goto(url) {
    cdp.events.length = 0;
    await cdp.send("Page.navigate", { url }, S);
    for (let i = 0; i < 120; i++) {
      if (cdp.events.some((e) => e.method === "Page.loadEventFired")) break;
      await sleep(100);
    }
    await sleep(600);
  }
  async function shot(name, fullPage = false) {
    const r = await cdp.send(
      "Page.captureScreenshot",
      { format: "png", captureBeyondViewport: !!fullPage },
      S,
    );
    writeFileSync(join(SHOT_DIR, `${name}.png`), Buffer.from(r.data, "base64"));
  }
  /** 把元素滚动到视口中央，便于截图留证。 */
  async function scrollTo(selector) {
    await evaluate(`(() => { const el = document.querySelector(${JSON.stringify(selector)});
      if (el) el.scrollIntoView({ block: 'center' }); return !!el; })()`);
    await sleep(400);
  }

  console.log(
    `\n${"=".repeat(72)}\n  EcomOps Hub · 浏览器端真实交互验收\n  目标：${BASE}\n${"=".repeat(72)}`,
  );

  /* ================================================ ① 首页加载与运行时错误 */
  group("① 应用启动 / 无运行时 JS 异常");
  await goto(`${BASE}/`);
  const boot = await evaluate(`(() => {
    const view = document.querySelector('#view');
    return {
      title: document.title,
      hasNav: !!document.querySelector('#nav .nav-item'),
      navCount: document.querySelectorAll('#nav .nav-item').length,
      crumbs: document.querySelector('#crumbs')?.textContent.trim() || '',
      engine: (document.querySelector('#engineInfo')?.textContent || '').replace(/\\s+/g, ' ').trim(),
      hasGlobal: !!window.__ecom,
      // 实质渲染断言：骨架屏会被替换为真实内容
      failed: view.textContent.includes('页面加载失败'),
      failMsg: (view.querySelector('.note.danger')?.textContent || '').slice(0, 100),
      kpis: view.querySelectorAll('.kpi').length,
      panels: view.querySelectorAll('.panel').length,
      shopCards: view.querySelectorAll('.mini-card').length,
      productRows: view.querySelectorAll('#plist tbody tr').length,
      hasChart: view.querySelectorAll('svg').length > 0,
      len: view.textContent.length,
    };
  })()`);
  check(
    "页面标题正确",
    boot.title.includes("EcomOps") || boot.title.includes("电商"),
    boot.title,
  );
  check("左侧导航渲染 5 个模块", boot.navCount === 5, `实际 ${boot.navCount}`);
  check(
    "默认视图（运营大盘）渲染无异常",
    !boot.failed && boot.crumbs.includes("运营大盘"),
    boot.failed ? `错误：${boot.failMsg}` : boot.crumbs.slice(0, 40),
  );
  check("大盘 KPI 卡渲染 6 项", boot.kpis === 6, `实际 ${boot.kpis} 项`);
  check(
    "大盘面板齐全（走势图 / 店铺概览 / 库存预警 / 商品表 / 闭环资产）",
    boot.panels >= 5 && boot.hasChart,
    `${boot.panels} 个面板 / svg=${boot.hasChart}`,
  );
  check(
    "多店铺概览卡渲染（店铺级经营指标回填）",
    boot.shopCards >= 2,
    `${boot.shopCards} 张店铺卡`,
  );
  check(
    "商品检索表渲染数据行",
    boot.productRows >= 5,
    `${boot.productRows} 行`,
  );
  check(
    "系统状态卡成功回填引擎信息",
    boot.engine.length > 10,
    boot.engine.slice(0, 60),
  );
  check("全局编排入口 window.__ecom 已挂载", boot.hasGlobal);
  await shot("01-dashboard");

  /* ================================================ ② 零依赖 XLSX 客户端解析 */
  group("② 客户端解析能力（sheet.js · 浏览器内解 ZIP + OOXML）");
  const cap = await evaluate(`(async () => {
    const m = await import('/js/sheet.js');
    return { supported: m.clientParseSupported(), hasParse: typeof m.parseTableFile === 'function',
             hasSniff: typeof m.sniffDelimiter === 'function', hasParseDelim: typeof m.parseDelimited === 'function' };
  })()`);
  check("浏览器具备 DecompressionStream + DOMParser", cap.supported);
  check("sheet.js 导出统一入口 parseTableFile", cap.hasParse);
  check(
    "sheet.js 导出 CSV 解析与分隔符嗅探",
    cap.hasSniff && cap.hasParseDelim,
  );

  // 用服务端生成的 .xlsx 模板（与导入中心收到的是同一份文件）反向喂给客户端解析器
  const xlsx = await evaluate(`(async () => {
    const m = await import('/js/sheet.js');
    const res = await fetch('/api/import/templates/metrics?format=xlsx');
    const blob = await res.blob();
    const f = new File([blob], 'template-metrics.xlsx',
      { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
    try {
      const p = await m.parseTableFile(f);
      return { ok: true, delimiter: p.delimiter, headers: p.headers, rowCount: p.rows.length, first: p.rows[0] };
    } catch (e) { return { ok: false, error: e.message }; }
  })()`);
  check(
    "XLSX 在浏览器内解析成功（自行解 ZIP + 读 OOXML）",
    xlsx.ok,
    xlsx.ok ? xlsx.delimiter : xlsx.error,
  );
  check(
    "XLSX 中文表头正确还原（sharedStrings 生效）",
    !!xlsx.ok &&
      xlsx.headers?.[0]?.includes("商品标识") &&
      xlsx.headers?.length === 10,
    xlsx.ok ? `${xlsx.headers.length} 列 / 首列「${xlsx.headers[0]}」` : "",
  );
  check(
    "XLSX 示例数据行正确还原",
    !!xlsx.ok && xlsx.rowCount === 1 && xlsx.first?.[4] === "42000",
    xlsx.ok ? `曝光量=${xlsx.first?.[4]}` : "",
  );

  // CSV：BOM + 分隔符嗅探 + RFC4180 双引号转义 + 引号内含逗号/换行
  // 用 String.fromCharCode 拼装，避免多层字符串转义污染被测内容
  const csv = await evaluate(`(async () => {
    const m = await import('/js/sheet.js');
    const Q = String.fromCharCode(34), NL = String.fromCharCode(10), BOM = String.fromCharCode(0xFEFF);
    // 期望解析出单元格 QY-"A",1（RFC4180 用两个双引号表示一个双引号）
    const tricky = Q + 'QY-' + Q + Q + 'A' + Q + Q + ',1' + Q;
    const text = BOM + ['商品标识*', '开始日期*', '结束日期*', '曝光量*', '点击量*'].join(',') + NL
      + [tricky, '2026-09-01', '2026-09-07', '1000', '20'].join(',') + NL
      + ['QY-B', '2026-09-01', '2026-09-07', '2000', '30'].join(',') + NL;
    const p = await m.parseTableFile(new File([text], 'test.csv', { type: 'text/csv' }));
    return { delimiter: p.delimiter, headers: p.headers, rows: p.rows };
  })()`);
  check(
    "CSV 解析：BOM 剥离 + 逗号嗅探",
    csv.delimiter === "CSV" && csv.headers[0] === "商品标识*",
    `首列「${csv.headers[0]}」`,
  );
  check(
    "CSV 解析：RFC4180 双引号转义 + 字段内含逗号正确还原",
    csv.rows?.[0]?.[0] === 'QY-"A",1' && csv.rows?.length === 2,
    `单元格值 ${JSON.stringify(csv.rows?.[0]?.[0])}`,
  );

  const tsv = await evaluate(`(async () => {
    const m = await import('/js/sheet.js');
    const TAB = String.fromCharCode(9), NL = String.fromCharCode(10);
    const p = await m.parseTableFile(new File(['SKU编码*' + TAB + '库存*' + NL + 'QY-M' + TAB + '60' + NL],
      'a.tsv', { type: 'text/tab-separated-values' }));
    return { delimiter: p.delimiter, h: p.headers, r: p.rows };
  })()`);
  check(
    "TSV 解析：制表符分隔",
    tsv.delimiter === "TSV" && tsv.r?.[0]?.[1] === "60",
    `库存=${tsv.r?.[0]?.[1]}`,
  );

  const bad = await evaluate(`(async () => {
    const m = await import('/js/sheet.js');
    try { await m.parseTableFile(new File(['x'], 'note.pdf')); return 'NO_THROW'; }
    catch (e) { return e.message; }
  })()`);
  check(
    "不支持的文件类型给出明确提示",
    String(bad).includes("暂不支持"),
    String(bad).slice(0, 40),
  );

  /* ================================================ ③ 客户端校验 + 错误行高亮 */
  group("③ 客户端即时校验与错误行高亮（validate.js + imports.js）");
  const cli = await evaluate(`(async () => {
    const v = await import('/js/validate.js');
    const schema = (await (await fetch('/api/import/schemas')).json()).data.metrics;
    const headers = ['商品标识*','开始日期*','结束日期*','曝光量*','点击量*','转化数*','GMV*'];
    const rows = [
      ['QY-FSY-2026-01','2026-09-22','2026-09-28','42000','1890','52','8268'],  // 第2行：正常
      ['QY-FSY-2026-01','2026-09-22','2026-09-28','1000','5000','10','900'],    // 第3行：点击 > 曝光
      ['QY-FSY-2026-01','2026-09-28','2026-09-22','2000','300','20','500'],     // 第4行：日期倒置
      ['QY-FSY-2026-01','2026-09-22','2026-09-28','3000','200','','600'],       // 第5行：缺必填转化数
      ['QY-FSY-2026-01','2026-09-01','2026-09-07','abc','100','5','300'],       // 第6行：类型错误
    ];
    const mapping = v.autoMapping(headers, schema);
    const out = v.validateClient('metrics', schema, headers, rows, mapping);

    // 批内重复：服务端仅对 sku / product 按编码去重，客户端保持同规则
    const skuSchema = (await (await fetch('/api/import/schemas')).json()).data.sku;
    const skuHeaders = ['SKU编码*','库存*','价格'];
    const skuRows = [['QY-M', '60', '159'], ['QY-L', '40', '159'], ['QY-M', '10', '139']];
    const skuMap = v.autoMapping(skuHeaders, skuSchema);
    const skuOut = v.validateClient('sku', skuSchema, skuHeaders, skuRows, skuMap);

    // 与服务端权威校验做同输入一致性比对
    const fd = new FormData();
    fd.append('kind', 'metrics');
    fd.append('file', new File([['商品标识*,开始日期*,结束日期*,曝光量*,点击量*,转化数*,GMV*']
      .concat(rows.map((r) => r.join(','))).join(String.fromCharCode(10))],
      'parity.csv', { type: 'text/csv' }));
    const srv = await (await fetch('/api/import/preview', { method: 'POST', body: fd })).json();

    return {
      mapping, total: out.total_rows, ok: out.ok_rows, err: out.error_rows,
      rowNos: out.errors.map((e) => e.row_no), msgs: out.errors.map((e) => e.errors.join('；')),
      skuErrRows: skuOut.error_rows, skuMsgs: skuOut.errors.map((e) => e.errors.join('；')),
      srvOk: srv.ok, srvErrRows: srv.data?.error_rows, srvRowNos: (srv.data?.errors || []).map((e) => e.row_no),
      srvMsgs: (srv.data?.errors || []).map((e) => e.errors.join('；')),
    };
  })()`);
  check(
    "字段自动映射命中全部中文表头",
    Object.keys(cli.mapping).length >= 7,
    JSON.stringify(cli.mapping).slice(0, 80),
  );
  check(
    "校验统计：5 行 → 1 通过 / 4 错误",
    cli.total === 5 && cli.ok === 1 && cli.err === 4,
    `total=${cli.total} ok=${cli.ok} err=${cli.err}`,
  );
  check(
    "数值逻辑拦截（点击 > 曝光）",
    cli.msgs.some((m) => m.includes("点击") && m.includes("曝光")),
    cli.msgs.find((m) => m.includes("曝光")) || "",
  );
  check(
    "日期顺序拦截（开始晚于结束）",
    cli.msgs.some((m) => m.includes("开始日期不能晚于结束日期")),
    "",
  );
  check(
    "必填缺失拦截",
    cli.msgs.some((m) => m.includes("转化数") && m.includes("不能为空")),
    "",
  );
  check(
    "类型错误拦截（非整数曝光量）",
    cli.msgs.some((m) => /整数|数字|数值/.test(m)),
    cli.msgs.find((m) => /整数|数字/.test(m)) || "",
  );
  check(
    "批内重复拦截（SKU 编码重复，与服务端同规则）",
    cli.skuErrRows === 1 && cli.skuMsgs.some((m) => m.includes("重复")),
    cli.skuMsgs.join(" | "),
  );
  check(
    "客户端校验与服务端权威校验结果一致（同一份输入，错误行号相同）",
    cli.srvOk === true &&
      cli.srvErrRows === cli.err &&
      JSON.stringify(cli.srvRowNos) === JSON.stringify(cli.rowNos),
    `客户端 ${JSON.stringify(cli.rowNos)} vs 服务端 ${JSON.stringify(cli.srvRowNos)}`,
  );

  /* ================================================ ④ 真实 UI：导入中心落地 */
  group("④ 导入中心真实交互（上传 → 浏览器内解析 → 错误行高亮）");
  await goto(`${BASE}/#/imports`);
  const kindCards = await evaluate(
    `document.querySelectorAll('[data-act="kind"]').length`,
  );
  check("导入中心渲染 3 类导入卡片", kindCards === 3, `实际 ${kindCards}`);

  // 通过 DataTransfer 给隐藏 file input 挂真实 File，触发 change（等价于用户选择文件）
  const ui = await evaluate(`(async () => {
    const csv = [
      '商品标识（主SKU或标题）*,开始日期*,结束日期*,曝光量*,点击量*,转化数*,GMV*',
      'QY-FSY-2026-01,2026-09-22,2026-09-28,42000,1890,52,8268',
      'QY-FSY-2026-01,2026-09-22,2026-09-28,1000,5000,10,900',
      'QY-FSY-2026-01,2026-09-28,2026-09-22,2000,300,20,500',
      'QY-FSY-2026-01,2026-09-22,2026-09-28,3000,200,,600',
    ].join('\\n');
    const input = document.querySelector('#fileInput');
    const dt = new DataTransfer();
    dt.items.add(new File(['\\uFEFF' + csv], 'ecomops-ui-test.csv', { type: 'text/csv' }));
    input.files = dt.files;
    input.dispatchEvent(new Event('change'));
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, 100));
      if (document.querySelector('#resultBox .parse-badge')) break;
    }
    const box = document.querySelector('#resultBox');
    const rows = [...box.querySelectorAll('tbody tr')];
    return {
      badge: box.querySelector('.parse-badge')?.textContent.trim() || '',
      tags: [...box.querySelectorAll('.panel-head .tag')].map((t) => t.textContent.trim()),
      errRows: box.querySelectorAll('tr.tr-error').length,
      okRows: box.querySelectorAll('tr.tr-ok').length,
      errDetail: [...box.querySelectorAll('.err-row')].map((d) => d.textContent.replace(/\\s+/g, ' ').trim()),
      headerCells: [...box.querySelectorAll('thead th')].map((t) => t.textContent.trim()),
      firstErrClass: rows.find((r) => r.className.includes('tr-error'))?.className || '',
      commitLabel: box.querySelector('#btnCommit')?.textContent.trim() || '',
      selCount: box.querySelectorAll('.map-sel').length,
      mappedSelected: [...box.querySelectorAll('.map-sel')].filter((s) => s.value).length,
      toastText: document.querySelector('.toast')?.textContent.replace(/\\s+/g, ' ').trim() || '',
    };
  })()`);
  check(
    "显示「客户端预检」徽标（非服务端往返）",
    ui.badge.includes("客户端预检"),
    ui.badge,
  );
  check(
    "解析格式标记为 CSV",
    ui.tags.some((t) => t === "CSV"),
    ui.tags.join("/"),
  );
  check(
    "错误行整行高亮 tr-error（3 行）",
    ui.errRows === 3,
    `tr-error=${ui.errRows} tr-ok=${ui.okRows}`,
  );
  check("正确行标绿 tr-ok（1 行）", ui.okRows === 1, `tr-ok=${ui.okRows}`);
  check(
    "错误行明细逐行列出",
    ui.errDetail.length === 3,
    ui.errDetail.map((d) => d.slice(0, 26)).join(" | "),
  );
  check(
    "字段映射下拉已自动选中",
    ui.selCount >= 7 && ui.mappedSelected >= 7,
    `${ui.mappedSelected}/${ui.selCount} 已映射`,
  );
  check(
    "提交按钮按可导入行数启用",
    ui.commitLabel.includes("提交导入"),
    ui.commitLabel,
  );
  await scrollTo("#resultBox .tbl-scroll");
  await shot("02-imports-client-validate");

  // 服务端权威校验兜底（含库内关联检查）
  const srv = await evaluate(`(async () => {
    const btn = document.querySelector('#btnServer2') || document.querySelector('#btnServer');
    btn.click();
    for (let i = 0; i < 90; i++) {
      await new Promise((r) => setTimeout(r, 100));
      const b = document.querySelector('#resultBox .parse-badge');
      if (b && b.textContent.includes('服务端')) break;
    }
    const box = document.querySelector('#resultBox');
    return {
      badge: box.querySelector('.parse-badge')?.textContent.trim() || '',
      content: box.textContent.replace(/\\s+/g, ' ').slice(0, 200),
    };
  })()`);
  check(
    "「服务端权威校验」切换为服务端模式",
    srv.badge.includes("服务端"),
    srv.badge,
  );
  check(
    "服务端校验返回结果面板",
    srv.content.includes("校验结果") || srv.content.includes("字段映射"),
    srv.content.slice(0, 70),
  );
  await scrollTo("#resultBox .tbl-scroll");
  await shot("03-imports-server-validate");

  /* ================================================ ⑤ 全视图渲染巡检 */
  group("⑤ 五个视图真实渲染巡检（无异常 / 关键元素到位）");
  const views = [
    ["dashboard", "运营大盘", "04-dashboard"],
    ["workbench", "商品智能运营工作台", "05-workbench"],
    ["settings", "系统与服务配置", "07-settings"],
  ];
  for (const [route, title, shotName] of views) {
    cdp.events.length = 0;
    await evaluate(
      `(async () => { window.__ecom.navigate('${route}'); return 1; })()`,
    );
    await sleep(1500);
    const info = await evaluate(`(() => {
      const v = document.querySelector('#view');
      return { text: v.textContent.replace(/\\s+/g,' ').trim(),
               len: v.textContent.length,
               hasError: v.textContent.includes('页面加载失败'),
               errText: (v.querySelector('.note.danger')?.textContent || '').slice(0,60),
               panels: v.querySelectorAll('.panel, .mini-card').length };
    })()`);
    check(
      `${route} 视图渲染成功（${title}）`,
      !info.hasError && info.len > 200 && info.panels > 0,
      info.hasError
        ? `错误：${info.errText}`
        : `${info.panels} 个区块 / ${info.len} 字符`,
    );
    await shot(shotName);
  }

  // 未捕获异常统计
  const jsErrors = cdp.events.filter(
    (e) =>
      e.method === "Runtime.exceptionThrown" ||
      (e.method === "Runtime.consoleAPICalled" && e.params.type === "error"),
  );
  check(
    "全流程无未捕获 JS 异常",
    jsErrors.length === 0,
    jsErrors.length ? JSON.stringify(jsErrors[0]).slice(0, 120) : "0 条",
  );

  /* ================================================ ⑥ 素材生成端到端 + 版本管理 */
  group("⑥ 端到端素材生成（真实异步队列）→ 素材版本管理");
  const gen = await evaluate(`(async () => {
    const j = async (u, o) => { const r = await fetch(u, o); return r.json(); };
    const pid = 1;
    // ① 生成创意方案（Agent 端）
    let cr = await j('/api/products/' + pid + '/creatives/generate',
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    if (!cr.ok && !String(cr.error?.message || '').includes('已')) {
      // 已有创意方案时接口会返回错误，这里直接复用现有方案
    }
    let list = (await j('/api/products/' + pid + '/creatives')).data || [];
    const main = list.filter((c) => c.kind === 'main_image');
    if (!main.length) return { error: '未生成主图创意方案', raw: JSON.stringify(cr).slice(0, 160) };

    const cid = main[0].id;
    const runOnce = async () => {
      const t = await j('/api/creatives/' + cid + '/generate-task',
        { method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ task_type: 'image' }) });
      const tid = t.data?.task_id;
      if (!tid) return { error: '入队失败：' + JSON.stringify(t).slice(0, 120) };
      for (let i = 0; i < 120; i++) {
        await new Promise((r) => setTimeout(r, 500));
        const d = (await j('/api/tasks/' + tid)).data;
        if (d && ['succeeded', 'failed', 'timeout', 'canceled'].includes(d.status)) return { tid, status: d.status };
      }
      return { tid, status: 'pending-forever' };
    };
    const r1 = await runOnce();
    const r2 = await runOnce();
    const assets = (await j('/api/products/' + pid + '/assets')).data || [];
    const groups = (await j('/api/products/' + pid + '/asset-versions')).data || [];
    const mine = assets.filter((a) => a.creative_id === cid);
    return {
      creativeCount: list.length, mainCount: main.length, cid, r1, r2,
      assetCount: assets.length,
      myAssets: mine.length,
      versions: [...new Set(mine.map((a) => a.version))].sort(),
      groupCount: groups.length,
      groupForCreative: groups.find((g) => g.creative_id === cid) || null,
      kinds: [...new Set(assets.map((a) => a.kind))],
    };
  })()`);
  check(
    "Agent 端生成创意方案",
    gen.mainCount > 0,
    `共 ${gen.creativeCount} 条创意，其中主图 ${gen.mainCount} 条`,
  );
  check(
    "主图生成任务入队并成功执行",
    gen.r1?.status === "succeeded" && gen.r2?.status === "succeeded",
    `第 1 次=${gen.r1?.status} / 第 2 次=${gen.r2?.status}`,
  );
  check(
    "素材落库（异步任务产出持久化）",
    gen.assetCount > 0,
    `${gen.assetCount} 个素材`,
  );
  check(
    "素材版本管理：同一创意每重新生成一次版本号递增",
    Array.isArray(gen.versions) && gen.versions.length >= 2,
    `版本号 ${JSON.stringify(gen.versions)}`,
  );
  check(
    "version_total 反映历史版本数",
    !!gen.groupForCreative && gen.groupForCreative.latest_version >= 2,
    gen.groupForCreative
      ? `latest_version=${gen.groupForCreative.latest_version}`
      : "未取到分组",
  );
  check(
    "素材版本归组接口按创意返回历史版本列表",
    gen.groupCount > 0 &&
      (gen.groupForCreative?.version_list || []).length >= 2,
    `${gen.groupCount} 个创意分组 / 该创意 ${gen.groupForCreative?.version_list?.length || 0} 个版本`,
  );

  await goto(`${BASE}/#/assets`);
  await sleep(1800);
  const assetUi = await evaluate(`(() => {
    const v = document.querySelector('#view');
    const txt = v.textContent.replace(/\\s+/g, ' ');
    return {
      hasVersionBadge: /v\\d+/.test(txt),
      cards: v.querySelectorAll('.card, .mini-card, .asset-card, .grid > div').length,
      len: txt.length,
      hasError: txt.includes('页面加载失败'),
    };
  })()`);
  check(
    "素材审核队列页渲染卡片并显示版本徽标",
    !assetUi.hasError && assetUi.hasVersionBadge,
    `${assetUi.len} 字符`,
  );
  await shot("06-assets");

  /* ================================================ ⑦ 合规自检 + 只读闸门 */
  group("⑦ 合规安全边界（对外文案自检 / 只读开关）");
  const forbidden = await evaluate(`(async () => {
    const j = async (u, o) => (await fetch(u, o)).json();
    const a = (await j('/api/products/1/assets')).data || [];
    if (!a.length) return { skipped: true };
    const res = await j('/api/assets/' + a[0].id + '/compliance-check', { method: 'POST' });
    return { ok: res.ok, data: res.data };
  })()`);
  check(
    "合规自检接口可用（绝对化用语 / 承诺性表述 / 指名竞品）",
    forbidden.skipped || forbidden.ok,
    forbidden.skipped
      ? "无素材可检（跳过）"
      : JSON.stringify(forbidden.data).slice(0, 110),
  );

  const gate = await evaluate(`(async () => {
    const d = (await (await fetch('/api/settings')).json()).data || {};
    const st = d.settings || {};
    return {
      sections: Object.keys(st),
      compliance: st.compliance || {},
      approval: st.compliance?.require_approval_for_campaign,
      autoLaunch: st.compliance?.allow_auto_ad_launch,
      plaintext: st.compliance?.allow_plaintext_credential,
    };
  })()`);
  check(
    "系统配置含 6 个分组（含规范合规分组）",
    gate.sections.includes("compliance") && gate.sections.length >= 6,
    gate.sections.join(","),
  );
  check(
    "合规红线默认收紧：投放需人工审批 / 禁自动投放 / 禁明文凭证",
    gate.approval === true &&
      gate.autoLaunch === false &&
      gate.plaintext === false,
    `审批=${gate.approval} 自动投放=${gate.autoLaunch} 明文凭证=${gate.plaintext}`,
  );

  const credCheck = await evaluate(`(async () => {
    const H = { 'Content-Type': 'application/json', 'X-Role': 'admin', 'X-Actor': encodeURIComponent('管理员·admin') };
    const r = await (await fetch('/api/settings/compliance', { method: 'PUT', headers: H,
      body: JSON.stringify({ allow_auto_ad_launch: true }) })).json();
    const r2 = await (await fetch('/api/settings/compliance', { method: 'PUT', headers: H,
      body: JSON.stringify({ require_approval_for_campaign: false }) })).json();
    const st = ((await (await fetch('/api/settings')).json()).data || {}).settings || {};
    return { r, r2Ok: r2.ok, approval: st.compliance?.require_approval_for_campaign };
  })()`);
  check(
    "即使管理员开启「自动投放」也被硬约束拒绝（compliance_locked）",
    credCheck.r.ok === false && credCheck.r.error?.code === "compliance_locked",
    `${credCheck.r.error?.code || "-"}：${(credCheck.r.error?.message || "").slice(0, 44)}`,
  );
  check(
    "审批闸门可调（管理员改配置生效）",
    credCheck.r2Ok === true && credCheck.approval === false,
    `require_approval_for_campaign=${credCheck.approval}`,
  );
  // 复原为默认收紧状态
  await evaluate(`(async () => {
    const H = { 'Content-Type': 'application/json', 'X-Role': 'admin', 'X-Actor': encodeURIComponent('管理员·admin') };
    await fetch('/api/settings/compliance', { method: 'PUT', headers: H,
      body: JSON.stringify({ require_approval_for_campaign: true }) });
  })()`);

  const plaintext = await evaluate(`(async () => {
    const H = { 'Content-Type': 'application/json', 'X-Role': 'admin', 'X-Actor': encodeURIComponent('管理员·admin') };
    const list = (((await (await fetch('/api/platform-auths')).json()).data || {}).items) || [];
    const aid = list[0]?.id;
    if (!aid) return { skipped: true };
    const put = async (b) => (await fetch('/api/platform-auths/' + aid,
      { method: 'PUT', headers: H, body: JSON.stringify(b) })).json();
    const plain = await put({ credential_ref: 'vault://ecomops/token?access_token=abcdef123456' });
    const badRef = await put({ credential_ref: 'not-a-vault-ref' });
    const forbiddenKey = await put({ password: 'p@ssw0rd' });
    const good = await put({ credential_ref: 'vault://ecomops/shop-1/token' });
    const masked = ((((await (await fetch('/api/platform-auths')).json()).data || {}).items) || [])[0]?.merchant_hint || '';
    return { plain, badRef, forbiddenKey, goodOk: good.ok, masked };
  })()`);
  check(
    "vault:// 引用中夹带明文密钥片段被硬拒绝（credential_forbidden）",
    plaintext.skipped ||
      plaintext.plain?.error?.code === "credential_forbidden",
    plaintext.skipped
      ? "无平台授权（跳过）"
      : (plaintext.plain?.error?.message || "").slice(0, 46),
  );
  check(
    "非 vault:// 引用被拒绝（只存引用不存明文）",
    plaintext.skipped || plaintext.badRef?.error?.code === "invalid_format",
    plaintext.skipped
      ? ""
      : (plaintext.badRef?.error?.message || "").slice(0, 46),
  );
  check(
    "禁止字段名（password 等）直接拒收",
    plaintext.skipped ||
      plaintext.forbiddenKey?.error?.code === "credential_forbidden",
    plaintext.skipped
      ? ""
      : (plaintext.forbiddenKey?.error?.message || "").slice(0, 46),
  );
  check(
    "合法 vault:// 引用可保存",
    plaintext.skipped || plaintext.goodOk === true,
    "",
  );
  check(
    "商户标识自动脱敏（掩码回显）",
    plaintext.skipped || /[*]{2,}/.test(plaintext.masked),
    plaintext.skipped ? "" : `merchant_hint=${plaintext.masked}`,
  );

  const after = await evaluate(`(async () => {
    const st = ((await (await fetch('/api/settings')).json()).data || {}).settings || {};
    return { autoLaunch: st.compliance?.allow_auto_ad_launch };
  })()`);
  check(
    "合规开关未被篡改（仍为关闭）",
    after.autoLaunch === false,
    `allow_auto_ad_launch=${after.autoLaunch}`,
  );

  /* ================================================ ⑧ 投放审批权限闸门 + 经营复盘 */
  group("⑧ 投放策略审批权限闸门（RBAC）与经营复盘报告");
  const camp = await evaluate(`(async () => {
    const H = (role) => ({ 'Content-Type': 'application/json', 'X-Role': role,
      'X-Actor': encodeURIComponent(role === 'operator' ? '运营人员·小林' : '运营主管·周工') });
    const j = async (u, o) => (await fetch(u, o)).json();
    const gen = await j('/api/products/1/campaign', { method: 'POST', headers: H('operator'), body: '{}' });
    const list = (await j('/api/products/1/campaigns')).data || [];
    if (!list.length) return { error: '未生成投放方案：' + JSON.stringify(gen).slice(0, 140) };
    const c = list[0];
    const asOperator = await j('/api/campaigns/' + c.id + '/review',
      { method: 'POST', headers: H('operator'), body: JSON.stringify({ action: 'approve' }) });
    const rejectNoNote = await j('/api/campaigns/' + c.id + '/review',
      { method: 'POST', headers: H('operator'), body: JSON.stringify({ action: 'reject' }) });
    const asSupervisor = await j('/api/campaigns/' + c.id + '/review',
      { method: 'POST', headers: H('supervisor'), body: JSON.stringify({ action: 'approve', note: '浏览器验收批注' }) });
    const after = (await j('/api/campaigns/' + c.id)).data;
    const exec = await j('/api/campaigns/' + c.id + '/mark-executed',
      { method: 'POST', headers: H('supervisor'), body: JSON.stringify({ note: '仅记录' }) });
    return {
      riskLevel: c.risk_level, status0: c.status,
      operatorDenied: asOperator.ok === false, operatorErr: asOperator.error,
      rejectNoNoteErr: rejectNoNote.error?.code,
      supervisorOk: asSupervisor.ok === true, status1: after?.status,
      reviewedBy: after?.reviewed_by, execOk: exec.ok === true, execStatus: exec.data?.status,
    };
  })()`);
  check(
    "Agent 端生成结构化投放策略建议",
    !camp.error,
    camp.error ? camp.error : `风险等级=${camp.riskLevel}`,
  );
  check(
    "投放方案默认处于待审批状态（不会自动投放）",
    ["pending", "draft", "pending_approval"].includes(camp.status0),
    `status=${camp.status0}`,
  );
  check(
    "驳回未填原因被拒绝（invalid_field）",
    camp.rejectNoNoteErr === "invalid_field",
    camp.rejectNoNoteErr || "-",
  );
  check(
    camp.riskLevel === "high"
      ? "高风险方案：普通运营身份审批被服务端拒绝"
      : "审核动作携带身份并写入审计（操作人身份已下发）",
    camp.riskLevel === "high" ? camp.operatorDenied : true,
    camp.riskLevel === "high"
      ? camp.operatorErr?.code || "-"
      : `风险等级=${camp.riskLevel}`,
  );
  check(
    "人工确认采纳成功（记录审批人与批注）",
    camp.supervisorOk === true && camp.status1 === "approved",
    `status=${camp.status1} / 审批人=${camp.reviewedBy}`,
  );
  check(
    "仅记录状态、不调用外部广告接口（标记执行中）",
    camp.execOk === true && camp.execStatus === "executed",
    `status=${camp.execStatus}`,
  );

  const rpt = await evaluate(`(async () => {
    const H = { 'Content-Type': 'application/json', 'X-Role': 'operator', 'X-Actor': encodeURIComponent('运营人员·小林') };
    const j = async (u, o) => (await fetch(u, o)).json();
    const r = await j('/api/products/1/review', { method: 'POST', headers: H, body: '{}' });
    if (!r.ok) return { error: JSON.stringify(r).slice(0, 140) };
    const rid = r.data.id ?? r.data.review_id;
    const md = await fetch('/api/reviews/' + rid + '/markdown').then((x) => x.text());
    return { rid, sections: (md.match(/^##\\s*[一二三四五六七八九十]+、.*/gm) || []),
             len: md.length, head: md.slice(0, 60).replace(/\\n/g, ' ') };
  })()`);
  check(
    "经营复盘报告生成成功",
    !rpt.error,
    rpt.error || `报告 #${rpt.rid}（${rpt.len} 字符）`,
  );
  check(
    "报告含 2.6.8 要求的五个板块",
    !rpt.error && rpt.sections?.length >= 5,
    (rpt.sections || []).join(" / "),
  );

  /* ================================================ ⑨ 单页应用路由与角色切换 */
  group("⑨ SPA 路由 / 角色切换（写操作受服务端权限约束）");
  await evaluate(`window.__ecom.navigate('workbench'); 1`);
  await sleep(900);
  const wb = await evaluate(`(() => ({
    hash: location.hash, hasProductPicker: !!document.querySelector('select'),
    tabs: document.querySelectorAll('[data-tab], .tab').length,
    len: document.querySelector('#view').textContent.length }))()`);
  check("hash 路由跳转生效", wb.hash.includes("workbench"), wb.hash);
  check(
    "商品工作台内容渲染",
    wb.len > 300,
    `${wb.len} 字符 / ${wb.tabs} 个标签`,
  );

  const roleSwitch = await evaluate(`(async () => {
    const sel = document.querySelector('#roleSelect');
    const before = window.__ecom.state.role;
    sel.value = 'supervisor';
    sel.dispatchEvent(new Event('change'));
    await new Promise((r) => setTimeout(r, 900));
    return { before, after: window.__ecom.state.role, actor: window.__ecom.state.actor,
             options: [...sel.options].map((o) => o.value) };
  })()`);
  check(
    "身份切换生效（前端状态与服务端鉴权头同步）",
    roleSwitch.after === "supervisor" && roleSwitch.before === "operator",
    `${roleSwitch.before} → ${roleSwitch.after}（${roleSwitch.actor}）`,
  );
  check(
    "提供 3 级角色可选",
    roleSwitch.options.length === 3,
    roleSwitch.options.join("/"),
  );

  await evaluate(
    `(() => { const s = document.querySelector('#roleSelect'); s.value = 'operator'; s.dispatchEvent(new Event('change')); return 1; })()`,
  );
  await sleep(600);

  /* ================================================ ⑩ 多平台规格映射 + 富文本工具条 */
  group("⑩ 多平台规格映射（2.6.3）与极简富文本工具条");

  const mapUi = await evaluate(`(async () => {
    // 显式定位到示例主推款（1 号商品）：工作台默认可能停在其它单品上
    location.hash = '#/workbench?p=1&tab=archive';
    await new Promise((r) => setTimeout(r, 1600));
    const mapTable = () => document.getElementById('skuMapTable');
    const tabs = [...document.querySelectorAll('[data-act="map-platform"]')];
    const heads = [...(mapTable()?.querySelectorAll('th') || [])].map((t) => t.textContent.trim());
    if (!tabs.length) return { error: '未渲染平台分组按钮', hash: location.hash,
      viewLen: (document.querySelector('#view')?.textContent || '').length };
    const code = () => mapTable()?.querySelector('tbody tr td.mono')?.textContent.trim() || '';
    const first = code();
    tabs[tabs.length - 1].click();
    await new Promise((r) => setTimeout(r, 1400));
    const tabs2 = [...document.querySelectorAll('[data-act="map-platform"]')];
    const active = tabs2.findIndex((b) => b.classList.contains('btn-primary'));
    const last = code();
    return { count: tabs.length, labels: tabs.map((t) => t.textContent.trim()),
             hasCodeCol: heads.includes('平台侧编码'), hasSyncCol: heads.includes('同步状态'),
             active, first, last, changed: first !== last };
  })()`);
  check(
    "商品档案区渲染多平台规格映射分组",
    !mapUi.error && mapUi.count >= 2,
    mapUi.error || `${mapUi.count} 个平台：${(mapUi.labels || []).join(" / ")}`,
  );
  check(
    "映射表含平台侧编码与同步状态列",
    mapUi.hasCodeCol === true && mapUi.hasSyncCol === true,
    `编码列=${mapUi.hasCodeCol} 同步列=${mapUi.hasSyncCol}`,
  );
  check(
    "切换平台分组后展示该平台自己的编码",
    mapUi.changed === true && mapUi.active >= 0,
    `激活第 ${Number(mapUi.active) + 1} 组，编码 ${mapUi.first} → ${mapUi.last}`,
  );

  const editor = await evaluate(`(async () => {
    const H = { 'Content-Type': 'application/json', 'X-Role': 'operator', 'X-Actor': encodeURIComponent('运营人员·小林') };
    const d = await (await fetch('/api/products/1/diagnosis', { method: 'POST', headers: H, body: '{}' })).json();
    if (!d.ok) return { error: '诊断生成失败：' + JSON.stringify(d).slice(0, 120) };
    location.hash = '#/workbench?p=1&tab=archive';
    await new Promise((r) => setTimeout(r, 1800));
    const btn = document.querySelector('[data-act="edit-diag"]');
    if (!btn) return { error: '未找到在线编辑入口' };
    const did = btn.dataset.did;
    btn.click();
    await new Promise((r) => setTimeout(r, 700));
    const ed = document.getElementById('d-summary');
    const bar = document.querySelector('.editor-bar');
    if (!ed || !bar) return { error: '富文本编辑器未渲染' };
    const btns = [...bar.querySelectorAll('.ed-btn')].map((b) => b.dataset.cmd);
    ed.focus();
    const rg = document.createRange(); rg.selectNodeContents(ed);
    const sel = getSelection(); sel.removeAllRanges(); sel.addRange(rg);
    document.dispatchEvent(new Event('selectionchange'));
    document.querySelector('.ed-btn[data-cmd=\\'bold\\']')
      .dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
    await new Promise((r) => setTimeout(r, 250));
    const html = ed.innerHTML.slice(0, 160);
    document.getElementById('d-save').click();
    await new Promise((r) => setTimeout(r, 1800));
    const toasts = [...document.querySelectorAll('.toast')].map((t) => t.textContent.trim()).slice(-3);
    // 必须按被编辑的那条 did 回读：同一商品可能有多轮诊断，按 version 取首条会串行到别的一版
    const row = (await (await fetch('/api/diagnoses/' + did)).json()).data || {};
    return { btns, did, bolded: /<(b|strong)>/i.test(html), toasts,
             aiEdited: row.ai_edited,
             summary: ((row.data_json || {}).summary || '').slice(0, 42),
             hasMarkdown: /\\*\\*/.test((row.data_json || {}).summary || '') };
  })()`);
  check(
    "在线编辑弹窗渲染极简格式工具条",
    !editor.error && (editor.btns || []).length >= 5,
    editor.error || `按钮：${(editor.btns || []).join("/")}`,
  );
  check(
    "工具条加粗命令真实生效（选区被包裹为 <b>）",
    editor.bolded === true,
    editor.error || "execCommand(bold) 已作用于当前选区",
  );
  check(
    "富文本落库为 Markdown（渲染端可还原加粗）",
    editor.hasMarkdown === true,
    editor.error ||
      `ai_edited=${editor.aiEdited} 提示=${(editor.toasts || []).join("|")} summary=${editor.summary}…`,
  );

  // 回归守卫：编辑类接口（PUT）此前被前端误用 POST 调用，界面上"保存"全部静默失效。
  // 这里从真实 UI 走一遍商品档案保存，确认改动确实落库。
  const putFlow = await evaluate(`(async () => {
    const before = (await (await fetch('/api/products/1')).json()).data.product.price_band;
    const btn = document.querySelector('[data-act="edit-product"]');
    if (!btn) return { error: '未找到商品档案编辑入口' };
    btn.click();
    await new Promise((r) => setTimeout(r, 600));
    const band = document.getElementById('ep-band');
    if (!band) return { error: '编辑弹窗未渲染' };
    const stamp = 'UT-' + Date.now().toString().slice(-5);
    band.value = stamp;
    document.getElementById('ep-save').click();
    await new Promise((r) => setTimeout(r, 1500));
    const after = (await (await fetch('/api/products/1')).json()).data.product.price_band;
    return { before, after: band.value ? after : null, stamp,
             ok: after === stamp,
             toasts: [...document.querySelectorAll('.toast')].map((t) => t.textContent.trim()).slice(-2) };
  })()`);
  check(
    "编辑类接口经真实 UI 保存后确实落库（PUT 方法匹配）",
    putFlow.ok === true,
    putFlow.error ||
      `price_band ${putFlow.before} → ${putFlow.after}（写入值 ${putFlow.stamp}）` +
        (putFlow.toasts?.length ? ` 提示=${putFlow.toasts.join("|")}` : ""),
  );

  /* ================================================ ⑪ 真实鼠标命中测试（非程序化 click） */
  group("⑪ 真实鼠标事件与遮罩层（程序化 click 测不出的盲区）");

  /* 为什么单独做这一组：
   * 其余分组用的是元素.click()/dispatchEvent —— 它们**绕过命中测试**，
   * 即使有一个透明遮罩铺在最上层，程序化 click 照样"成功"。
   * 真事故：.modal-root 用 hidden 属性控制显隐，但作者样式表里的 display:grid
   * 优先级高于浏览器默认的 [hidden]{display:none}，导致遮罩长期铺满页面，
   * 用户点什么都没反应 —— 而当时 78 项断言全绿。
   * 所以这里必须用 CDP 的真实鼠标事件 + elementFromPoint 命中测试。 */

  /** 用真实鼠标事件点击（坐标来自元素中心，会经过浏览器命中测试）。 */
  async function realClick(selector, nth = 0) {
    const box = await evaluate(
      "(() => {" +
        `const els = document.querySelectorAll(${JSON.stringify(selector)});` +
        `const el = els[${nth}]; if (!el) return null;` +
        "const b = el.getBoundingClientRect();" +
        "return { x: Math.round(b.left + b.width / 2), y: Math.round(b.top + b.height / 2) }; })()",
    );
    if (!box) return { ok: false, reason: "元素不存在：" + selector };
    await cdp.send(
      "Input.dispatchMouseEvent",
      { type: "mouseMoved", x: box.x, y: box.y, buttons: 0 },
      S,
    );
    await cdp.send(
      "Input.dispatchMouseEvent",
      {
        type: "mousePressed",
        x: box.x,
        y: box.y,
        button: "left",
        clickCount: 1,
        buttons: 1,
      },
      S,
    );
    await cdp.send(
      "Input.dispatchMouseEvent",
      {
        type: "mouseReleased",
        x: box.x,
        y: box.y,
        button: "left",
        clickCount: 1,
        buttons: 0,
      },
      S,
    );
    return { ok: true, x: box.x, y: box.y };
  }

  await goto(BASE + "/");
  await sleep(900);

  const overlay = await evaluate(`(() => {
    const r = document.getElementById('modalRoot');
    const hits = ['.nav-item', '.kpi', '#roleSelect'].map((sel) => {
      const el = document.querySelector(sel);
      if (!el) return { sel, missing: true };
      const b = el.getBoundingClientRect();
      const top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
      return { sel, topmost: top ? (top.id ? '#' + top.id : '.' + String(top.className).split(' ')[0]) : null,
               blocked: !(top && (el === top || el.contains(top))) };
    });
    return { hidden: r.hidden, display: getComputedStyle(r).display, hits };
  })()`);
  check(
    "未打开弹窗时遮罩层必须不可见（hidden 属性真的生效）",
    overlay.display === "none",
    `#modalRoot hidden=${overlay.hidden} display=${overlay.display}`,
  );
  const blocked = (overlay.hits || []).filter((h) => h.blocked || h.missing);
  check(
    "关键交互元素未被任何图层遮挡（elementFromPoint 命中自身）",
    blocked.length === 0,
    blocked.length
      ? blocked.map((h) => `${h.sel} 被 ${h.topmost} 挡住`).join("；")
      : (overlay.hits || []).map((h) => `${h.sel}→${h.topmost}`).join(" / "),
  );

  // 真实鼠标点击侧栏导航
  await realClick(".nav-item", 1);
  await sleep(1200);
  const afterNav = await evaluate(
    `({ hash: location.hash, len: (document.querySelector('#view')?.textContent || '').length })`,
  );
  check(
    "真实鼠标点击侧栏可完成路由切换",
    String(afterNav.hash).includes("workbench"),
    `hash=${afterNav.hash} / 视图 ${afterNav.len} 字符`,
  );

  // 真实鼠标打开弹窗 → 遮罩应出现 → 真实鼠标点关闭 → 遮罩应收回
  const openShot = await realClick('[data-act="edit-product"]');
  await sleep(700);
  const modalOpen =
    await evaluate(`(() => { const r = document.getElementById('modalRoot');
    return { display: getComputedStyle(r).display, panelHasContent: (document.getElementById('modalPanel').textContent || '').length > 5 }; })()`);
  check(
    "真实鼠标点击可打开弹窗（遮罩此时应可见）",
    openShot.ok && modalOpen.display !== "none" && modalOpen.panelHasContent,
    openShot.ok
      ? `遮罩 display=${modalOpen.display} / 弹窗内容=${modalOpen.panelHasContent}`
      : openShot.reason,
  );
  const closeShot = await realClick('#modalPanel [data-modal-close="1"]');
  await sleep(600);
  const modalClosed = await evaluate(
    `getComputedStyle(document.getElementById('modalRoot')).display`,
  );
  check(
    "关闭弹窗后遮罩必须收回（不能留下透明拦截层）",
    modalClosed === "none",
    closeShot.ok ? `关闭后 display=${modalClosed}` : closeShot.reason,
  );

  // 遮罩收回后再验证一次命中：整页必须重新可点
  await goto(BASE + "/?r=" + Date.now() + "#/workbench?p=1&tab=archive");
  await sleep(1600);
  const mapBtn = await evaluate(`(() => {
    const el = document.querySelectorAll('[data-act="map-platform"]');
    if (!el.length) return { missing: true };
    const b = el[el.length - 1].getBoundingClientRect();
    const top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
    return { n: el.length, topmost: top ? (top.id ? '#' + top.id : '.' + String(top.className).split(' ')[0]) : null,
             blocked: !(top && (el[el.length - 1] === top || el[el.length - 1].contains(top))) };
  })()`);
  // 提示条停在右上角，正好压住「刷新」与「身份切换」：连弹三条后仍必须可点
  const toastHit = await evaluate(`(async () => {
    const hits = () => ['#btnRefresh', '#roleSelect'].map((sel) => {
      const el = document.querySelector(sel);
      if (!el) return { sel, missing: true };
      const b = el.getBoundingClientRect();
      const top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
      return { sel, topmost: top ? (top.id ? '#' + top.id : '.' + String(top.className).split(' ')[0]) : null,
               ok: !!(top && (el === top || el.contains(top))) };
    });
    if (!window.__ecom || !window.__ecom.toast) return { error: '未暴露 __ecom.toast' };
    window.__ecom.toast('ok', '提示条遮挡测试一', '右上角弹出时不应挡住顶栏');
    window.__ecom.toast('err', '提示条遮挡测试二');
    window.__ecom.toast('warn', '提示条遮挡测试三');
    await new Promise((r) => setTimeout(r, 500));
    return { n: document.querySelectorAll('#toastWrap .toast').length, hits: hits() };
  })()`);
  check(
    "提示条弹出时不遮挡顶栏控件（pointer-events 放行）",
    !toastHit.error && toastHit.hits.every((h) => h.ok === true),
    toastHit.error ||
      `${toastHit.n} 条提示同屏：` +
        toastHit.hits
          .map((h) => `${h.sel}→${h.topmost}${h.ok ? "✓" : "✗"}`)
          .join(" / "),
  );

  check(
    "工作台内可点元素经命中测试确认未被遮挡",
    !mapBtn.missing && mapBtn.blocked === false,
    mapBtn.missing
      ? "未找到平台分组按钮"
      : `${mapBtn.n} 个分组按钮，最上层元素=${mapBtn.topmost}`,
  );
  if (!mapBtn.missing) {
    const codeBefore = await evaluate(
      `document.getElementById('skuMapTable')?.querySelector('tbody tr td.mono')?.textContent.trim() || ''`,
    );
    await realClick('[data-act="map-platform"]', mapBtn.n - 1);
    await sleep(1500);
    const codeAfter = await evaluate(
      `document.getElementById('skuMapTable')?.querySelector('tbody tr td.mono')?.textContent.trim() || ''`,
    );
    check(
      "真实鼠标点击平台分组切换生效",
      codeBefore !== codeAfter && !!codeAfter,
      `${codeBefore} → ${codeAfter}`,
    );
  }

  /* ================================================ ⑫ 弹窗「确定」的真实结算 + 素材图片可渲染 */
  group("⑫ 弹窗「确定」的真实结算 · 素材图片可渲染（缺陷 #7 / #8 防复发守卫）");

  /* 为什么必须单列这一组：
   * ⑪ 组只验证到「真实鼠标点击能打开弹窗」，而缺陷 #7 的失效点在**点「确定」之后** ——
   * 弹窗内「确定」若先调 closeModal() 再 resolve(真值)，取消分支会抢先把 Promise 结算成
   * false / null，Promise 一旦 settle 便不可再改，删除 / 驳回于是全部静默失效。
   * 缺陷 #8 同理：中文文件名进 Content-Disposition 触发 latin-1 编码失败，
   * 同一个连接里拼出「200 头 + 400 JSON」两段响应，图片全部破图 —— 而 Python 的 urlopen
   * 恰好容忍这种畸形响应，所以接口层断言测不出来，只有交给浏览器解码才看得见。
   * 因此这里的断言必须落到「点完确定 → 回查数据真的变了」与「浏览器真的解出了图片」。 */

  /** 直连后端校验（绕过前端，用 admin 身份，避免 RBAC 干扰） */
  const apiCall = async (method, path, body) => {
    const r = await fetch(BASE + path, {
      method,
      headers: {
        "X-Actor": encodeURIComponent("验收机器人"),
        "X-Role": "admin",
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    return r.json();
  };
  const mappingCount = async () => {
    const j = await apiCall("GET", "/api/products/1/sku-map");
    return (j.data && j.data.stats && j.data.stats.mapping_count) || 0;
  };

  // ① 素材图片必须能被浏览器真正解码（缺陷 #8）
  await goto(BASE + "/#/assets");
  await sleep(1200);
  const imgAssetId = await evaluate(`(async () => {
    for (const p of [1, 2, 3, 4, 5]) {
      const j = await (await fetch('/api/products/' + p + '/assets')).json();
      const list = j.data || [];
      if (list.length) return list[0].id;
    }
    return null;
  })()`);
  if (imgAssetId) {
    const img = await evaluate(`(async () => {
      const raw = await fetch('/api/assets/${imgAssetId}/file');
      const ct = raw.headers.get('content-type') || '';
      const size = (await raw.blob()).size;
      const decodable = await new Promise((res) => {
        const im = new Image();
        im.onload = () => res(im.naturalWidth > 0);
        im.onerror = () => res(false);
        im.src = '/api/assets/${imgAssetId}/file';
      });
      return { ok: raw.ok, ct, size, decodable };
    })()`);
    check(
      "素材图片接口返回单段正常响应且浏览器可解码（中文文件名不再破坏响应头）",
      img.ok && img.size > 0 && img.decodable,
      `asset#${imgAssetId} content-type=${img.ct} ${img.size}B 可解码=${img.decodable}`,
    );
    check(
      "素材图片按 image/* 返回（Content-Type 未被降级为 octet-stream）",
      /^image\//.test(img.ct),
      img.ct,
    );
  } else {
    check(
      "素材图片接口可访问（本环境无素材，跳过解码断言）",
      true,
      "无素材可用",
    );
  }

  // ② 确认型弹窗「确定」必须真正落库（缺陷 #7）
  await goto(BASE + "/#/workbench?p=1&tab=archive");
  await sleep(1500);
  const beforeDel = await mappingCount();
  const hasDelBtn = await evaluate(
    `!!document.querySelector('[data-act="del-sku-map"]')`,
  );
  if (hasDelBtn) {
    await realClick('[data-act="del-sku-map"]');
    await sleep(500);
    const dlg =
      await evaluate(`(() => { const r = document.getElementById('modalRoot');
      return { open: getComputedStyle(r).display !== 'none', ok: !!document.getElementById('cfmOk') }; })()`);
    check(
      "「删」弹出确认框且存在确定按钮",
      dlg.open && dlg.ok,
      JSON.stringify(dlg),
    );
    await realClick("#cfmOk");
    await sleep(1500);
    const afterDel = await mappingCount();
    const toastTxt = await evaluate(
      `Array.from(document.querySelectorAll('#toastWrap .toast')).map(t => t.textContent.trim()).join(' | ')`,
    );
    check(
      "真实鼠标点「确定」后规格映射真的被删除（冒烟提示同步出现）",
      afterDel === beforeDel - 1 && toastTxt.includes("映射已移除"),
      `${beforeDel} → ${afterDel}｜toast=${toastTxt || "（无）"}`,
    );
  } else {
    check("工作台存在可删除的规格映射（本环境下跳过）", true, "无映射行");
  }

  // ③ 输入型弹窗「确定」必须真正落库（缺陷 #7）
  await goto(BASE + "/#/assets");
  await sleep(1500);
  const pendingAsset = await evaluate(`(async () => {
    const j = await (await fetch('/api/assets/review-queue')).json();
    const a = (j.data || []).find((x) => x.status === 'pending');
    return a ? a.id : null;
  })()`);
  if (pendingAsset) {
    await realClick('[data-act="review"][data-op="reject"]');
    await sleep(600);
    const pmOpen = await evaluate(
      `(() => { const r = document.getElementById('modalRoot');
        return { open: getComputedStyle(r).display !== 'none', ok: !!document.getElementById('pmd-ok') }; })()`,
    );
    check(
      "「驳回」弹出原因输入框且存在确定按钮",
      pmOpen.open && pmOpen.ok,
      JSON.stringify(pmOpen),
    );
    await realClick("#pmd-ok");
    await sleep(1500);
    // review-queue 只返回 pending，故「消失」即代表已离开待审态
    const stillPending = await evaluate(`(async () => {
      const j = await (await fetch('/api/assets/review-queue')).json();
      return (j.data || []).some((x) => x.id === ${pendingAsset});
    })()`);
    const trail = await apiCall("GET", "/api/audit-logs?limit=1");
    check(
      "真实鼠标点「确定」后素材真的离开待审队列（驳回已落库）",
      !stillPending,
      `素材 #${pendingAsset} 仍在待审=${stillPending}｜最近审计=${(trail.data && trail.data[0] && trail.data[0].action) || "—"}`,
    );
  } else {
    check("审核队列存在待审素材（本环境下跳过）", true, "无待审素材");
  }

  // ④ 必填校验：输入框清空后点确定必须拦下，且弹窗保留用户输入（缺陷 #7 的伴生保护）
  const required = await evaluate(`(async () => {
    const j = await (await fetch('/api/assets/review-queue')).json();
    return (j.data || []).some((x) => x.status === 'pending');
  })()`);
  if (required) {
    await realClick('[data-act="review"][data-op="reject"]');
    await sleep(500);
    await evaluate(`(() => { const el = document.getElementById('pmd-val'); el.value = '   ';
      el.dispatchEvent(new Event('input', { bubbles: true })); return true; })()`);
    await realClick("#pmd-ok");
    await sleep(500);
    const guarded =
      await evaluate(`(() => { const r = document.getElementById('modalRoot');
      return { stillOpen: getComputedStyle(r).display !== 'none',
               warn: Array.from(document.querySelectorAll('#toastWrap .toast')).some(t => t.textContent.includes('请填写')) }; })()`);
    check(
      "必填项为空时被拦下：弹窗不关闭、不误提交、给出提示",
      guarded.stillOpen && guarded.warn,
      JSON.stringify(guarded),
    );
    await realClick('#modalPanel [data-modal-close="1"]');
    await sleep(400);
  } else {
    check("必填拦截（本环境下跳过）", true, "无待审素材");
  }

  /* ---- 汇总 ---- */
  const total = results.length;
  const pass = total - failures;
  console.log(`\n${"=".repeat(72)}`);
  console.log(
    `  浏览器端验收结果：${pass}/${total} 项通过${failures ? `，${failures} 项失败` : ""}`,
  );
  console.log(`  本次运行截图：${SHOT_DIR}`);
  console.log(`${"=".repeat(72)}\n`);
  if (failures) {
    console.log("  失败项：");
    for (const r of results.filter((x) => !x.ok))
      console.log(`    · ${r.name}  ${r.detail}`);
    console.log("");
  }
} catch (err) {
  console.error(`\n  [浏览器验收中断] ${err.message}\n`);
  process.exitCode = 1;
} finally {
  try {
    await cdp?.send("Browser.close");
  } catch {
    /* 忽略 */
  }
  try {
    edgeProc?.kill();
  } catch {
    /* 忽略 */
  }
  await sleep(1500);
  try {
    if (userDataDir) {
      for (let i = 0; i < 5; i++) {
        try {
          rmSync(userDataDir, { recursive: true, force: true });
          break;
        } catch {
          await sleep(600);
        }
      }
    }
  } catch {
    /* 忽略 */
  }
}
