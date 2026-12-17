/* 商品智能运营工作台：档案与诊断 / 创意与素材 / 投放与复盘 */
import {
  api,
  getData,
  postData,
  fmt,
  esc,
  renderMarkdown,
  state,
  toast,
  openModal,
  closeModal,
  confirmDialog,
  promptDialog,
  skeleton,
  emptyState,
  statusTag,
  LC,
  PSTATUS,
  TSTATUS,
  ASTATUS,
  CSTATUS,
  CAMSTATUS,
} from "../api.js";
import {
  priceScaleChart,
  groupedBarChart,
  comboChart,
  colors,
} from "../charts.js";

const TABS = [
  { key: "archive", label: "商品档案与竞品诊断", icon: "◈" },
  { key: "creative", label: "内容创意与素材生成", icon: "◐" },
  { key: "ops", label: "投放实验与经营复盘", icon: "◉" },
];

const STAGE_LABEL = {
  diagnosis: "智能诊断",
  creative: "创意方案",
  task: "异步素材",
  asset: "素材审核",
  campaign: "投放审批",
  metric: "数据回填",
  review: "闭环复盘",
};

const PLATFORMS = [
  "天猫",
  "抖音",
  "京东",
  "拼多多",
  "淘宝",
  "小红书",
  "快手",
  "其他",
];

/* ============================================================
   极简富文本编辑器（零第三方依赖）

   为什么用 execCommand：它是浏览器内置的富文本命令接口，虽被标准标记为
   "deprecated"，但 Chrome / Edge / Firefox / Safari 至今完整实现，
   本项目硬约束是「不引入任何第三方库」，自行实现选区管理与撤销栈代价过高。
   为什么存 Markdown 而不是 HTML：后端这些字段在别处（诊断看板、报告导出）
   一律按纯文本/Markdown 渲染，若存 HTML 会出现标签被转义后原样显示的问题。
   因此编辑期用富文本，落库前统一序列化为 Markdown，渲染端仍走 renderMarkdown。
   ============================================================ */
const EDITOR_BTNS = [
  { cmd: "bold", label: "B", title: "加粗", style: "font-weight:700" },
  { cmd: "italic", label: "I", title: "斜体", style: "font-style:italic" },
  { cmd: "insertUnorderedList", label: "• 列表", title: "无序列表" },
  { cmd: "insertOrderedList", label: "1. 列表", title: "有序列表" },
  { sep: true },
  { cmd: "removeFormat", label: "清格式", title: "清除格式" },
  { cmd: "undo", label: "↶ 撤销", title: "撤销" },
  { cmd: "redo", label: "↷ 重做", title: "重做" },
];

function editorBar(scope) {
  return `<div class="editor-bar" data-edscope="${esc(scope)}">${EDITOR_BTNS.map(
    (b) =>
      b.sep
        ? '<span class="ed-sep"></span>'
        : `<button type="button" class="ed-btn" data-cmd="${b.cmd}" title="${b.title}" ${b.style ? `style="${b.style}"` : ""}>${b.label}</button>`,
  ).join("")}</div>`;
}

/** 富文本编辑区：工具条 + contenteditable 主体。 */
function richEditor(id, html, minHeight = 90) {
  return `${editorBar(id)}<div class="re-body" id="${id}" contenteditable="true" style="min-height:${minHeight}px">${html}</div>`;
}

/** 把编辑区内容序列化为 Markdown（**加粗** / *斜体* / - 或 1. 列表）。 */
function editorToMarkdown(id) {
  const el = document.getElementById(id);
  if (!el) return "";
  const out = [];

  // 注意：样式标签既可能出现在元素的**后代**里，也可能**自己就是**那个标签
  // （execCommand('bold') 在纯文本编辑区上执行时，会把整段包成顶层 <b>）。
  // 因此这里必须"先给自己套壳、再拼子节点"，否则顶层的加粗会被静默丢掉。
  const tagged = (node) => {
    const tag = node.tagName ? node.tagName.toLowerCase() : "";
    const inner = walkInline(node);
    if (!inner.trim()) return inner;
    if (tag === "b" || tag === "strong") return `**${inner}**`;
    if (tag === "i" || tag === "em") return `*${inner}*`;
    return inner;
  };
  const walkInline = (node) => {
    let s = "";
    node.childNodes.forEach((n) => {
      if (n.nodeType === 3) {
        s += n.nodeValue;
        return;
      }
      if (n.nodeType !== 1) return;
      if (n.tagName.toLowerCase() === "br") {
        s += "\n";
        return;
      }
      s += tagged(n);
    });
    return s;
  };
  const walkList = (listEl, ordered, depth = 0) => {
    Array.from(listEl.children).forEach((li) => {
      let text = "";
      Array.from(li.childNodes).forEach((n) => {
        if (n.nodeType === 3) {
          text += n.nodeValue;
          return;
        }
        if (n.nodeType !== 1) return;
        if (["ul", "ol"].includes(n.tagName.toLowerCase())) return; // 嵌套列表单独递归
        text += tagged(n);
      });
      out.push(
        "  ".repeat(depth) +
          (ordered ? "1. " : "- ") +
          text.replace(/\n+$/, ""),
      );
      const nested = Array.from(li.children).find((n) =>
        ["ul", "ol"].includes(n.tagName.toLowerCase()),
      );
      if (nested)
        walkList(nested, nested.tagName.toLowerCase() === "ol", depth + 1);
    });
  };

  Array.from(el.children).forEach((child) => {
    const tag = child.tagName.toLowerCase();
    if (tag === "ul") {
      walkList(child, false);
      return;
    }
    if (tag === "ol") {
      walkList(child, true);
      return;
    }
    if (tag === "br") {
      out.push("");
      return;
    }
    const text = tagged(child).replace(/\n+$/, "");
    if (text.trim()) out.push(text);
  });
  // 兜底：编辑区里只有裸文本节点（没有任何元素子节点）时，上面的循环扫不到
  if (!out.length) {
    const text = walkInline(el).trim();
    if (text) out.push(text);
  }
  return out
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

/** 按行读取（用于「卖点」这类列表字段：自动去掉列表符号）。 */
function editorToLines(id) {
  return editorToMarkdown(id)
    .split("\n")
    .map((s) =>
      s
        .replace(/^\s*(?:[-*]|\d+\.)\s+/, "")
        .replace(/\*\*|\*/g, "")
        .trim(),
    )
    .filter(Boolean);
}

/* 记录最后一次落在可编辑区里的选区：点工具条按钮会让编辑区失焦，
   若不先保存选区，execCommand 就没有作用范围。 */
let _edRange = null;
document.addEventListener("selectionchange", () => {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount) return;
  const node = sel.anchorNode;
  const el = node && (node.nodeType === 1 ? node : node.parentElement);
  const editable = el && el.closest && el.closest('[contenteditable="true"]');
  if (editable) _edRange = sel.getRangeAt(0).cloneRange();
});

function _focusScope(scopeEl) {
  const first = scopeEl.querySelector('[contenteditable="true"]') || scopeEl;
  first.focus();
  const r = document.createRange();
  r.selectNodeContents(first);
  r.collapse(false);
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(r);
  _edRange = r.cloneRange();
}

document.addEventListener("mousedown", (e) => {
  const btn = e.target.closest && e.target.closest(".ed-btn");
  if (!btn) return;
  // 关键：阻止默认行为，别让按钮抢走焦点，否则选区丢失、命令无处生效
  e.preventDefault();
  const bar = btn.closest("[data-edscope]");
  const scopeEl = bar && document.getElementById(bar.dataset.edscope);
  if (!scopeEl) return;
  const inScope = _edRange && scopeEl.contains(_edRange.startContainer);
  if (!inScope) _focusScope(scopeEl);
  else {
    const s = window.getSelection();
    s.removeAllRanges();
    s.addRange(_edRange);
  }
  document.execCommand(btn.dataset.cmd, false, null);
  const sel = window.getSelection();
  if (sel.rangeCount) _edRange = sel.getRangeAt(0).cloneRange();
  // 回写工具条按钮的高亮态
  bar.querySelectorAll(".ed-btn").forEach((b) => {
    let on = false;
    try {
      on = document.queryCommandState(b.dataset.cmd);
    } catch {
      on = false;
    }
    b.classList.toggle("on", !!on);
  });
  scopeEl.dispatchEvent(new Event("input", { bubbles: true }));
});

let ctxData = null; // 当前商品全量上下文
let pollTimer = null;
let editing = {}; // 正在编辑的创意 id 集合

export async function render(root, { query, refresh }) {
  const products = await getData("/api/products");
  if (!products.length) {
    root.innerHTML = `<div class="panel"><div class="panel-body">${emptyState("还没有商品", "请先在大盘页录入商品，或通过导入中心批量导入")}</div></div>`;
    return;
  }
  const pid = Number(query.get("p")) || state.productId || products[0].id;
  state.productId = pid;
  const tab = query.get("tab") || state.wbTab || "archive";
  state.wbTab = tab;

  root.innerHTML = skeleton("正在加载单品运营上下文…");
  await loadAll(pid);

  root.innerHTML = shell(products, pid, tab);
  bind(root, { pid, tab, refresh, products });
  stopPoll();
  if (tab === "creative") startPoll(pid, refresh);
}

async function loadAll(pid) {
  const [
    detail,
    timeline,
    diagnoses,
    creatives,
    tasks,
    assets,
    campaigns,
    metricsSummary,
  ] = await Promise.all([
    getData(`/api/products/${pid}`),
    getData(`/api/products/${pid}/timeline`),
    getData(`/api/products/${pid}/diagnoses`),
    getData(`/api/products/${pid}/creatives`),
    getData(`/api/products/${pid}/tasks`),
    getData(`/api/products/${pid}/assets`),
    getData(`/api/products/${pid}/campaigns`),
    getData(`/api/products/${pid}/metrics/summary`),
  ]);
  ctxData = {
    ...detail,
    timeline,
    diagnoses,
    creatives,
    tasks,
    assets,
    campaigns,
    metricsSummary,
    reviews: await getData(`/api/products/${pid}/reviews`),
  };
}

/* ============================================================
   外壳
   ============================================================ */
function shell(products, pid, tab) {
  const d = ctxData;
  const p = d.product;
  return `
  <div class="row" style="gap:12px;margin-bottom:14px">
    <div class="row tight">
      <span class="small muted">当前单品</span>
      <select id="prodSelect" style="min-width:290px">
        ${products
          .map(
            (x) => `<option value="${x.id}" ${x.id === pid ? "selected" : ""}>
          ${esc(fmt.text(x.title, 30))}｜${esc(x.shop_name || "")}｜${LC[x.lifecycle] || ""}</option>`,
          )
          .join("")}
      </select>
    </div>
    <span class="tag ${p.status === "on_sale" ? "tag-success" : "tag-warn"}">${PSTATUS[p.status] || p.status}</span>
    <span class="tag tag-purple">${LC[p.lifecycle] || p.lifecycle}</span>
    <span class="tag tag-plain">${esc(p.platform)} · ${esc(p.shop_name)}</span>
    <div class="spacer"></div>
    ${stageFlow(d.timeline)}
  </div>

  <div class="workbench">
    <div>${leftRail()}</div>
    <div>
      <div class="panel">
        <div class="tabs">
          ${TABS.map(
            (
              t,
            ) => `<div class="tab ${t.key === tab ? "active" : ""}" data-act="tab" data-tab="${t.key}">
            <span>${t.icon}</span>${t.label}
            <span class="cnt">${tabCount(t.key)}</span></div>`,
          ).join("")}
        </div>
        <div id="tabBody">${tabBody(tab)}</div>
      </div>
    </div>
  </div>`;
}

