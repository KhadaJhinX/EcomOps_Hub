/* 运营大盘与店铺概览页 */
import {
  api,
  getData,
  postData,
  fmt,
  esc,
  LC,
  PSTATUS,
  toast,
  openModal,
  closeModal,
  skeleton,
  emptyState,
} from "../api.js";
import { comboChart, donutChart, colors } from "../charts.js";

let cache = { overview: null, products: [], keyword: "" };

export async function render(root, { refresh }) {
  root.innerHTML = skeleton("正在加载运营大盘…");
  const [ov, products, shops] = await Promise.all([
    getData("/api/dashboard/overview"),
    getData("/api/products"),
    getData("/api/shops"),
  ]);
  cache.overview = ov;
  cache.products = products;
  cache.shops = shops;

  root.innerHTML = layout(ov, products);
  bind(root, { refresh });
}

/* ---------------- 视图 ---------------- */
// 注意：店铺卡片所需的店铺级 metrics 只有 /api/dashboard/overview 返回（ov.shops），
// /api/shops 仅返回店铺基础信息，故此处以 ov.shops 为准。
function layout(ov, products) {
  const k = ov.kpi;
  const kpis = [
    {
      label: "商品总数",
      value: fmt.num(k.product_count),
      foot: `在售 ${k.on_sale_count} · 动销率 <b>${k.on_sale_rate}%</b>`,
    },
    {
      label: "SKU 总数",
      value: fmt.num(k.sku_total),
      foot: `断货 ${k.sku_out_of_stock} · 低库存 ${k.sku_low_stock}`,
    },
    {
      label: "近 30 天 GMV",
      value: fmt.money0(k.gmv_30d),
      foot: `曝光 ${fmt.compact(k.impressions_30d)}`,
    },
    { label: "点击率 CTR", value: fmt.pct(k.ctr_30d), foot: "信息流口径" },
    { label: "转化率 CVR", value: fmt.pct(k.cvr_30d), foot: "点击→成交" },
    { label: "广告 ROI", value: fmt.num(k.roi_30d, 2), foot: "GMV / 花费" },
  ];

  return `
  <div class="grid g3">${kpis.map(kpiCard).join("")}</div>

  <div class="panel mt16">
    <div class="panel-head">
      <h3>核心经营指标走势 <span class="sub">按自然周聚合 · 柱为 GMV，线为 CTR / CVR / ROI</span></h3>
      <span class="tag tag-plain">共 ${ov.trend.length} 个周期</span>
    </div>
    <div class="panel-body">
      ${
        ov.trend.length
          ? comboChart({
              labels: ov.trend.map((t) => t.period.slice(5)),
              bars: ov.trend.map((t) => t.gmv),
              lines: [
                {
                  name: "CTR(%)",
                  color: colors.teal,
                  data: ov.trend.map((t) => t.ctr),
                },
                {
                  name: "CVR(%)",
                  color: colors.warn,
                  data: ov.trend.map((t) => t.cvr),
                },
                {
                  name: "ROI",
                  color: colors.purple,
                  data: ov.trend.map((t) => t.roi),
                },
              ],
              barName: "GMV(¥)",
            })
          : emptyState("暂无经营数据", "请在商品工作台或导入中心回填经营数据")
      }
    </div>
  </div>

  <div class="grid g2 mt16">
    <div class="panel">
      <div class="panel-head"><h3>多店铺概览 <span class="sub">授权状态与店铺级经营指标</span></h3>
        <button class="btn btn-sm" data-act="new-shop">+ 接入店铺</button>
      </div>
      <div class="panel-body" style="display:grid;gap:10px">
        ${(ov.shops || []).map(shopCard).join("") || emptyState("暂无店铺", "请先接入一个店铺")}
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h3>库存预警列表 <span class="sub">低于安全库存 / 断货的 SKU</span></h3>
        <span class="tag tag-danger">${ov.stock_warnings.length} 条</span>
      </div>
      <div class="panel-body ${ov.stock_warnings.length ? "tight" : ""} scroll-y">
        ${
          ov.stock_warnings.length
            ? `<table class="tbl"><thead><tr>
            <th>商品 / SKU</th><th>规格</th><th class="num">库存</th><th class="num">安全线</th><th>状态</th><th></th>
          </tr></thead><tbody>
          ${ov.stock_warnings
            .map(
              (w) => `
            <tr>
              <td><div style="max-width:190px">${esc(fmt.text(w.title, 18))}</div><div class="small muted mono">${esc(w.sku_code)}</div></td>
              <td>${esc(w.spec_value || "—")}</td>
              <td class="num">${w.stock}</td>
              <td class="num">${w.safety_stock}</td>
              <td>${w.stock <= 0 ? '<span class="tag tag-danger">断货</span>' : '<span class="tag tag-warn">低于安全库存</span>'}</td>
              <td class="num"><button class="btn btn-xs" data-act="goto" data-pid="${w.product_id}">处理</button></td>
            </tr>`,
            )
            .join("")}
          </tbody></table>`
            : emptyState("库存健康", "当前没有低于安全库存的 SKU")
        }
      </div>
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head">
      <h3>商品检索与快捷导航 <span class="sub">点击「进入工作台」开始单品闭环运营</span></h3>
      <div class="row tight">
        <input type="text" id="kw" placeholder="搜索商品标题 / 主 SKU / 品类" value="${esc(cache.keyword)}" style="width:230px" />
        <button class="btn btn-sm" data-act="search">搜索</button>
        <button class="btn btn-sm" data-act="goto-import">批量导入</button>
        <button class="btn btn-primary btn-sm" data-act="new-product">+ 快速录入商品</button>
      </div>
    </div>
    <div class="panel-body tight tbl-scroll" id="plist">${productTable(products)}</div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>业务闭环资产沉淀 <span class="sub">各环节累计产出</span></h3></div>
    <div class="panel-body">
      ${donutChart({
        items: [
          {
            label: "商品诊断",
            value: ov.pipeline.diagnoses,
            color: colors.primary,
          },
          {
            label: "创意方案",
            value: ov.pipeline.creatives,
            color: colors.purple,
          },
          {
            label: "生成任务",
            value: ov.pipeline.gen_tasks,
            color: colors.warn,
          },
          { label: "素材文件", value: ov.pipeline.assets, color: colors.teal },
          { label: "投放方案", value: ov.pipeline.campaigns, color: "#f472b6" },
          { label: "复盘报告", value: ov.pipeline.reviews, color: colors.down },
        ],
        centerValue: String(
          Object.values(ov.pipeline).reduce((a, b) => a + b, 0),
        ),
        centerLabel: "累计条目",
      })}
    </div>
  </div>`;
}