function tabCount(key) {
  const d = ctxData;
  if (key === "archive") return d.diagnoses.length;
  if (key === "creative") return d.creatives.length + d.assets.length;
  return (
    d.campaigns.length +
    (d.metricsSummary.series?.length || 0) +
    d.reviews.length
  );
}

function stageFlow(timeline) {
  const has = {};
  timeline.events.forEach((e) => {
    has[e.stage] = true;
  });
  const order = [
    "diagnosis",
    "creative",
    "task",
    "asset",
    "campaign",
    "metric",
    "review",
  ];
  return `<div class="stage-flow">
    ${order
      .map(
        (s, i) => `<span class="stage-node ${has[s] ? "has" : ""}">
      ${has[s] ? "✓" : "○"} ${STAGE_LABEL[s]}</span>${i < order.length - 1 ? '<span class="stage-arrow">→</span>' : ""}`,
      )
      .join("")}
  </div>`;
}

/* ---------------- 左栏 ---------------- */
function leftRail() {
  const d = ctxData;
  const p = d.product;
  const points = p.selling_points || [];
  const warn = d.skus.filter((s) => s.warning !== "ok");
  return `
  <div class="panel">
    <div class="panel-head"><h3>商品档案</h3>
      <button class="btn btn-xs" data-act="edit-product">编辑</button></div>
    <div class="panel-body">
      <div style="font-weight:650;font-size:13.5px;line-height:1.5">${esc(p.title)}</div>
      <div class="small muted mt8">${esc(p.category || "未分类")} · ${esc(p.brand || "—")} · ${esc(p.season || "—")}</div>
      <div class="grid g2f mt12" style="gap:8px">
        <div><div class="small muted">在售价</div><div style="font-weight:700">${fmt.money(p.sell_price)}</div></div>
        <div><div class="small muted">吊牌价</div><div style="font-weight:600">${fmt.money(p.list_price)}</div></div>
        <div><div class="small muted">价格带</div><div style="font-weight:600">${esc(p.price_band || "—")}</div></div>
        <div><div class="small muted">主推 SKU</div><div class="mono">${esc(p.main_sku || "—")}</div></div>
      </div>
      <div class="mt12 small muted">目标人群</div>
      <div class="small">${esc(p.target_audience || "—")}</div>
      <div class="mt12 small muted">核心卖点（${points.length}）</div>
      <div class="chip-list mt8">${points.map((x) => `<span class="tag tag-plain">${esc(fmt.text(x, 16))}</span>`).join("") || '<span class="small muted">未填写</span>'}</div>
    </div>
  </div>

  <div class="panel">
    <div class="panel-head"><h3>多规格 SKU <span class="sub">${d.skus.length} 个</span></h3>
      <button class="btn btn-xs" data-act="edit-sku">维护</button></div>
    <div class="panel-body tight scroll-y">
      <table class="tbl"><thead><tr><th>规格</th><th class="num">库存</th><th>状态</th></tr></thead><tbody>
        ${d.skus
          .map(
            (s) => `<tr>
          <td><div class="mono" style="font-size:11px">${esc(s.sku_code)}</div>
              <div class="small muted">${esc(s.spec_name)}:${esc(s.spec_value)}</div></td>
          <td class="num">${s.stock}<div class="small muted">安全 ${s.safety_stock}</div></td>
          <td>${
            s.warning === "out_of_stock"
              ? '<span class="tag tag-danger">断货</span>'
              : s.warning === "low"
                ? '<span class="tag tag-warn">偏低</span>'
                : '<span class="tag tag-success">正常</span>'
          }</td>
        </tr>`,
          )
          .join("")}
      </tbody></table>
      ${warn.length ? `<div class="note danger mt8 small">${warn.length} 个 SKU 需补货，其中断货 ${d.skus.filter((s) => s.warning === "out_of_stock").length} 个</div>` : ""}
    </div>
  </div>

  <div class="panel">
    <div class="panel-head"><h3>对标竞品 <span class="sub">${d.competitors.length} 条</span></h3>
      <button class="btn btn-xs" data-act="add-competitor">+ 录入</button></div>
    <div class="panel-body tight scroll-y">
      ${
        d.competitors.length
          ? d.competitors
              .map(
                (c) => `
        <div class="list-row">
          <div class="lr-main">
            <div class="lr-title">${esc(fmt.text(c.title, 20))}</div>
            <div class="lr-sub">${esc(c.platform)} · ${esc(c.shop_name)} · 月销 ${fmt.num(c.monthly_sales)}</div>
            <div class="row tight mt8">
              <span class="tag ${c.price < p.sell_price ? "tag-danger" : "tag-plain"}">¥${c.price}</span>
              <span class="tag tag-plain">★ ${c.rating}</span>
              ${(c.weak_points || [])
                .slice(0, 1)
                .map(
                  (w) =>
                    `<span class="tag tag-warn">${esc(fmt.text(w, 12))}</span>`,
                )
                .join("")}
            </div>
          </div>
          <div class="lr-acts"><button class="btn btn-xs" data-act="edit-competitor" data-cid="${c.id}">改</button></div>
        </div>`,
              )
              .join("")
          : emptyState("还没有竞品", "录入竞品后才能做对标诊断")
      }
    </div>
  </div>

  <div class="panel">
    <div class="panel-head"><h3>全链路时间线</h3><span class="tag tag-plain">${d.timeline.events.length} 条</span></div>
    <div class="panel-body scroll-y" style="max-height:300px">
      <div class="timeline">
        ${
          d.timeline.events
            .slice()
            .reverse()
            .map(
              (e) => `
          <div class="tl-item ${["approved", "adopted", "succeeded", "executed", "published", "recorded"].includes(e.status) ? "done" : ""}">
            <div class="tl-title">${esc(e.title)}</div>
            <div class="tl-meta">${fmt.date(e.at)} · [${STAGE_LABEL[e.stage] || e.stage}] ${esc(e.status)}</div>
          </div>`,
            )
            .join("") || '<div class="small muted">暂无记录</div>'
        }
      </div>
    </div>
  </div>`;
}

/* ============================================================
   Tab 分发
   ============================================================ */
function tabBody(tab) {
  if (tab === "archive") return archiveTab();
  if (tab === "creative") return creativeTab();
  return opsTab();
}

/* ---------------- Tab 1：档案与诊断 ---------------- */
function archiveTab() {
  const d = ctxData;
  const p = d.product;
  const diag = d.diagnoses[0];
  const dj = diag?.data_json;

  return `<div class="panel-body">
    <div class="row">
      <button class="btn btn-primary" data-act="gen-diagnosis">${diag ? "重新生成诊断" : "生成结构化商品诊断"}</button>
      ${
        diag
          ? `<span class="tag tag-plain">当前版本 v${diag.version}</span>
        <span class="tag tag-plain">引擎 ${esc(dj._engine || "—")}</span>
        <span class="tag ${diag.status === "adopted" ? "tag-success" : "tag-plain"}">${diag.status === "adopted" ? "已采纳" : diag.status}</span>
        ${diag.ai_edited ? '<span class="tag tag-warn">人工修改过</span>' : ""}
        <button class="btn btn-sm" data-act="edit-diag" data-did="${diag.id}">在线编辑</button>
        ${diag.status !== "adopted" ? `<button class="btn btn-ok btn-sm" data-act="adopt-diag" data-did="${diag.id}">采纳为有效版本</button>` : ""}`
          : ""
      }
      <div class="spacer"></div>
      <button class="btn btn-sm" data-act="preview-context">查看 Agent 上下文</button>
    </div>

    <div class="mt16">
      <div class="row"><div class="k-label muted small">规格本体（平台无关的基准价 / 总库存）</div><div class="spacer"></div>
        <button class="btn btn-xs" data-act="edit-sku">维护规格与库存</button></div>
      <div class="tbl-scroll mt8"><table class="tbl">
        <thead><tr><th>SKU 编码</th><th>规格名</th><th>规格值</th><th class="num">价格</th><th class="num">库存</th><th class="num">安全库存</th><th>库存状态</th></tr></thead>
        <tbody>${d.skus
          .map(
            (s) => `<tr>
          <td class="mono">${esc(s.sku_code)}</td><td>${esc(s.spec_name)}</td><td>${esc(s.spec_value)}</td>
          <td class="num">${fmt.money(s.price)}</td><td class="num">${s.stock}</td><td class="num">${s.safety_stock}</td>
          <td>${s.warning === "out_of_stock" ? '<span class="tag tag-danger">断货</span>' : s.warning === "low" ? '<span class="tag tag-warn">低于安全库存</span>' : '<span class="tag tag-success">正常</span>'}</td>
        </tr>`,
          )
          .join("")}</tbody></table></div>
    </div>

    ${skuMapBlock()}

    <div class="mt16">
      <div class="row"><div class="k-label muted small">竞品对比明细</div><div class="spacer"></div>
        <button class="btn btn-xs" data-act="add-competitor">+ 录入竞品</button></div>
      <div class="tbl-scroll mt8">${competitorTable(p)}</div>
    </div>

    ${diag ? diagnosisBoard(diag) : `<div class="mt16">${emptyState("尚未生成商品诊断", "点击上方按钮，Agent 将结合商品数据、竞品数据、经营数据与知识库方法论输出结构化诊断")}</div>`}
  </div>`;
}

function syncTag(s) {
  return (
    {
      synced: '<span class="tag tag-success">已同步</span>',
      pending: '<span class="tag tag-warn">待同步</span>',
      failed: '<span class="tag tag-danger">同步失败</span>',
      offline: '<span class="tag tag-plain">已下架</span>',
    }[s] || `<span class="tag tag-plain">${esc(s)}</span>`
  );
}

function moneyDelta(v) {
  const n = Number(v) || 0;
  if (Math.abs(n) < 0.005) return '<span class="flat">持平</span>';
  const cls = n > 0 ? "up" : "down";
  return `<span class="${cls}">${n > 0 ? "+" : "-"}¥${Math.abs(n).toFixed(2)}</span>`;
}

/* 多平台规格映射：同一规格在各平台侧的编码 / 售价 / 可售库存 / 同步状态 */
function skuMapBlock() {
  const m = ctxData.sku_map || { platforms: [], groups: {}, stats: {} };
  const st = m.stats || {};
  if (!m.platforms.length) {
    return `<div class="mt16">${emptyState("尚未配置多平台规格映射", "点击「新增映射」把规格挂到天猫 / 抖音 / 京东等平台，填写各平台侧的商品编码与分仓库存")}</div>`;
  }
  const cur =
    state.mapPlatform && m.platforms.includes(state.mapPlatform)
      ? state.mapPlatform
      : m.platforms[0];
  const rows = m.groups[cur] || [];
  return `<div class="mt16">
    <div class="row">
      <div class="k-label muted small">多平台规格映射</div>
      <span class="tag tag-plain">${st.platform_count || 0} 个平台</span>
      <span class="tag tag-plain">${st.mapping_count || 0} 条映射 / ${st.sku_count || 0} 个规格</span>
      ${st.synced ? `<span class="tag tag-success">已同步 ${st.synced}</span>` : ""}
      ${st.pending ? `<span class="tag tag-warn">待同步 ${st.pending}</span>` : ""}
      ${st.failed ? `<span class="tag tag-danger">失败 ${st.failed}</span>` : ""}
      ${st.offline ? `<span class="tag tag-plain">已下架 ${st.offline}</span>` : ""}
      <div class="spacer"></div>
      <button class="btn btn-xs" data-act="sync-sku-map">同步全部待同步</button>
      <button class="btn btn-xs" data-act="add-sku-map">+ 新增映射</button>
    </div>
    <div class="row mt8" style="gap:6px">
      ${m.platforms.map((p) => `<button class="btn btn-xs ${p === cur ? "btn-primary" : ""}" data-act="map-platform" data-p="${esc(p)}">${esc(p)} · ${(m.groups[p] || []).length}</button>`).join("")}
    </div>
    <div class="tbl-scroll mt8"><table class="tbl" id="skuMapTable">
      <thead><tr><th>规格</th><th>平台侧编码</th><th class="num">平台售价</th><th class="num">与基准价差</th>
        <th class="num">平台库存</th><th>同步状态</th><th>最近同步</th><th></th></tr></thead>
      <tbody>${rows
        .map(
          (r) => `<tr>
        <td>${esc(r.spec_value || r.spec_name)}<div class="small muted mono">${esc(r.sku_code)}</div></td>
        <td class="mono">${esc(r.platform_sku_code)}</td>
        <td class="num">${fmt.money(r.platform_price)}</td>
        <td class="num">${moneyDelta(r.price_diff)}</td>
        <td class="num">${r.platform_stock}
          ${
            r.stock_warning === "out_of_stock"
              ? '<span class="tag tag-danger">断货</span>'
              : r.stock_warning === "low"
                ? '<span class="tag tag-warn">偏低</span>'
                : ""
          }</td>
        <td>${syncTag(r.sync_status)}</td>
        <td class="small muted">${esc(r.last_sync_at ? String(r.last_sync_at).slice(0, 16) : "—")}</td>
        <td class="num"><button class="btn btn-xs" data-act="edit-sku-map" data-mid="${r.id}">改</button>
          <button class="btn btn-xs btn-danger" data-act="del-sku-map" data-mid="${r.id}">删</button></td>
      </tr>`,
        )
        .join("")}</tbody></table></div>
    <div class="note info mt8 small">同一规格在各平台的编码、活动价与分仓库存均可能不同。平台侧推送需官方开放平台授权；本项目不保存任何平台明文凭据，此处只维护映射关系与本地同步状态。</div>
  </div>`;
}

function competitorTable(p) {
  const list = ctxData.competitors;
  if (!list.length) return emptyState("还没有竞品数据");
  return `<table class="tbl">
    <thead><tr><th>平台 / 店铺</th><th>竞品标题</th><th class="num">价格</th><th class="num">价差</th>
      <th class="num">月销</th><th class="num">评分</th><th>核心参数</th><th>公开评价痛点</th><th></th></tr></thead>
    <tbody>${list
      .map((c) => {
        const diff = p.sell_price
          ? ((c.price - p.sell_price) / p.sell_price) * 100
          : 0;
        return `<tr>
        <td><div>${esc(c.platform)}</div><div class="small muted">${esc(fmt.text(c.shop_name, 12))}</div></td>
        <td style="max-width:210px">${esc(fmt.text(c.title, 28))}</td>
        <td class="num">${fmt.money(c.price)}</td>
        <td class="num">${fmt.delta(diff)}</td>
        <td class="num">${fmt.num(c.monthly_sales)}</td>
        <td class="num">${c.rating}</td>
        <td class="small">${
          Object.entries(c.params_json || {})
            .map(
              ([k, v]) =>
                `<span class="tag tag-plain" style="margin:1px">${esc(k)}:${esc(v)}</span>`,
            )
            .join("") || "—"
        }</td>
        <td class="small">${(c.weak_points || []).map((w) => `<span class="tag tag-warn" style="margin:1px">${esc(fmt.text(w, 14))}</span>`).join("") || "—"}</td>
        <td class="num"><button class="btn btn-xs" data-act="edit-competitor" data-cid="${c.id}">改</button>
          <button class="btn btn-xs btn-danger" data-act="del-competitor" data-cid="${c.id}">删</button></td>
      </tr>`;
      })
      .join("")}</tbody></table>`;
}

function diagnosisBoard(diag) {
  const dj = diag.data_json;
  const aud = dj.target_audience || {};
  const pa = dj.price_analysis || {};
  const matrix = dj.selling_point_matrix || [];
  const blockers = dj.conversion_blockers || [];
  const actions = dj.optimization_actions || [];
  const refs = diag.rag_refs || [];
  const trace = diag.trace_json || [];

  const scoreColor = {
    strong: "tag-success",
    medium: "tag-warn",
    weak: "tag-plain",
    opportunity: "tag-primary",
  };
  const scoreLabel = {
    strong: "强主张",
    medium: "中等",
    weak: "弱",
    opportunity: "竞品缺口机会",
  };

  return `<div class="panel mt16">
    <div class="panel-head"><h3>AI 商品诊断看板 <span class="sub">v${diag.version} · 置信度 ${dj.confidence ?? "—"} · 数据范围 竞品${dj.data_scope?.competitors ?? 0}/SKU${dj.data_scope?.skus ?? 0}/数据${dj.data_scope?.metrics_periods ?? 0}期/知识${dj.data_scope?.kb_chunks_used ?? 0}片</span></h3>
      <span class="tag tag-plain">${fmt.date(diag.created_at)}</span></div>
    <div class="panel-body">
      <div class="quote md-preview">${renderMarkdown(dj.summary || "")}</div>

      <div class="grid g2 mt16">
        <div>
          <div class="k-label muted small">① 目标客群画像</div>
          <div class="mt8" style="font-weight:600">${esc(aud.persona || "—")}</div>
          <div class="small muted mt8">${esc(aud.age_range || "")} · ${esc(aud.city_tier || "")} · ${esc(aud.consumption_power || "")}</div>
          <div class="small muted mt12">核心痛点</div>
          <div class="chip-list mt8">${(aud.pain_points || []).map((x) => `<span class="tag tag-danger">${esc(x)}</span>`).join("") || "—"}</div>
          <div class="small muted mt12">使用场景</div>
          <div class="chip-list mt8">${(aud.scenarios || []).map((x) => `<span class="tag tag-teal">${esc(x)}</span>`).join("") || "—"}</div>
          <div class="small muted mt12">决策因素</div>
          <div class="chip-list mt8">${(aud.decision_factors || []).map((x) => `<span class="tag tag-plain">${esc(x)}</span>`).join("") || "—"}</div>
        </div>
        <div>
          <div class="k-label muted small">② 价格带竞争力</div>
          <div class="mt8 small">${esc(pa.conclusion || "—")}</div>
          <div class="mt12">${priceScaleChart({
            selfPrice: pa.self_price,
            band: pa.band,
            competitors: pa.competitor_prices || [],
          })}</div>
          <div class="note info mt12 small"><b>定价建议：</b>${esc(pa.suggestion || "—")}</div>
        </div>
      </div>

      <div class="mt16">
        <div class="k-label muted small">③ 核心卖点矩阵</div>
        <div class="tbl-scroll mt8"><table class="tbl">
          <thead><tr><th>序号</th><th>卖点</th><th>强度</th><th>证据</th><th>竞品对标</th><th>使用建议</th></tr></thead>
          <tbody>${matrix
            .map(
              (m) => `<tr>
            <td>${m.priority}</td>
            <td style="max-width:230px">${esc(m.point)}</td>
            <td><span class="tag ${scoreColor[m.strength] || "tag-plain"}">${scoreLabel[m.strength] || m.strength}</span></td>
            <td class="small" style="max-width:230px">${esc(m.evidence || "—")}</td>
            <td class="small" style="max-width:230px">${esc(m.competitor_gap || "—")}</td>
            <td class="small" style="max-width:230px">${esc(m.advice || "—")}</td>
          </tr>`,
            )
            .join("")}</tbody></table></div>
      </div>

      <div class="grid g2 mt16">
        <div>
          <div class="k-label muted small">④ 转化卡点诊断（${blockers.length}）</div>
          <div class="mt8">
            ${blockers
              .map(
                (b) => `<div class="mini-card" style="margin-bottom:9px">
              <div class="mc-head">
                <div class="mc-title">${esc(b.blocker)}</div>
                <span class="tag ${b.impact === "high" ? "tag-danger" : b.impact === "medium" ? "tag-warn" : "tag-plain"}">${b.impact.toUpperCase()}</span>
              </div>
              <div class="mc-body">
                <div><b>证据：</b>${esc(b.evidence)}</div>
                <div style="margin-top:5px"><b>修复：</b>${esc(b.fix)}</div>
              </div></div>`,
              )
              .join("")}
          </div>
        </div>
        <div>
          <div class="k-label muted small">⑤ 优化方向与行动项</div>
          <div class="mt8">
            ${actions
              .map(
                (a) => `<div class="mini-card" style="margin-bottom:9px">
              <div class="mc-head"><div class="mc-title">${esc(a.action)}</div>
                <span class="tag ${a.priority === "P0" ? "tag-danger" : a.priority === "P1" ? "tag-warn" : "tag-plain"}">${esc(a.priority)}</span></div>
              <div class="mc-body"><div class="small muted">驱动：${esc(a.driver || "—")}</div>
              <div class="small">预期：${esc(a.expected || "—")}</div></div></div>`,
              )
              .join("")}
          </div>
        </div>
      </div>

      <div class="grid g2 mt16">
        <div class="panel">
          <div class="panel-head"><h3 style="font-size:13px">⑥ RAG 知识库引用 <span class="sub">BM25 + 向量混合检索</span></h3></div>
          <div class="panel-body scroll-y">
            ${
              refs.length
                ? refs
                    .map(
                      (r, i) => `<div class="list-row">
              <div class="lr-main">
                <div class="lr-title">[K${i + 1}] ${esc(r.title)} <span class="tag tag-plain">${esc(r.category)}</span></div>
                <div class="lr-sub">${esc(r.excerpt || "")}</div>
              </div>
              <span class="tag tag-primary">${r.score}</span>
            </div>`,
                    )
                    .join("")
                : '<div class="small muted">无引用</div>'
            }
          </div>
        </div>
        <div class="panel">
          <div class="panel-head"><h3 style="font-size:13px">⑦ Agent 执行轨迹 <span class="sub">可审计</span></h3></div>
          <div class="panel-body scroll-y">
            <div class="timeline">
              ${
                trace
                  .map(
                    (s) => `<div class="tl-item done">
                <div class="tl-title">${s.seq}. [${esc(s.step)}] ${esc(s.action)}</div>
                <div class="tl-meta">${esc(s.detail)} · ${s.elapsed_ms}ms</div>
              </div>`,
                  )
                  .join("") || '<div class="small muted">无轨迹</div>'
              }
            </div>
          </div>
        </div>
      </div>

      ${
        (dj.compliance_issues || []).length
          ? `<div class="note danger mt16">
        <b>合规自检命中 ${dj.compliance_issues.length} 条风险项</b>
        <ul style="margin:6px 0 0 18px">${dj.compliance_issues.map((i) => `<li>[${i.rule}] 命中「${esc(i.hit)}」 → ${esc(i.suggest)}</li>`).join("")}</ul>
      </div>`
          : `<div class="note ok mt16">合规自检通过：未命中绝对化用语 / 承诺性表述 / 指名竞品</div>`
      }
    </div>
  </div>`;
}