function kpiCard(k) {
  return `<div class="kpi"><div class="k-label">${k.label}</div>
    <div class="k-value">${k.value}</div>
    <div class="k-foot">${k.foot}</div></div>`;
}

function shopCard(s) {
  const m = s.metrics;
  const authTag =
    s.auth_status === "authorized"
      ? '<span class="tag tag-success">已授权</span>'
      : s.auth_status === "pending"
        ? '<span class="tag tag-warn">待授权</span>'
        : '<span class="tag tag-danger">授权过期</span>';
  return `<div class="mini-card" data-act="shop-card" data-sid="${s.id}">
    <div class="mc-head">
      <div>
        <div class="mc-title">${esc(s.name)}</div>
        <div class="small muted">${esc(s.platform)} · ${esc(s.seller_id)} · ${authTag}</div>
      </div>
      ${m.stock_warning_count ? `<span class="tag tag-danger">预警 ${m.stock_warning_count}</span>` : ""}
    </div>
    <div class="mc-body">
      <div class="row" style="justify-content:space-between">
        <span>商品 <b>${m.product_count}</b>（在售 ${m.on_sale_count}）</span>
        <span>ROI <b>${fmt.num(m.roi, 2)}</b></span>
      </div>
      <div class="row" style="justify-content:space-between">
        <span>GMV <b>${fmt.money0(m.gmv)}</b></span>
        <span>CTR <b>${fmt.pct(m.ctr)}</b> · CVR <b>${fmt.pct(m.cvr)}</b></span>
      </div>
      <div class="small muted">品类方向：${esc(s.category_focus || "—")}</div>
    </div>
  </div>`;
}