/* ---------------- Tab 2：创意与素材 ---------------- */
function creativeTab() {
  const d = ctxData;
  const imgs = d.creatives.filter((c) => c.kind === "main_image");
  const vids = d.creatives.filter((c) => c.kind === "video_script");
  const active = d.tasks.filter(
    (t) => t.status === "pending" || t.status === "running",
  );

  return `<div class="panel-body">
    <div class="row">
      <button class="btn btn-primary" data-act="gen-creatives">生成创意方案（主图 + 分镜脚本）</button>
      <button class="btn" data-act="batch-gen">一键发起已采纳方案的异步生成任务</button>
      <div class="spacer"></div>
      <span class="tag tag-plain">主图 ${imgs.length} · 脚本 ${vids.length}</span>
      ${active.length ? `<span class="tag tag-primary"><i class="st-dot st-running"></i>进行中 ${active.length}</span>` : ""}
    </div>

    <div class="mt16">
      <div class="row"><div class="k-label muted small">主图方案（≥3 组差异化方向）</div><div class="spacer"></div>
        <span class="small muted">点击文案可直接在线编辑，改完点「保存修改」</span></div>
      <div class="card-grid mt8">
        ${imgs.length ? imgs.map((c) => mainImageCard(c)).join("") : emptyState("暂无主图方案", "先完成商品诊断，再点击上方按钮生成")}
      </div>
    </div>

    <div class="mt16">
      <div class="k-label muted small">短视频带货分镜脚本（≥3 套结构化脚本）</div>
      <div class="mt8">${vids.length ? vids.map((c) => videoScriptCard(c)).join("") : emptyState("暂无脚本")}</div>
    </div>

    <div class="panel mt16">
      <div class="panel-head"><h3>生成任务状态时间线 <span class="sub">异步队列 · 轮询/事件流实时回传</span></h3>
        <span class="tag tag-plain">共 ${d.tasks.length} 个任务</span></div>
      <div class="panel-body tight" id="taskPanel">${taskList(d.tasks)}</div>
    </div>

    <div class="panel mt16">
      <div class="panel-head"><h3>商品素材库 <span class="sub">审核 · 打标 · 归档</span></h3>
        <span class="tag tag-plain">${d.assets.length} 个文件</span></div>
      <div class="panel-body">
        <div class="card-grid">${d.assets.length ? d.assets.map((a) => assetCard(a)).join("") : emptyState("暂无素材", "发起生成任务后素材会自动落入素材库")}</div>
      </div>
    </div>
  </div>`;
}

function mainImageCard(c) {
  const j = c.content_json || {};
  const isEditing = editing[c.id];
  const task = ctxData.tasks.find((t) => t.creative_id === c.id);
  const asset =
    task && task.status === "succeeded"
      ? ctxData.assets.find((a) => a.task_id === task.id && a.kind === "image")
      : null;
  const issues = j.compliance_issues || [];
  return `<div class="mini-card">
    <div class="mc-head">
      <div class="mc-title">${esc(j.headline || c.title)}</div>
      <span class="tag ${c.status === "adopted" ? "tag-success" : c.status === "archived" ? "tag-plain" : "tag-primary"}">${CSTATUS[c.status] || c.status}</span>
    </div>
    <div class="small muted mt8">方向：${esc(j.direction || c.direction || "—")} · 版式：${esc(j.layout || "—")}</div>
    <div class="mc-body">
      ${
        asset
          ? `<a href="/api/assets/${asset.id}/file" target="_blank" class="asset-thumb"><img src="/api/assets/${asset.id}/file" alt="预览" /></a>`
          : `<div class="asset-thumb" style="display:grid;place-items:center;color:var(--muted);font-size:11.5px">未生成素材</div>`
      }
      <div class="mt8">副文案：<span ${isEditing ? 'contenteditable="true"' : ""} data-edit="sub_copy" data-cid="${c.id}">${esc(j.sub_copy || "—")}</span></div>
      <div class="mt8">卖点角标：
        <span class="chip-list">${(j.badges || []).map((b) => `<span class="tag tag-teal">${esc(b)}</span>`).join("") || "—"}</span></div>
      <div class="mt8 small muted">视觉：${esc(j.visual_hint || "—")}</div>
      <div class="mt8 small muted">撬动指标：${esc(j.target_metric || "—")}</div>
      <div class="mt8 small"><b>依据：</b>${esc(j.why_this || "—")}</div>
    </div>
    <div class="mc-foot">
      <button class="btn btn-xs btn-primary" data-act="gen-task" data-cid="${c.id}" data-type="image">${task && task.status === "succeeded" ? "重新生成" : "生成主图"}</button>
      <button class="btn btn-xs" data-act="toggle-edit" data-cid="${c.id}">${isEditing ? "取消编辑" : "在线编辑"}</button>
      ${isEditing ? `<button class="btn btn-xs btn-ok" data-act="save-creative" data-cid="${c.id}">保存修改</button>` : ""}
      ${c.status !== "adopted" ? `<button class="btn btn-xs btn-ok" data-act="adopt-creative" data-cid="${c.id}">采纳</button>` : ""}
      ${c.status !== "archived" ? `<button class="btn btn-xs" data-act="archive-creative" data-cid="${c.id}">归档</button>` : ""}
      ${issues.length ? `<span class="tag tag-danger" title="${esc(issues.map((i) => i.rule + ":" + i.hit).join("；"))}">合规 ${issues.length}</span>` : ""}
    </div>
  </div>`;
}

function videoScriptCard(c) {
  const j = c.content_json || {};
  const shots = j.shots || [];
  const isEditing = editing[c.id];
  const task = ctxData.tasks.find((t) => t.creative_id === c.id);
  const poster =
    task && task.status === "succeeded"
      ? ctxData.assets.find(
          (a) => a.task_id === task.id && a.meta_json?.is_poster,
        )
      : null;
  const sheet =
    task && task.status === "succeeded"
      ? ctxData.assets.find(
          (a) => a.task_id === task.id && a.meta_json?.is_storyboard,
        )
      : null;

  return `<div class="panel" style="margin-bottom:12px">
    <div class="panel-head">
      <h3 style="font-size:13.5px">${esc(j.title || c.title)}
        <span class="tag tag-purple">${esc(j.hook_type || c.direction || "—")}</span>
        <span class="tag tag-plain">${esc(j.total_duration || "—")}</span>
        <span class="tag ${c.status === "adopted" ? "tag-success" : "tag-plain"}">${CSTATUS[c.status] || c.status}</span></h3>
      <div class="row tight">
        <button class="btn btn-xs btn-primary" data-act="gen-task" data-cid="${c.id}" data-type="video">${task && task.status === "succeeded" ? "重新生成视频" : "生成视频素材"}</button>
        <button class="btn btn-xs" data-act="toggle-edit" data-cid="${c.id}">${isEditing ? "取消编辑" : "在线编辑"}</button>
        ${isEditing ? `<button class="btn btn-xs btn-ok" data-act="save-creative" data-cid="${c.id}">保存修改</button>` : ""}
        ${c.status !== "adopted" ? `<button class="btn btn-xs btn-ok" data-act="adopt-creative" data-cid="${c.id}">采纳</button>` : ""}
      </div>
    </div>
    <div class="panel-body">
      <div class="row" style="gap:14px;align-items:flex-start">
        ${
          poster || sheet
            ? `<div style="width:190px;flex:0 0 190px">
            ${poster ? `<a href="/api/assets/${poster.id}/file" target="_blank" class="asset-thumb wide"><img src="/api/assets/${poster.id}/file" /></a>` : ""}
            ${sheet ? `<a href="/api/assets/${sheet.id}/file" target="_blank" class="btn btn-xs mt8" style="width:100%;justify-content:center">查看分镜接触印样</a>` : ""}
          </div>`
            : ""
        }
        <div style="flex:1;min-width:0">
          <div class="note info"><b>开头 3 秒黄金钩子：</b>${esc(j.hook || "—")}</div>
          <div class="note ok mt8" ${isEditing ? `contenteditable="true" data-edit="cta" data-cid="${c.id}"` : ""}>
            <b>促单转化话术：</b>${esc(j.cta || "—")}</div>
          ${(j.blocker_awareness || []).length ? `<div class="note mt8 small">脚本已规避的转化卡点：${esc(j.blocker_awareness.join("；"))}</div>` : ""}
          <div class="tbl-scroll mt12"><table class="tbl">
            <thead><tr><th>镜头</th><th>时长</th><th>漏斗任务</th><th>分镜画面描述</th><th>口播台词</th><th>语气</th></tr></thead>
            <tbody>${shots
              .map(
                (s) => `<tr>
              <td>镜 ${s.shot_no}</td><td>${esc(s.duration)}</td>
              <td><span class="tag tag-plain">${esc(s.purpose)}</span></td>
              <td style="max-width:260px" ${isEditing ? `contenteditable="true" data-edit="shot.visual" data-cid="${c.id}" data-sidx="${shots.indexOf(s)}"` : ""}>${esc(s.visual)}</td>
              <td style="max-width:260px" ${isEditing ? `contenteditable="true" data-edit="shot.voiceover" data-cid="${c.id}" data-sidx="${shots.indexOf(s)}"` : ""}>${esc(s.voiceover)}</td>
              <td>${esc(s.voice_tone || "—")}</td>
            </tr>`,
              )
              .join("")}</tbody></table></div>
          ${(j.compliance_notes || []).length ? `<div class="note warn mt8 small">合规提醒：${esc(j.compliance_notes.join("；"))}</div>` : ""}
        </div>
      </div>
    </div>
  </div>`;
}

function taskList(tasks) {
  if (!tasks.length)
    return emptyState("暂无生成任务", "点击素材方案上的「生成」按钮即可入队");
  return `<table class="tbl">
    <thead><tr><th>ID</th><th>类型</th><th>任务</th><th>状态</th><th style="width:170px">进度</th><th class="num">重试</th><th>引擎</th><th>引擎耗时</th><th></th></tr></thead>
    <tbody>${tasks
      .map(
        (t) => `<tr>
      <td class="mono">#${t.id}</td>
      <td><span class="tag ${t.task_type === "image" ? "tag-primary" : "tag-purple"}">${t.task_type === "image" ? "生图" : "生视频"}</span></td>
      <td style="max-width:230px">${esc(fmt.text(t.title, 30))}<div class="small muted">${esc(t.creative?.direction || "")}</div></td>
      <td>${statusTag(t.status, TSTATUS)}${t.error_msg ? `<div class="small" style="color:var(--danger);max-width:180px">${esc(fmt.text(t.error_msg, 34))}</div>` : ""}</td>
      <td>
        <div class="bar ${t.status === "failed" ? "danger" : t.status === "succeeded" ? "success" : t.status === "running" ? "" : ""}"><i style="width:${t.progress}%"></i></div>
        <div class="small muted">${t.progress}%</div>
      </td>
      <td class="num">${t.retry_count}/${t.max_retry}</td>
      <td class="small mono">${esc(t.engine || "—")}</td>
      <td class="small muted">${t.started_at ? `${esc(t.started_at.slice(11))} → ${t.finished_at ? esc(t.finished_at.slice(11)) : "…"}` : "—"}</td>
      <td class="num">
        <button class="btn btn-xs" data-act="task-detail" data-tid="${t.id}">时间线</button>
        ${["pending", "running"].includes(t.status) ? `<button class="btn btn-xs btn-danger" data-act="task-cancel" data-tid="${t.id}">取消</button>` : ""}
        ${["failed", "timeout", "canceled"].includes(t.status) ? `<button class="btn btn-xs btn-ok" data-act="task-retry" data-tid="${t.id}">重试</button>` : ""}
      </td>
    </tr>`,
      )
      .join("")}</tbody></table>`;
}

function assetCard(a) {
  return `<div class="mini-card">
    <a href="/api/assets/${a.id}/file" target="_blank" class="asset-thumb ${a.kind === "video" ? "wide" : ""}">
      <img src="/api/assets/${a.id}/file" alt="${esc(a.name)}" loading="lazy" />
    </a>
    <div class="mc-head mt8">
      <div class="mc-title" style="font-size:12px">${esc(fmt.text(a.name, 26))}</div>
      <span class="tag ${a.status === "approved" ? "tag-success" : a.status === "rejected" ? "tag-danger" : a.status === "archived" ? "tag-plain" : "tag-warn"}">${ASTATUS[a.status] || a.status}</span>
    </div>
    <div class="small muted">${a.kind === "video" ? "视频素材" : "图片素材"} · ${esc(a.mime)}</div>
    <div class="chip-list mt8">${(a.tags || []).map((t) => `<span class="tag tag-plain">${esc(t)}</span>`).join("") || '<span class="small muted">未打标</span>'}</div>
    <div class="mc-foot">
      <button class="btn btn-xs" data-act="asset-preview" data-aid="${a.id}">预览</button>
      ${a.status !== "approved" ? `<button class="btn btn-xs btn-ok" data-act="asset-review" data-aid="${a.id}" data-op="approve">通过</button>` : ""}
      ${a.status !== "rejected" ? `<button class="btn btn-xs btn-danger" data-act="asset-review" data-aid="${a.id}" data-op="reject">驳回</button>` : ""}
      <button class="btn btn-xs" data-act="asset-tag" data-aid="${a.id}">打标</button>
      ${a.status !== "archived" ? `<button class="btn btn-xs" data-act="asset-review" data-aid="${a.id}" data-op="archive">归档</button>` : ""}
    </div>
  </div>`;
}