function productTable(rows) {
  if (!rows.length)
    return emptyState("没有匹配的商品", "换个关键词，或先录入商品");
  return `<table class="tbl">
    <thead><tr>
      <th>商品</th><th>店铺 / 平台</th><th>生命周期</th><th>状态</th>
      <th class="num">在售价</th><th class="num">SKU / 库存</th><th class="num">竞品</th>
      <th class="num">近30天GMV</th><th class="num">CTR / CVR</th><th>闭环进度</th><th></th>
    </tr></thead><tbody>
    ${rows
      .map(
        (p) => `
      <tr>
        <td>
          <div style="max-width:250px;font-weight:600">${esc(fmt.text(p.title, 30))}</div>
          <div class="small muted mono">${esc(p.main_sku || "—")} · ${esc(p.category || "未分类")}</div>
        </td>
        <td>${esc(p.shop_name || "—")}<div class="small muted">${esc(p.platform || "")}</div></td>
        <td><span class="tag tag-purple">${LC[p.lifecycle] || p.lifecycle}</span></td>
        <td><span class="tag ${p.status === "on_sale" ? "tag-success" : p.status === "draft" ? "tag-warn" : "tag-plain"}">${PSTATUS[p.status] || p.status}</span></td>
        <td class="num">${fmt.money(p.sell_price)}</td>
        <td class="num">${p.sku_count} / ${fmt.num(p.stock_total)}</td>
        <td class="num">${p.competitor_count}</td>
        <td class="num">${p.gmv_30d ? fmt.money0(p.gmv_30d) : "—"}</td>
        <td class="num small">${p.ctr_30d ? fmt.pct(p.ctr_30d) : "—"} / ${p.cvr_30d ? fmt.pct(p.cvr_30d) : "—"}</td>
        <td>
          <div class="chip-list">
            <span class="tag ${p.diagnosis_count ? "tag-success" : "tag-plain"}">诊断</span>
            <span class="tag ${p.asset_count ? "tag-success" : "tag-plain"}">素材</span>
          </div>
        </td>
        <td class="num"><button class="btn btn-primary btn-xs" data-act="goto" data-pid="${p.id}">进入工作台</button></td>
      </tr>`,
      )
      .join("")}
    </tbody></table>`;
}

/* ---------------- 交互 ---------------- */
function bind(root, ctx) {
  const kw = root.querySelector("#kw");
  if (kw) {
    kw.onkeydown = (e) => {
      if (e.key === "Enter") doSearch(kw.value);
    };
  }

  root.onclick = async (e) => {
    const el = e.target.closest("[data-act]");
    if (!el) return;
    const act = el.dataset.act;

    if (act === "search")
      return doSearch(root.querySelector("#kw")?.value || "");
    if (act === "goto") {
      location.hash = `#/workbench?p=${el.dataset.pid}&tab=archive`;
      return;
    }
    if (act === "goto-import") {
      location.hash = "#/imports";
      return;
    }
    if (act === "new-product") return openProductModal(ctx.refresh);
    if (act === "new-shop") return openShopModal(ctx.refresh);
    if (act === "shop-card") return showShopDetail(el.dataset.sid);
  };
}

async function doSearch(kw) {
  cache.keyword = kw;
  const rows = await getData(`/api/products?keyword=${encodeURIComponent(kw)}`);
  cache.products = rows;
  const box = document.getElementById("plist");
  if (box) box.innerHTML = productTable(rows);
}