/* ---------------- Tab 3：投放与复盘 ---------------- */
function opsTab() {
  const d = ctxData;
  const camp = d.campaigns[0];
  const ms = d.metricsSummary;
  const review = d.reviews[0];

  return `<div class="panel-body">
    <div class="row">
      <button class="btn btn-primary" data-act="gen-campaign">生成投放实验建议</button>
      <button class="btn" data-act="gen-review">生成经营复盘报告</button>
      <div class="spacer"></div>
      <span class="tag tag-plain">投放方案 ${d.campaigns.length} · 经营数据 ${ms.series?.length || 0} 期 · 复盘 ${d.reviews.length}</span>
    </div>

    ${camp ? campaignBoard(camp) : `<div class="mt16">${emptyState("还没有投放建议", "点击上方按钮，系统将结合商品定位与素材特性输出人群、出价与 A/B 实验建议")}</div>`}

    <div class="panel mt16">
      <div class="panel-head"><h3>经营数据回填 <span class="sub">手工录入 / 批量导入</span></h3>
        <div class="row tight">
          <button class="btn btn-xs" data-act="goto-import">去导入中心</button>
        </div></div>
      <div class="panel-body">
        <div class="form-grid">
          <div class="field"><label>开始日期 <span class="req">*</span></label><input type="date" id="m-start" value="2026-09-22" /></div>
          <div class="field"><label>结束日期 <span class="req">*</span></label><input type="date" id="m-end" value="2026-09-28" /></div>
          <div class="field"><label>渠道</label><input id="m-channel" value="短视频引流" /></div>
          <div class="field"><label>曝光量 <span class="req">*</span></label><input type="number" id="m-imp" value="152400" /></div>
          <div class="field"><label>点击量 <span class="req">*</span></label><input type="number" id="m-clk" value="7980" /></div>
          <div class="field"><label>转化数 <span class="req">*</span></label><input type="number" id="m-conv" value="108" /></div>
          <div class="field"><label>GMV <span class="req">*</span></label><input type="number" id="m-gmv" value="17172" /></div>
          <div class="field"><label>花费</label><input type="number" id="m-spend" value="6650" /></div>
          <div class="field"><label>期末库存</label><input type="number" id="m-stock" value="88" /></div>
        </div>
        <div class="row mt12">
          <button class="btn btn-primary" data-act="save-metrics">提交回填</button>
          <span class="small muted">校验规则：点击量 ≤ 曝光量、转化数 ≤ 点击量、日期区间合法</span>
        </div>

        <div class="mt16">
          <div class="k-label muted small">已回填数据（${ms.series?.length || 0} 期）</div>
          ${
            ms.empty
              ? emptyState("暂无经营数据")
              : `
          <div class="tbl-scroll mt8"><table class="tbl">
            <thead><tr><th>周期</th><th class="num">曝光</th><th class="num">点击</th><th class="num">CTR</th><th class="num">转化</th><th class="num">CVR</th><th class="num">GMV</th><th class="num">花费</th><th class="num">ROI</th><th class="num">客单价</th></tr></thead>
            <tbody>${ms.series
              .slice()
              .reverse()
              .map(
                (r) => `<tr>
              <td>${esc(r.period)}</td>
              <td class="num">${fmt.compact(r.impressions)}</td>
              <td class="num">${fmt.compact(r.clicks)}</td>
              <td class="num">${fmt.pct(r.ctr)}</td>
              <td class="num">${fmt.num(r.conversions)}</td>
              <td class="num">${fmt.pct(r.cvr)}</td>
              <td class="num">${fmt.money0(r.gmv)}</td>
              <td class="num">${fmt.money0(r.spend)}</td>
              <td class="num">${fmt.num(r.roi, 2)}</td>
              <td class="num">${fmt.money0(r.aov)}</td>
            </tr>`,
              )
              .join("")}</tbody></table></div>
          <div class="mt12 chart-box">${comboChart({
            labels: ms.series.map((s) => s.period.slice(5, 10)),
            bars: ms.series.map((s) => s.gmv),
            lines: [
              {
                name: "CTR(%)",
                color: colors.teal,
                data: ms.series.map((s) => s.ctr),
              },
              {
                name: "CVR(%)",
                color: colors.warn,
                data: ms.series.map((s) => s.cvr),
              },
            ],
            barName: "GMV(¥)",
            height: 210,
          })}</div>`
          }
        </div>
      </div>
    </div>

    <div class="panel mt16">
      <div class="panel-head"><h3>闭环复盘报告看板</h3>
        <div class="row tight">
          ${
            review
              ? `<span class="tag tag-plain">${esc(review.title)}</span>
            <a class="btn btn-xs" href="/api/reviews/${review.id}/markdown" download>下载 Markdown</a>
            <button class="btn btn-xs btn-primary" data-act="carry-forward" data-rid="${review.id}">结论回写下一轮诊断</button>`
              : ""
          }
        </div></div>
      <div class="panel-body" id="reviewBody">${review ? "" : emptyState("还没有复盘报告", "回填经营数据后点击上方「生成经营复盘报告」")}</div>
    </div>
  </div>`;
}

function campaignBoard(c) {
  const aud = c.audience_json || {};
  const bid = c.bid_json || {};
  const budget = c.budget_json || {};
  const ab = c.ab_test_json || {};
  const exp = c.expected_json || {};
  const l1 = aud.layer1_basic || {},
    l2 = aud.layer2_interest || {},
    l3 = aud.layer3_custom || {};
  return `<div class="panel mt16">
    <div class="panel-head">
      <h3>AI 投放实验建议 <span class="sub">${esc(c.scenario || "")}</span></h3>
      <div class="row tight">
        <span class="tag ${c.risk_level === "high" ? "tag-danger" : c.risk_level === "medium" ? "tag-warn" : "tag-plain"}">风险 ${c.risk_level}</span>
        ${statusTag(c.status, CAMSTATUS)}
      </div>
    </div>
    <div class="panel-body">
      <div style="font-weight:650;font-size:13.5px">${esc(c.title)}</div>
      <div class="small muted mt8">目标：${esc(c.objective)}</div>

      <div class="note info mt12">
        <b>审批留痕</b>｜确认人：${esc(c.reviewed_by || "（待确认）")}｜
        审批时间：${fmt.date(c.reviewed_at)}｜执行备注：${esc(c.review_note || "（无）")}
      </div>

      <div class="grid g3 mt16">
        <div><div class="k-label muted small">人群定向 · 基础层</div>
          <div class="small mt8">${esc(l1.age || "—")} · ${esc(l1.gender || "")} · ${esc(l1.city_tier || "")}</div>
          <div class="small">预估规模：${esc(l1.size_estimate || "—")}</div></div>
        <div><div class="k-label muted small">人群定向 · 兴趣行为层</div>
          <div class="chip-list mt8">${(l2.recent_behavior || []).map((x) => `<span class="tag tag-teal">${esc(x)}</span>`).join("") || "—"}</div>
          <div class="chip-list mt8">${(l2.long_term_interest || []).map((x) => `<span class="tag tag-plain">${esc(x)}</span>`).join("")}</div></div>
        <div><div class="k-label muted small">人群定向 · 自定义人群包</div>
          <div class="chip-list mt8">${(l3.shop_audience || []).map((x) => `<span class="tag tag-primary">${esc(x)}</span>`).join("") || "—"}</div>
          <div class="chip-list mt8">${(l3.content_audience || []).map((x) => `<span class="tag tag-plain">${esc(x)}</span>`).join("")}</div>
          ${(l3.excluded || []).length ? `<div class="small muted mt8">排除：${(l3.excluded || []).map(esc).join("、")}</div>` : ""}</div>
      </div>
      ${aud.rationale ? `<div class="note mt12 small">人群策略依据：${esc(aud.rationale)}</div>` : ""}

      <div class="grid g3 mt16">
        <div><div class="k-label muted small">出价策略</div>
          <div class="small mt8">${esc(bid.strategy || "—")}</div>
          <div class="small muted mt8">目标 CPA：${bid.target_cpa ? fmt.money(bid.target_cpa) : "—"}</div>
          <div class="small muted">${esc(bid.ceiling_note || "")}</div></div>
        <div><div class="k-label muted small">预算</div>
          <div style="font-weight:700;font-size:17px;margin-top:6px">${fmt.money0(budget.daily)}<span class="small muted" style="font-weight:400"> / 天</span></div>
          <div class="small">共 ${budget.duration_days} 天，合计 ${fmt.money0(budget.total)}</div>
          <div class="small muted mt8">${esc(budget.note || "")}</div></div>
        <div><div class="k-label muted small">A/B 实验设计</div>
          ${(ab.groups || [])
            .map(
              (g) => `<div class="mini-card" style="padding:8px;margin-top:6px">
            <div class="small"><b>${esc(g.group)}</b> · ${esc(g.variable || "")}</div>
            <div class="small muted">${esc(g.config || "")} · 流量 ${esc(g.traffic_share || "")}</div></div>`,
            )
            .join("")}
          <div class="small muted mt8">${esc(ab.principle || "")}</div>
          <div class="small muted">最小样本 ${ab.min_sample} 个转化 / 最短 ${ab.min_duration_days} 天</div>
        </div>
      </div>

      <div class="mt16">
        <div class="k-label muted small">预期指标（用于后续复盘对比）</div>
        <div class="grid g4 mt8">
          ${[
            ["曝光量", fmt.compact(exp.impressions)],
            ["CTR", fmt.pct(exp.ctr)],
            ["CVR", fmt.pct(exp.cvr)],
            ["转化数", fmt.num(exp.conversions)],
            ["GMV", fmt.money0(exp.gmv)],
            ["ROI", fmt.num(exp.roi, 2)],
            ["总预算", fmt.money0(exp.total_budget)],
            ["CPC 假设", fmt.money(exp.cpc_assumption)],
          ]
            .map(
              ([k, v]) =>
                `<div class="kpi" style="padding:10px 12px"><div class="k-label">${k}</div><div class="k-value" style="font-size:16px">${v}</div></div>`,
            )
            .join("")}
        </div>
        <div class="small muted mt8">${esc(exp.baseline_note || "")}</div>
      </div>

      <div class="note warn mt16"><b>合规安全边界</b>
        <ul style="margin:6px 0 0 18px">${(c.risk_control || ["本方案仅为运营决策参考，系统不会自动创建广告计划或触发扣费"]).map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
      </div>

      <div class="row mt16">
        ${
          c.status === "pending_approval"
            ? `
          <button class="btn btn-ok" data-act="campaign-review" data-cid="${c.id}" data-op="approve">确认采纳</button>
          <button class="btn btn-danger" data-act="campaign-review" data-cid="${c.id}" data-op="reject">驳回调整</button>
          <span class="small muted">高风险方案需运营主管 / 管理员权限</span>`
            : ""
        }
        ${
          c.status === "approved"
            ? `<button class="btn btn-primary" data-act="campaign-executed" data-cid="${c.id}">标记已在广告后台执行</button>
          <span class="small muted">系统仅记录状态，不调用外部广告接口、不触发扣费</span>`
            : ""
        }
        ${c.status === "rejected" ? `<button class="btn" data-act="gen-campaign">重新生成投放建议</button>` : ""}
      </div>
    </div>
  </div>`;
}