async function showShopDetail(sid) {
  const ov = cache.overview;
  const shop = ov.shops.find((s) => String(s.id) === String(sid));
  const products = cache.products.filter(
    (p) => String(p.shop_id) === String(sid),
  );
  const auths = await getData("/api/platform-auths");
  const auth = auths.items.find((a) => a.platform === shop.platform);
  openModal({
    title: `${shop.name} · 店铺详情`,
    body: `
      <div class="grid g2">
        <div>
          <div class="form-grid g2f">
            <div class="field"><label>平台</label><div>${esc(shop.platform)}</div></div>
            <div class="field"><label>接入标识（脱敏）</label><div class="mono">${esc(shop.seller_id)}</div></div>
            <div class="field"><label>授权状态</label><div>${shop.auth_status === "authorized" ? '<span class="tag tag-success">已授权</span>' : '<span class="tag tag-warn">待授权</span>'}</div></div>
            <div class="field"><label>授权范围</label><div>${esc(shop.auth_scope || "—")}</div></div>
            <div class="field"><label>最近同步</label><div>${fmt.date(shop.last_sync_at)}</div></div>
            <div class="field"><label>品类方向</label><div>${esc(shop.category_focus || "—")}</div></div>
          </div>
          <div class="note info mt12">
            <b>合规说明</b><br/>
            平台账号仅保存接入标识（脱敏）与授权状态，密钥以 <code>vault://</code> 引用占位，
            系统中不存储明文密码与 Cookie。当前密钥引用：<span class="mono">${esc(auth?.credential_ref || "（未配置）")}</span>
          </div>
        </div>
        <div>
          <div class="k-label muted small">店铺级指标（近 30 天）</div>
          <div class="grid g2 mt8">
            <div class="kpi"><div class="k-label">GMV</div><div class="k-value" style="font-size:19px">${fmt.money0(shop.metrics.gmv)}</div></div>
            <div class="kpi"><div class="k-label">ROI</div><div class="k-value" style="font-size:19px">${fmt.num(shop.metrics.roi, 2)}</div></div>
            <div class="kpi"><div class="k-label">CTR</div><div class="k-value" style="font-size:19px">${fmt.pct(shop.metrics.ctr)}</div></div>
            <div class="kpi"><div class="k-label">CVR</div><div class="k-value" style="font-size:19px">${fmt.pct(shop.metrics.cvr)}</div></div>
          </div>
        </div>
      </div>
      <div class="mt16"><div class="k-label muted small">该店铺商品（${products.length}）</div>
        <div class="tbl-scroll mt8">${
          products.length
            ? `<table class="tbl">
          <thead><tr><th>商品</th><th>生命周期</th><th class="num">售价</th><th class="num">库存</th><th></th></tr></thead>
          <tbody>${products
            .map(
              (p) => `<tr>
            <td>${esc(fmt.text(p.title, 30))}</td>
            <td>${LC[p.lifecycle] || p.lifecycle}</td>
            <td class="num">${fmt.money(p.sell_price)}</td>
            <td class="num">${fmt.num(p.stock_total)}</td>
            <td class="num"><button class="btn btn-xs btn-primary" data-act="goto" data-pid="${p.id}">工作台</button></td>
          </tr>`,
            )
            .join("")}</tbody></table>`
            : '<div class="empty small">暂无商品</div>'
        }
        </div>
      </div>`,
    width: "wide",
  });
  document.getElementById("modalPanel").addEventListener("click", (e) => {
    const b = e.target.closest('[data-act="goto"]');
    if (b) {
      closeModal();
      location.hash = `#/workbench?p=${b.dataset.pid}&tab=archive`;
    }
  });
}