/* ============================================================
   交互绑定
   ============================================================ */
function bind(root, ctx) {
  const sel = root.querySelector("#prodSelect");
  if (sel)
    sel.onchange = () => {
      location.hash = `#/workbench?p=${sel.value}&tab=${state.wbTab}`;
    };

  root.onclick = async (e) => {
    const el = e.target.closest("[data-act]");
    if (!el) return;
    const act = el.dataset.act;
    const pid = ctx.pid;
    const handler = ACTIONS[act];
    if (handler) {
      e.stopPropagation();
      await handler(el, pid, ctx);
    }
  };

  if (ctx.tab === "ops" && ctxData.reviews[0]) renderReviewPanel();
}

const ACTIONS = {
  async tab(el) {
    state.wbTab = el.dataset.tab;
    const url = `#/workbench?p=${state.productId}&tab=${el.dataset.tab}`;
    if (location.hash === url) window.__ecom.refresh();
    else location.hash = url;
  },

  /* ---- 诊断 ---- */
  async "gen-diagnosis"(el, pid, ctx) {
    el.disabled = true;
    el.textContent = "Agent 正在诊断…";
    try {
      await postData(`/api/products/${pid}/diagnosis`, {});
      toast(
        "ok",
        "诊断已生成",
        "Agent 已完成上下文装配、RAG 检索、结构化推理与合规自检",
      );
      ctx.refresh();
    } finally {
      el.disabled = false;
    }
  },
  async "adopt-diag"(el) {
    await postData(`/api/diagnoses/${el.dataset.did}/adopt`, {});
    toast("ok", "已采纳为有效版本");
    window.__ecom.refresh();
  },
  async "edit-diag"(el, pid, ctx) {
    const did = el.dataset.did;
    const row = await getData(`/api/diagnoses/${did}`);
    openModal({
      title: `在线编辑诊断结论（v${row.version}）`,
      body: `<div class="note info">AI 生成内容全部可编辑。修改会记录人工操作痕迹，用于事后审计。</div>
        <div class="field mt12"><label>诊断总述（支持加粗 / 列表，保存时序列化为 Markdown）</label>
          ${richEditor("d-summary", esc(row.data_json.summary || ""))}</div>
        <div class="tbl-scroll mt12"><table class="tbl">
          <thead><tr><th>卖点</th><th>强度</th><th>使用建议（可编辑）</th></tr></thead>
          <tbody>${(row.data_json.selling_point_matrix || [])
            .map(
              (m, i) => `<tr>
            <td style="max-width:240px">${esc(m.point)}</td><td>${esc(m.strength)}</td>
            <td><input class="d-advice" data-i="${i}" value="${esc(m.advice || "")}" /></td></tr>`,
            )
            .join("")}</tbody></table></div>
        <div class="field mt12"><label>转化卡点修复动作（每行一条）</label>
          <textarea id="d-fixes" style="min-height:100px">${esc((row.data_json.conversion_blockers || []).map((b) => b.fix).join("\n"))}</textarea></div>`,
      footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="d-save">保存修改</button>`,
      width: "wide",
    });
    document.getElementById("d-save").onclick = async () => {
      const data = JSON.parse(JSON.stringify(row.data_json));
      data.summary = editorToMarkdown("d-summary");
      document.querySelectorAll(".d-advice").forEach((inp) => {
        const i = Number(inp.dataset.i);
        if (data.selling_point_matrix[i])
          data.selling_point_matrix[i].advice = inp.value;
      });
      const fixes = document
        .getElementById("d-fixes")
        .value.split("\n")
        .filter((x) => x.trim());
      (data.conversion_blockers || []).forEach((b, i) => {
        if (fixes[i]) b.fix = fixes[i].trim();
      });
      await api.put(`/api/diagnoses/${did}/content`, {
        data_json: data,
        note: "运营人员在线微调",
      });
      closeModal();
      toast("ok", "诊断内容已保存");
      ctx.refresh();
    };
  },
  async "preview-context"(el, pid) {
    const ctx = await getData(`/api/products/${pid}/agent-context`);
    openModal({
      title: "Agent 推理上下文预览",
      body: `<div class="note info">这是 Agent 生成诊断时实际读取的完整上下文，用于保证可解释性。</div>
        <div class="grid g4 mt16">${Object.entries(ctx.counts)
          .map(
            ([k, v]) =>
              `<div class="kpi" style="padding:10px"><div class="k-label">${k}</div><div class="k-value" style="font-size:16px">${v}</div></div>`,
          )
          .join("")}</div>
        <div class="mt16"><div class="k-label muted small">RAG 命中片段</div>
          <div class="tbl-scroll mt8"><table class="tbl"><thead><tr><th>知识来源</th><th>分类</th><th class="num">相关度</th><th>片段</th></tr></thead>
          <tbody>${ctx.kb_hits
            .map(
              (h) => `<tr><td>${esc(h.title)}</td><td>${esc(h.category)}</td>
            <td class="num">${h.score}</td><td class="small" style="max-width:420px">${esc(fmt.text(h.text, 150))}</td></tr>`,
            )
            .join("")}</tbody></table></div>
        </div>`,
      width: "wide",
    });
  },

  /* ---- SKU / 竞品 / 商品 ---- */
  async "edit-sku"(el, pid, ctx) {
    const skus = ctxData.skus;
    openModal({
      title: "维护多规格 SKU 与库存",
      body: `<div class="note info">修改库存会写入库存流水，便于追溯。</div>
        <div class="tbl-scroll mt12"><table class="tbl">
          <thead><tr><th>SKU</th><th>规格</th><th>价格</th><th>库存</th><th>安全库存</th></tr></thead>
          <tbody>${skus
            .map(
              (s) => `<tr>
            <td class="mono">${esc(s.sku_code)}</td><td>${esc(s.spec_value)}</td>
            <td><input type="number" class="sk-price" data-sid="${s.id}" value="${s.price}" style="width:88px" /></td>
            <td><input type="number" class="sk-stock" data-sid="${s.id}" value="${s.stock}" style="width:88px" /></td>
            <td><input type="number" class="sk-safety" data-sid="${s.id}" value="${s.safety_stock}" style="width:88px" /></td>
          </tr>`,
            )
            .join("")}</tbody></table></div>`,
      footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="sk-save">保存</button>`,
      width: "wide",
    });
    document.getElementById("sk-save").onclick = async () => {
      const prices = document.querySelectorAll(".sk-price");
      for (const inp of prices) {
        const sid = inp.dataset.sid;
        await api.put(`/api/skus/${sid}`, {
          price: Number(inp.value),
          stock: Number(
            document.querySelector(`.sk-stock[data-sid="${sid}"]`).value,
          ),
          safety_stock: Number(
            document.querySelector(`.sk-safety[data-sid="${sid}"]`).value,
          ),
          reason: "运营人员手工调整",
        });
      }
      closeModal();
      toast("ok", "SKU 已更新", "库存变动已写入流水");
      ctx.refresh();
    };
  },
  /* ---- 多平台规格映射 ---- */
  async "map-platform"(el, pid, ctx) {
    state.mapPlatform = el.dataset.p;
    ctx.refresh();
  },
  async "add-sku-map"(el, pid, ctx) {
    openModal({
      title: "新增多平台规格映射",
      body: `<div class="note info">把某个规格挂到指定平台，填写该平台侧的商品编码（outer id）、活动价与分仓库存。</div>
        <div class="form-grid mt12">
          <div class="field"><label>规格</label><select id="sm-sku">
            ${ctxData.skus.map((s) => `<option value="${s.id}">${esc(s.sku_code)} · ${esc(s.spec_value || s.spec_name)}</option>`).join("")}
          </select></div>
          <div class="field"><label>平台</label><select id="sm-platform">
            ${PLATFORMS.map((p) => `<option value="${p}">${esc(p)}</option>`).join("")}
          </select></div>
          <div class="field"><label>平台侧商品编码</label><input id="sm-code" placeholder="如 TM-QY-FSY-2026-01-M" /></div>
          <div class="field"><label>平台售价</label><input id="sm-price" type="number" value="0" /></div>
          <div class="field"><label>平台库存</label><input id="sm-stock" type="number" value="0" /></div>
          <div class="field"><label>同步状态</label><select id="sm-status">
            <option value="pending">待同步</option><option value="synced">已同步</option>
            <option value="failed">同步失败</option><option value="offline">已下架</option></select></div>
        </div>`,
      footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="sm-save">保存映射</button>`,
      width: "wide",
    });
    document.getElementById("sm-save").onclick = async () => {
      await postData(`/api/products/${pid}/sku-map`, {
        sku_id: Number(document.getElementById("sm-sku").value),
        platform: document.getElementById("sm-platform").value,
        platform_sku_code: document.getElementById("sm-code").value.trim(),
        platform_price: Number(document.getElementById("sm-price").value),
        platform_stock: Number(document.getElementById("sm-stock").value),
        sync_status: document.getElementById("sm-status").value,
      });
      closeModal();
      toast("ok", "规格映射已保存");
      ctx.refresh();
    };
  },
  async "edit-sku-map"(el, pid, ctx) {
    const mid = Number(el.dataset.mid);
    const m = ctxData.sku_map || { groups: {} };
    let row = null;
    Object.values(m.groups || {}).forEach((list) => {
      const hit = list.find((r) => r.id === mid);
      if (hit) row = hit;
    });
    if (!row) {
      toast("err", "未找到该映射记录");
      return;
    }
    state.mapPlatform = row.platform;
    openModal({
      title: `编辑映射 · ${row.platform} · ${row.sku_code}`,
      body: `<div class="form-grid">
          <div class="field"><label>平台</label><select id="em-platform">
            ${PLATFORMS.map((p) => `<option value="${p}" ${p === row.platform ? "selected" : ""}>${esc(p)}</option>`).join("")}
          </select></div>
          <div class="field"><label>平台侧商品编码</label><input id="em-code" value="${esc(row.platform_sku_code)}" /></div>
          <div class="field"><label>平台售价</label><input id="em-price" type="number" value="${row.platform_price}" /></div>
          <div class="field"><label>平台库存</label><input id="em-stock" type="number" value="${row.platform_stock}" /></div>
          <div class="field"><label>同步状态</label><select id="em-status">
            ${[
              ["pending", "待同步"],
              ["synced", "已同步"],
              ["failed", "同步失败"],
              ["offline", "已下架"],
            ]
              .map(
                ([v, t]) =>
                  `<option value="${v}" ${v === row.sync_status ? "selected" : ""}>${t}</option>`,
              )
              .join("")}
          </select></div>
        </div>
        <div class="note info mt12 small">基准价 ${fmt.money(row.base_price)} / 总库存 ${row.base_stock}，平台侧可不同。</div>`,
      footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="em-save">保存</button>`,
      width: "wide",
    });
    document.getElementById("em-save").onclick = async () => {
      await api.put(`/api/sku-map/${mid}`, {
        platform: document.getElementById("em-platform").value,
        platform_sku_code: document.getElementById("em-code").value.trim(),
        platform_price: Number(document.getElementById("em-price").value),
        platform_stock: Number(document.getElementById("em-stock").value),
        sync_status: document.getElementById("em-status").value,
      });
      closeModal();
      toast("ok", "映射已更新");
      ctx.refresh();
    };
  },
  async "del-sku-map"(el, pid, ctx) {
    if (
      !(await confirmDialog({
        title: "移除规格映射",
        message: "规格本体不会被删除，仅解除该平台的上架绑定。",
        danger: true,
        okText: "移除",
      }))
    )
      return;
    await api.del(`/api/sku-map/${el.dataset.mid}`);
    toast("ok", "映射已移除");
    ctx.refresh();
  },
  async "sync-sku-map"(el, pid, ctx) {
    const r = await postData(`/api/products/${pid}/sku-map/sync`, {});
    toast("ok", r.msg || "同步完成");
    ctx.refresh();
  },

  async "edit-product"(el, pid, ctx) {
    const p = ctxData.product;
    openModal({
      title: "编辑商品档案",
      body: `<div class="form-grid">
          <div class="field"><label>商品标题</label><input id="ep-title" value="${esc(p.title)}" /></div>
          <div class="field"><label>品类</label><input id="ep-cat" value="${esc(p.category || "")}" /></div>
          <div class="field"><label>品牌</label><input id="ep-brand" value="${esc(p.brand || "")}" /></div>
          <div class="field"><label>在售价</label><input type="number" id="ep-sell" value="${p.sell_price}" /></div>
          <div class="field"><label>吊牌价</label><input type="number" id="ep-list" value="${p.list_price}" /></div>
          <div class="field"><label>生命周期</label><select id="ep-life">
            ${Object.entries(LC)
              .map(
                ([v, l]) =>
                  `<option value="${v}" ${p.lifecycle === v ? "selected" : ""}>${l}</option>`,
              )
              .join("")}</select></div>
          <div class="field"><label>状态</label><select id="ep-status">
            ${Object.entries(PSTATUS)
              .map(
                ([v, l]) =>
                  `<option value="${v}" ${p.status === v ? "selected" : ""}>${l}</option>`,
              )
              .join("")}</select></div>
          <div class="field"><label>价格带</label><input id="ep-band" value="${esc(p.price_band || "")}" /></div>
        </div>
        <div class="field mt12"><label>核心卖点（每行一条，工具条可加粗 / 转列表）</label>
          ${richEditor("ep-points", (p.selling_points || []).map((s) => `<div>${esc(s)}</div>`).join(""), 80)}</div>
        <div class="field mt12"><label>目标人群</label><input id="ep-aud" value="${esc(p.target_audience || "")}" /></div>`,
      footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="ep-save">保存</button>`,
      width: "wide",
    });
    document.getElementById("ep-save").onclick = async () => {
      await api.put(
        `/api/products/${pid}`,
        {
          title: document.getElementById("ep-title").value,
          category: document.getElementById("ep-cat").value,
          brand: document.getElementById("ep-brand").value,
          sell_price: Number(document.getElementById("ep-sell").value),
          list_price: Number(document.getElementById("ep-list").value),
          lifecycle: document.getElementById("ep-life").value,
          status: document.getElementById("ep-status").value,
          price_band: document.getElementById("ep-band").value,
          selling_points: editorToLines("ep-points"),
          target_audience: document.getElementById("ep-aud").value,
        },
        { silent: false },
      );
      closeModal();
      toast("ok", "商品档案已保存");
      ctx.refresh();
    };
  },
  async "add-competitor"(el, pid, ctx) {
    competitorModal(null, pid, ctx);
  },
  async "edit-competitor"(el, pid, ctx) {
    competitorModal(
      ctxData.competitors.find((c) => String(c.id) === el.dataset.cid),
      pid,
      ctx,
    );
  },
  async "del-competitor"(el, pid, ctx) {
    if (
      !(await confirmDialog({
        title: "移除竞品",
        message: "确认移除该竞品记录？",
        danger: true,
        okText: "移除",
      }))
    )
      return;
    await api.del(`/api/competitors/${el.dataset.cid}`);
    toast("ok", "竞品已移除");
    ctx.refresh();
  },

  /* ---- 创意 ---- */
  async "gen-creatives"(el, pid, ctx) {
    el.disabled = true;
    el.textContent = "正在生成创意方案…";
    try {
      const r = await postData(`/api/products/${pid}/creatives/generate`, {});
      toast(
        "ok",
        `第 ${r.round_no} 轮创意已生成`,
        `主图 ${r.created.filter((x) => x.kind === "main_image").length} 组 / 脚本 ${r.created.filter((x) => x.kind === "video_script").length} 套`,
      );
      ctx.refresh();
    } finally {
      el.disabled = false;
    }
  },
  async "toggle-edit"(el) {
    const cid = Number(el.dataset.cid);
    editing[cid] = !editing[cid];
    window.__ecom.refresh();
  },
  async "save-creative"(el) {
    const cid = Number(el.dataset.cid);
    const c = ctxData.creatives.find((x) => x.id === cid);
    const content = JSON.parse(JSON.stringify(c.content_json));
    document
      .querySelectorAll(`[data-edit][data-cid="${cid}"]`)
      .forEach((node) => {
        const path = node.dataset.edit;
        const text = node.innerText.trim();
        if (path === "sub_copy") content.sub_copy = text;
        else if (path === "headline") content.headline = text;
        else if (path === "cta") content.cta = text;
        else if (path === "shot.visual")
          content.shots[Number(node.dataset.sidx)].visual = text;
        else if (path === "shot.voiceover")
          content.shots[Number(node.dataset.sidx)].voiceover = text;
      });
    await api.put(`/api/creatives/${cid}`, {
      content_json: content,
      note: "运营人员在线编辑",
    });
    editing[cid] = false;
    toast("ok", "创意内容已保存", "已记录人工修改痕迹");
    window.__ecom.refresh();
  },
  async "adopt-creative"(el, pid, ctx) {
    await postData(`/api/creatives/${el.dataset.cid}/status`, {
      status: "adopted",
    });
    toast("ok", "方案已采纳", "同类方案中旧的采纳状态已自动归档");
    ctx.refresh();
  },
  async "archive-creative"(el, pid, ctx) {
    await postData(`/api/creatives/${el.dataset.cid}/status`, {
      status: "archived",
    });
    toast("ok", "方案已归档");
    ctx.refresh();
  },
  async "gen-task"(el) {
    const cid = el.dataset.cid;
    el.disabled = true;
    try {
      const r = await postData(`/api/creatives/${cid}/generate-task`, {
        task_type: el.dataset.type,
      });
      toast(
        "ok",
        "生成任务已入队",
        `任务 #${r.task_id}，可在任务时间线查看进度`,
      );
      window.__ecom.refresh();
    } finally {
      el.disabled = false;
    }
  },
  async "batch-gen"(el, pid, ctx) {
    const adopted = ctxData.creatives.filter((c) => c.status === "adopted");
    if (!adopted.length) return toast("warn", "请先采纳至少一个创意方案");
    const r = await postData(`/api/products/${pid}/generate-tasks/batch`, {
      creative_ids: adopted.map((c) => c.id),
    });
    toast("ok", `${r.task_ids.length} 个任务已入队`);
    ctx.refresh();
  },

  /* ---- 任务 ---- */
  async "task-cancel"(el, pid, ctx) {
    if (
      !(await confirmDialog({
        title: "取消任务",
        message: `确认取消任务 #${el.dataset.tid}？排队中的任务会立即终止，执行中的任务将在下一个进度检查点安全退出。`,
      }))
    )
      return;
    await postData(`/api/tasks/${el.dataset.tid}/cancel`, {});
    toast("ok", "取消指令已下发");
    ctx.refresh();
  },
  async "task-retry"(el, pid, ctx) {
    await postData(`/api/tasks/${el.dataset.tid}/retry`, {});
    toast("ok", "任务已重新入队");
    ctx.refresh();
  },
  async "task-detail"(el) {
    const t = await getData(`/api/tasks/${el.dataset.tid}`);
    openModal({
      title: `任务 #${t.id} · 执行时间线`,
      body: `
        <div class="grid g4">
          ${[
            ["类型", t.task_type],
            ["状态", TSTATUS[t.status]],
            ["进度", t.progress + "%"],
            ["重试", `${t.retry_count}/${t.max_retry}`],
            ["引擎", t.engine || "—"],
            ["超时阈值", t.timeout_sec + "s"],
            ["入队", fmt.date(t.enqueued_at)],
            ["完成", fmt.date(t.finished_at)],
          ]
            .map(
              ([k, v]) =>
                `<div class="kpi" style="padding:10px"><div class="k-label">${k}</div><div class="k-value" style="font-size:14px">${esc(String(v))}</div></div>`,
            )
            .join("")}
        </div>
        ${t.error_msg ? `<div class="note danger mt12">${esc(t.error_msg)}</div>` : ""}
        <div class="mt16"><div class="k-label muted small">状态事件流</div>
          <div class="timeline mt8">${
            t.events
              .map(
                (e) => `<div class="tl-item done">
            <div class="tl-title">[${esc(e.status)}] ${esc(e.message)}</div>
            <div class="tl-meta">${fmt.date(e.created_at)} · 进度 ${e.progress}%</div></div>`,
              )
              .join("") || '<div class="small muted">无事件</div>'
          }</div>
        </div>
        ${
          t.assets.length
            ? `<div class="mt16"><div class="k-label muted small">产出素材</div>
          <div class="card-grid mt8">${t.assets
            .map(
              (a) => `<div class="mini-card">
            <a href="/api/assets/${a.id}/file" target="_blank" class="asset-thumb"><img src="/api/assets/${a.id}/file" /></a>
            <div class="small mt8">${esc(a.name)}</div></div>`,
            )
            .join("")}</div></div>`
            : ""
        }`,
      width: "wide",
    });
  },

  /* ---- 素材 ---- */
  async "asset-preview"(el) {
    const a = ctxData.assets.find((x) => String(x.id) === el.dataset.aid);
    openModal({
      title: `素材预览 · ${a.name}`,
      body: `<div class="lightbox"><img src="/api/assets/${a.id}/file" /></div>
        <div class="grid g4 mt16">
          ${[
            ["类型", a.kind],
            ["MIME", a.mime],
            ["状态", ASTATUS[a.status]],
            ["尺寸", `${a.width}×${a.height}`],
          ]
            .map(
              ([k, v]) =>
                `<div class="kpi" style="padding:10px"><div class="k-label">${k}</div><div class="k-value" style="font-size:13px">${esc(String(v))}</div></div>`,
            )
            .join("")}
        </div>
        <div class="note info mt16"><b>来源任务提示词</b><br/><span class="small mono">${esc(fmt.text(a.task?.prompt || "—", 600))}</span></div>`,
      footer: `<a class="btn" href="/api/assets/${a.id}/download" download>下载素材</a>
               <button class="btn btn-primary" data-modal-close="1">关闭</button>`,
      width: "wide",
    });
  },
  async "asset-review"(el, pid, ctx) {
    const op = el.dataset.op;
    let note = "";
    if (op === "reject") {
      const r = await promptDialog({
        title: "驳回素材",
        label: "请填写驳回原因（会记录到审计日志）",
        def: "画面信息与主图主张不一致",
        required: true,
        okText: "确认驳回",
      });
      if (r === null) return;
      note = r;
    } else if (op === "approve") {
      note = "审核通过，可进入投放素材池";
    }
    await postData(`/api/assets/${el.dataset.aid}/review`, {
      action: op,
      note,
    });
    toast("ok", "素材状态已更新");
    ctx.refresh();
  },
  async "asset-tag"(el, pid, ctx) {
    const a = ctxData.assets.find((x) => String(x.id) === el.dataset.aid);
    const r = await promptDialog({
      title: "素材打标",
      label: "多个标签用逗号分隔",
      def: (a.tags || []).join(","),
    });
    if (r === null) return;
    await api.put(`/api/assets/${a.id}`, {
      tags: r
        .split(",")
        .map((x) => x.trim())
        .filter(Boolean),
    });
    toast("ok", "标签已更新");
    ctx.refresh();
  },

  /* ---- 投放与复盘 ---- */
  async "gen-campaign"(el, pid, ctx) {
    el.disabled = true;
    el.textContent = "正在生成投放建议…";
    try {
      await postData(`/api/products/${pid}/campaign`, {});
      toast(
        "ok",
        "投放实验建议已生成",
        "方案处于待审批状态，需人工确认后方可流转",
      );
      ctx.refresh();
    } finally {
      el.disabled = false;
    }
  },
  async "campaign-review"(el, pid, ctx) {
    const op = el.dataset.op;
    const isApprove = op === "approve";
    const r = await promptDialog({
      title: isApprove ? "确认采纳投放方案" : "驳回投放方案",
      label: isApprove ? "审批备注（可选）" : "请填写驳回原因（必填）",
      def: isApprove
        ? "人群聚焦准确，同意执行；注意监控前 3 天数据"
        : "人群过宽，请收窄至 50-100 万后重新提交",
      required: !isApprove,
      okText: isApprove ? "确认采纳" : "确认驳回",
    });
    if (r === null) return;
    try {
      await postData(`/api/campaigns/${el.dataset.cid}/review`, {
        action: op,
        note: r,
      });
      toast(
        "ok",
        op === "approve" ? "已确认采纳" : "已驳回",
        "审批人与时间已完整留痕",
      );
      ctx.refresh();
    } catch {
      /* toast 已提示 */
    }
  },
  async "campaign-executed"(el, pid, ctx) {
    await postData(`/api/campaigns/${el.dataset.cid}/mark-executed`, {
      note: "已在广告后台手工执行（系统未调用外部接口）",
    });
    toast("ok", "已标记为执行中", "系统全程未调用外部广告接口，未触发扣费");
    ctx.refresh();
  },
  async "save-metrics"(el, pid, ctx) {
    const body = {
      period_start: document.getElementById("m-start").value,
      period_end: document.getElementById("m-end").value,
      channel: document.getElementById("m-channel").value,
      impressions: Number(document.getElementById("m-imp").value),
      clicks: Number(document.getElementById("m-clk").value),
      conversions: Number(document.getElementById("m-conv").value),
      gmv: Number(document.getElementById("m-gmv").value),
      spend: Number(document.getElementById("m-spend").value),
      stock_left: Number(document.getElementById("m-stock").value),
      campaign_id: ctxData.campaigns[0]?.id,
    };
    await postData(`/api/products/${pid}/metrics`, body);
    toast("ok", "经营数据已回填");
    ctx.refresh();
  },
  async "goto-import"() {
    location.hash = "#/imports";
  },
  async "gen-review"(el, pid, ctx) {
    el.disabled = true;
    el.textContent = "正在装配复盘报告…";
    try {
      await postData(`/api/products/${pid}/review`, {
        campaign_id: ctxData.campaigns[0]?.id,
      });
      toast("ok", "经营复盘报告已生成");
      ctx.refresh();
    } finally {
      el.disabled = false;
    }
  },
  async "carry-forward"(el) {
    if (
      !(await confirmDialog({
        title: "复盘结论回流",
        message:
          "将把复盘报告中的归因结论与行动项作为检索输入，重新生成下一轮商品诊断，形成持续迭代闭环。",
      }))
    )
      return;
    const r = await postData(
      `/api/reviews/${el.dataset.rid}/carry-forward`,
      {},
    );
    toast("ok", `第 v${r.version} 轮诊断已生成`, "复盘结论已回写为新诊断输入");
    state.wbTab = "archive";
    window.__ecom.refresh();
  },
};

/* ---------------- 复盘报告面板 ---------------- */
async function renderReviewPanel() {
  const box = document.getElementById("reviewBody");
  if (!box) return;
  const rid = ctxData.reviews[0].id;
  const rv = await getData(`/api/reviews/${rid}`);
  const j = rv.data_json || {};
  box.innerHTML = `
    <div class="row"><div class="k-label muted small">核心经营指标对比（目标 vs 实际）</div>
      <div class="spacer"></div><span class="tag tag-plain">${esc(j.period || "")} · ${esc(j.channel || "")}</span></div>
    <div class="grid g2 mt12">
      <div>${groupedBarChart({
        labels: (j.comparisons || []).map((c) =>
          c.metric.replace("点击率 ", "").replace("转化率 ", ""),
        ),
        series: [
          {
            name: "目标",
            color: colors.primary,
            data: (j.comparisons || []).map((c) => c.target || 0),
          },
          {
            name: "实际",
            color: colors.up,
            data: (j.comparisons || []).map((c) => c.actual || 0),
          },
        ],
        height: 240,
      })}</div>
      <div class="tbl-scroll"><table class="tbl">
        <thead><tr><th>指标</th><th class="num">目标</th><th class="num">实际</th><th class="num">偏差</th><th>判定</th></tr></thead>
        <tbody>${(j.comparisons || [])
          .map(
            (c) => `<tr>
          <td>${esc(c.metric)}</td><td class="num">${fmt.num(c.target, 2)}${esc(c.unit || "")}</td>
          <td class="num">${fmt.num(c.actual, 2)}${esc(c.unit || "")}</td>
          <td class="num">${fmt.delta(c.delta_pct)}</td>
          <td><span class="tag ${c.verdict?.includes("超") ? "tag-success" : c.verdict?.includes("低于") ? "tag-danger" : "tag-plain"}">${esc(c.verdict || "—")}</span></td>
        </tr>`,
          )
          .join("")}</tbody></table>
        ${
          Object.keys(j.mom || {}).length
            ? `<div class="small muted mt12">环比变化：${Object.entries(j.mom)
                .map(([k, v]) => `${k} ${v > 0 ? "+" : ""}${v}%`)
                .join("　")}</div>`
            : ""
        }
      </div>
    </div>

    <div class="grid g2 mt16">
      <div>
        <div class="k-label muted small">流量与转化归因（链路拆解：${esc(j.metric_formula || "")}）</div>
        <div class="mt8">${(j.attribution || [])
          .map(
            (a) => `<div class="mini-card" style="margin-bottom:9px">
          <div class="mc-head"><div class="mc-title">${esc(a.layer)}</div>
            <span class="tag ${a.direction === "正向" ? "tag-success" : a.direction === "负向" ? "tag-danger" : "tag-plain"}">${esc(a.direction)}</span></div>
          <div class="mc-body"><div>${esc(a.finding)}</div>
          <div class="mt8 small muted"><b>归因：</b>${esc(a.reason)}</div></div></div>`,
          )
          .join("")}</div>
      </div>
      <div>
        <div class="k-label muted small">后续迭代行动建议</div>
        <div class="mt8">${(j.actions || [])
          .map(
            (a, i) => `<div class="mini-card" style="margin-bottom:9px">
          <div class="mc-head"><div class="mc-title">${i + 1}. ${esc(a.action)}</div>
            <span class="tag ${a.priority === "P0" ? "tag-danger" : a.priority === "P1" ? "tag-warn" : "tag-plain"}">${esc(a.priority)}</span></div>
          <div class="mc-body"><div class="small">责任人：${esc(a.owner || "—")}</div>
          <div class="small">预期：${esc(a.expected || "—")}</div>
          <div class="small muted">验收：${esc(a.verify_by || "—")}</div></div></div>`,
          )
          .join("")}</div>
      </div>
    </div>

    <div class="note info mt16"><b>复盘结论：</b>${esc(j.conclusion || "")}</div>

    <div class="panel mt16">
      <div class="panel-head"><h3 style="font-size:13px">Markdown 报告全文预览</h3>
        <a class="btn btn-xs" href="/api/reviews/${rid}/markdown" download>下载 .md</a></div>
      <div class="panel-body scroll-y tall"><div class="md-preview">${renderMarkdown(rv.markdown)}</div></div>
    </div>`;
}