/* ---------------- 表单 ---------------- */
function openShopModal(refresh) {
  openModal({
    title: "接入新店铺",
    body: `<div class="note info">平台账号仅需填写<b>脱敏接入标识</b>（如 <span class="mono">tmall_****8821</span>）。
      系统不接收也不存储明文密码 / Cookie，密钥请通过平台授权流程以密钥引用方式配置。</div>
      <div class="form-grid mt16">
        <div class="field"><label>店铺名称 <span class="req">*</span></label><input id="s-name" placeholder="如：青野户外旗舰店" /></div>
        <div class="field"><label>所属平台 <span class="req">*</span></label>
          <select id="s-platform">${["天猫", "抖音", "京东", "拼多多", "淘宝", "小红书"].map((p) => `<option>${p}</option>`).join("")}</select></div>
        <div class="field"><label>接入标识（脱敏）</label><input id="s-seller" placeholder="tmall_****8821" /></div>
        <div class="field"><label>品类方向</label><input id="s-focus" placeholder="防晒服饰 / 数码配件" /></div>
        <div class="field"><label>授权状态</label><select id="s-auth">
          <option value="pending">待授权</option><option value="authorized">已授权</option><option value="expired">授权过期</option></select></div>
        <div class="field"><label>授权范围</label><input id="s-scope" placeholder="商品读写、订单只读" /></div>
      </div>`,
    footer: `<button class="btn" data-modal-close="1">取消</button>
             <button class="btn btn-primary" id="s-save">创建店铺</button>`,
  });
  document.getElementById("s-save").onclick = async () => {
    const name = document.getElementById("s-name").value.trim();
    if (!name) return toast("warn", "请填写店铺名称");
    try {
      await postData("/api/shops", {
        name,
        platform: document.getElementById("s-platform").value,
        seller_id: document.getElementById("s-seller").value.trim(),
        category_focus: document.getElementById("s-focus").value.trim(),
        auth_status: document.getElementById("s-auth").value,
        auth_scope: document.getElementById("s-scope").value.trim(),
      });
      closeModal();
      toast("ok", "店铺创建成功");
      refresh();
    } catch {
      /* toast 已提示 */
    }
  };
}