/* ---------------- 通用弹窗 ---------------- */
function competitorModal(c, pid, ctx) {
  const isEdit = !!c;
  openModal({
    title: isEdit ? "编辑竞品信息" : "录入竞品公开数据",
    body: `<div class="note info">仅录入平台前台可公开获取的数据。评价痛点用于归纳竞品弱点，不做指名攻击性宣传。</div>
      <div class="form-grid mt12">
        <div class="field"><label>平台</label><select id="c-platform">
          ${["天猫", "抖音", "京东", "拼多多", "淘宝", "小红书"].map((p) => `<option ${c?.platform === p ? "selected" : ""}>${p}</option>`).join("")}</select></div>
        <div class="field"><label>竞品店铺</label><input id="c-shop" value="${esc(c?.shop_name || "")}" placeholder="如：某品牌官方旗舰店" /></div>
        <div class="field"><label>竞品标题 <span class="req">*</span></label><input id="c-title" value="${esc(c?.title || "")}" /></div>
        <div class="field"><label>价格</label><input type="number" id="c-price" value="${c?.price ?? ""}" /></div>
        <div class="field"><label>月销量</label><input type="number" id="c-sales" value="${c?.monthly_sales ?? ""}" /></div>
        <div class="field"><label>评分</label><input type="number" step="0.1" id="c-rating" value="${c?.rating ?? ""}" /></div>
        <div class="field"><label>评价数</label><input type="number" id="c-reviews" value="${c?.review_count ?? ""}" /></div>
        <div class="field"><label>核心参数（key:value，逗号分隔）</label>
          <input id="c-params" value="${esc(
            Object.entries(c?.params_json || {})
              .map(([k, v]) => `${k}:${v}`)
              .join(","),
          )}" placeholder="upf:UPF50+,fabric:冰丝" /></div>
        <div class="field"><label>公开评价痛点（分号分隔）</label><input id="c-weak" value="${esc((c?.weak_points || []).join(";"))}" /></div>
      </div>
      <div class="field mt12"><label>竞品卖点（分号分隔）</label><input id="c-points" value="${esc((c?.selling_points || []).join(";"))}" /></div>`,
    footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="c-save">${isEdit ? "保存" : "录入"}</button>`,
    width: "wide",
  });
  document.getElementById("c-save").onclick = async () => {
    const title = document.getElementById("c-title").value.trim();
    if (!title) return toast("warn", "请填写竞品标题");
    const params = {};
    document
      .getElementById("c-params")
      .value.split(",")
      .forEach((kv) => {
        const [k, ...rest] = kv.split(":");
        if (k && rest.length) params[k.trim()] = rest.join(":").trim();
      });
    const body = {
      platform: document.getElementById("c-platform").value,
      shop_name: document.getElementById("c-shop").value.trim(),
      title,
      price: Number(document.getElementById("c-price").value) || 0,
      monthly_sales: Number(document.getElementById("c-sales").value) || 0,
      rating: Number(document.getElementById("c-rating").value) || 0,
      review_count: Number(document.getElementById("c-reviews").value) || 0,
      params,
      weak_points: document
        .getElementById("c-weak")
        .value.split(";")
        .map((x) => x.trim())
        .filter(Boolean),
      selling_points: document
        .getElementById("c-points")
        .value.split(";")
        .map((x) => x.trim())
        .filter(Boolean),
    };
    if (isEdit) await api.put(`/api/competitors/${c.id}`, body);
    else await postData(`/api/products/${pid}/competitors`, body);
    closeModal();
    toast("ok", isEdit ? "竞品已更新" : "竞品已录入");
    ctx.refresh();
  };
}

/* ---------------- 轮询 ---------------- */
function startPoll(pid, refresh) {
  stopPoll();
  pollTimer = setInterval(async () => {
    try {
      const tasks = await getData(`/api/products/${pid}/tasks`);
      const active = tasks.filter(
        (t) => t.status === "pending" || t.status === "running",
      );
      const panel = document.getElementById("taskPanel");
      if (panel) panel.innerHTML = taskList(tasks);
      if (!active.length) {
        stopPoll();
        // 有任务刚从进行中结束 → 刷新以同步素材库
        const d2 = await getData(`/api/products/${pid}/assets`);
        if (d2.length !== ctxData.assets.length) refresh();
      }
    } catch {
      /* 忽略瞬时错误 */
    }
  }, 1200);
}
function stopPoll() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}