function openProductModal(refresh) {
  const shops = cache.shops || [];
  if (!shops.length) return toast("warn", "请先接入一个店铺");
  openModal({
    title: "快速录入商品（建档）",
    body: `
      <div class="form-grid">
        <div class="field"><label>商品标题 <span class="req">*</span></label><input id="p-title" placeholder="青野 冰感凉感防晒衣 女款 UPF100+" /></div>
        <div class="field"><label>所属店铺 <span class="req">*</span></label>
          <select id="p-shop">${shops.map((s) => `<option value="${s.id}">${esc(s.name)}（${esc(s.platform)}）</option>`).join("")}</select></div>
        <div class="field"><label>品类</label><input id="p-category" placeholder="防晒服饰" /></div>
        <div class="field"><label>品牌</label><input id="p-brand" placeholder="青野" /></div>
        <div class="field"><label>季节</label><input id="p-season" placeholder="夏季" /></div>
        <div class="field"><label>主推 SKU 编码 <span class="req">*</span></label><input id="p-sku" placeholder="QY-FSY-2026-02" /></div>
        <div class="field"><label>吊牌价</label><input id="p-list" type="number" step="0.01" value="259" /></div>
        <div class="field"><label>在售价 <span class="req">*</span></label><input id="p-sell" type="number" step="0.01" value="159" /></div>
        <div class="field"><label>成本价</label><input id="p-cost" type="number" step="0.01" value="62" /></div>
        <div class="field"><label>价格带</label>
          <select id="p-band">${["0-50", "50-100", "100-200", "200-300", "300-500", "500+"].map((b) => `<option ${b === "100-200" ? "selected" : ""}>${b}</option>`).join("")}</select></div>
        <div class="field"><label>生命周期</label>
          <select id="p-life">${Object.entries(LC)
            .map(([v, l]) => `<option value="${v}">${l}</option>`)
            .join("")}</select></div>
        <div class="field"><label>状态</label>
          <select id="p-status">${Object.entries(PSTATUS)
            .map(
              ([v, l]) =>
                `<option value="${v}" ${v === "draft" ? "selected" : ""}>${l}</option>`,
            )
            .join("")}</select></div>
      </div>
      <div class="field mt12"><label>核心卖点（用分号分隔，驱动后续 AI 生成）</label>
        <textarea id="p-points" placeholder="UPF100+ 原纱防晒;凉感面料接触降温 3℃;透气网眼腋下排汗"></textarea></div>
      <div class="form-grid g2f mt12">
        <div class="field"><label>目标人群</label><input id="p-aud" placeholder="22-35 岁城市女性 / 通勤骑行" /></div>
        <div class="field"><label>商品描述</label><input id="p-desc" placeholder="2026 夏季主推款，主打凉感与透气" /></div>
      </div>
      <div class="panel mt16"><div class="panel-head"><h3 style="font-size:13px">多规格 SKU</h3>
        <button class="btn btn-xs" id="add-sku">+ 添加一行</button></div>
        <div class="panel-body tight" id="sku-rows"></div></div>`,
    footer: `<button class="btn" data-modal-close="1">取消</button>
             <button class="btn btn-primary" id="p-save">保存并建档</button>`,
    width: "wide",
  });

  const rows = document.getElementById("sku-rows");
  const addRow = (v = {}) => {
    const div = document.createElement("div");
    div.className = "form-grid";
    div.style.marginBottom = "8px";
    div.innerHTML = `
      <div class="field"><label>SKU 编码</label><input class="k-code" value="${esc(v.code || "")}" placeholder="自动生成" /></div>
      <div class="field"><label>规格名 / 规格值</label>
        <div class="row tight"><input class="k-sn" value="${esc(v.sn || "尺码")}" style="flex:1" /><input class="k-sv" value="${esc(v.sv || "")}" placeholder="M" style="flex:1" /></div></div>
      <div class="field"><label>价格 / 库存 / 安全库存</label>
        <div class="row tight"><input class="k-price" type="number" value="${v.price ?? 159}" style="flex:1" />
        <input class="k-stock" type="number" value="${v.stock ?? 50}" style="flex:1" />
        <input class="k-safety" type="number" value="${v.safety ?? 20}" style="flex:1" /></div></div>`;
    rows.appendChild(div);
  };
  ["M", "L", "XL"].forEach((sv, i) => addRow({ sv, stock: [40, 90, 30][i] }));
  document.getElementById("add-sku").onclick = () => addRow({ sv: "" });

  document.getElementById("p-save").onclick = async () => {
    const title = document.getElementById("p-title").value.trim();
    const mainSku = document.getElementById("p-sku").value.trim();
    if (!title) return toast("warn", "请填写商品标题");
    if (!mainSku) return toast("warn", "请填写主推 SKU 编码");
    const skus = [...rows.querySelectorAll(".form-grid")]
      .map((r, i) => ({
        sku_code:
          r.querySelector(".k-code").value.trim() || `${mainSku}-${i + 1}`,
        spec_name: r.querySelector(".k-sn").value.trim() || "规格",
        spec_value: r.querySelector(".k-sv").value.trim(),
        price: Number(r.querySelector(".k-price").value) || 0,
        stock: Number(r.querySelector(".k-stock").value) || 0,
        safety_stock: Number(r.querySelector(".k-safety").value) || 10,
      }))
      .filter((s) => s.spec_value || s.sku_code);
    try {
      const r = await postData("/api/products", {
        shop_id: Number(document.getElementById("p-shop").value),
        title,
        category: document.getElementById("p-category").value.trim(),
        brand: document.getElementById("p-brand").value.trim(),
        season: document.getElementById("p-season").value.trim(),
        main_sku: mainSku,
        list_price: Number(document.getElementById("p-list").value) || 0,
        sell_price: Number(document.getElementById("p-sell").value) || 0,
        cost_price: Number(document.getElementById("p-cost").value) || 0,
        price_band: document.getElementById("p-band").value,
        lifecycle: document.getElementById("p-life").value,
        status: document.getElementById("p-status").value,
        selling_points: document.getElementById("p-points").value,
        target_audience: document.getElementById("p-aud").value.trim(),
        description: document.getElementById("p-desc").value.trim(),
        skus,
      });
      closeModal();
      toast("ok", "商品建档成功", `已创建 ${skus.length} 个 SKU`);
      refresh();
      setTimeout(() => {
        location.hash = `#/workbench?p=${r.id}&tab=archive`;
      }, 350);
    } catch {
      /* toast 已提示 */
    }
  };
}
