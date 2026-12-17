/* 批量导入与数据中心页
 *
 * 解析与校验链路（需求 2.6.5「客户端解析校验与错误行高亮反馈」）：
 *   ① 文件拖入 → 浏览器内直接解析（CSV/TSV/XLSX，零第三方库）→ 立即校验 → 错误行高亮
 *   ② 需要查库的检查（店铺/商品/SKU 是否存在等）由「服务端权威校验」兜底
 *   ③ 提交导入仍走服务端局部事务，逐行入库，错误行不影响其他行
 */
import {
  api,
  getData,
  fmt,
  esc,
  toast,
  openModal,
  skeleton,
  emptyState,
} from "../api.js";
import { parseTableFile } from "../sheet.js";
import { autoMapping, validateClient } from "../validate.js";

const KINDS = [
  { key: "product", label: "商品信息", desc: "批量建档商品基础属性" },
  { key: "sku", label: "SKU 库存", desc: "按 SKU 编码批量更新库存与价格" },
  {
    key: "metrics",
    label: "经营数据",
    desc: "批量回填曝光 / 点击 / 转化 / GMV",
  },
];

let schemas = null;
let curKind = "metrics";
let curFile = null;
let parsed = null; // { headers, rows, delimiter }
let mapping = {}; // 表头 → 字段 key
let lastResult = null; // { source, total_rows, ok_rows, error_rows, errors, oks, missing_required }
let submitting = false;

export async function render(root, { refresh }) {
  root.innerHTML = skeleton("正在加载导入中心…");
  schemas = await getData("/api/import/schemas");
  const batches = await getData("/api/import/batches");
  root.innerHTML = layout(batches);
  bind(root, { refresh });
  if (parsed && lastResult) paintResult();
}

function layout(batches) {
  const s = schemas[curKind];
  return `
  <div class="grid g3">
    ${KINDS.map(
      (
        k,
      ) => `<div class="mini-card ${k.key === curKind ? "selected" : ""}" data-act="kind" data-kind="${k.key}" style="cursor:pointer">
      <div class="mc-head"><div class="mc-title">${k.label}</div>
        ${k.key === curKind ? '<span class="tag tag-primary">当前</span>' : ""}</div>
      <div class="mc-body">${k.desc}</div>
      <div class="mc-foot"><span class="tag tag-plain">${schemas[k.key].fields.length} 个字段</span>
        <span class="tag tag-plain">${schemas[k.key].fields.filter((f) => f.required).length} 个必填</span></div>
    </div>`,
    ).join("")}
  </div>

  <div class="panel mt16">
    <div class="panel-head">
      <h3>① 下载导入模板 <span class="sub">${esc(s.desc)}</span></h3>
      <div class="row tight">
        <a class="btn btn-sm" href="/api/import/templates/${curKind}?format=xlsx" download>下载 Excel 模板 (.xlsx)</a>
        <a class="btn btn-sm" href="/api/import/templates/${curKind}?format=csv" download>下载 CSV 模板 (.csv)</a>
      </div>
    </div>
    <div class="panel-body tight">
      <div class="tbl-scroll"><table class="tbl">
        <thead><tr><th>字段</th><th>说明</th><th>类型</th><th>必填</th><th>表头别名（自动映射）</th></tr></thead>
        <tbody>${s.fields
          .map(
            (f) => `<tr>
          <td class="mono">${esc(f.key)}</td>
          <td>${esc(f.label)}</td>
          <td><span class="tag tag-plain">${f.type}${f.enum ? " · " + f.enum.join("/") : ""}</span></td>
          <td>${f.required ? '<span class="tag tag-danger">必填</span>' : '<span class="tag tag-plain">可选</span>'}</td>
          <td class="small muted">${esc((f.aliases || []).slice(0, 4).join(" / "))}</td>
        </tr>`,
          )
          .join("")}</tbody></table></div>
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>② 上传文件 <span class="sub">支持 .xlsx / .xlsm / .csv / .tsv，可拖拽</span></h3>
      ${curFile ? `<span class="tag tag-primary">${esc(curFile.name)} · ${(curFile.size / 1024).toFixed(1)} KB</span>` : ""}</div>
    <div class="panel-body">
      <div class="dropzone" id="dz">
        <div class="dz-ico">⬆</div>
        <div class="dz-title">把表格文件拖到这里，或点击选择文件</div>
        <div class="dz-sub">选中文件即在<b>浏览器内完成解析与校验</b>，错误行立即高亮，无需等待服务端往返</div>
        <input type="file" id="fileInput" accept=".xlsx,.xlsm,.csv,.tsv,.txt" hidden />
      </div>
      <div class="row mt12">
        ${curFile ? '<button class="btn" id="btnClear">移除文件</button>' : ""}
        <button class="btn" id="btnServer" ${parsed ? "" : "disabled"}>服务端权威校验（含库内关联检查）</button>
        <span class="small muted">客户端预检覆盖：必填 / 类型 / 数值逻辑（点击≤曝光、转化≤点击）/ 日期顺序 / 批内重复；服务端额外校验店铺、商品、SKU 是否存在于系统</span>
      </div>
    </div>
  </div>

  <div id="resultBox"></div>

  <div class="panel mt16">
    <div class="panel-head"><h3>导入历史批次 <span class="sub">局部事务：错误行不影响其他行入库</span></h3>
      <span class="tag tag-plain">${batches.length} 批</span></div>
    <div class="panel-body tight tbl-scroll">
      ${
        batches.length
          ? `<table class="tbl">
        <thead><tr><th>批次</th><th>类型</th><th>文件</th><th class="num">总行</th><th class="num">成功</th><th class="num">失败</th><th>操作人</th><th>时间</th><th></th></tr></thead>
        <tbody>${batches
          .map(
            (b) => `<tr>
          <td class="mono">#${b.id}</td>
          <td>${esc(schemas[b.kind]?.label || b.kind)}</td>
          <td>${esc(fmt.text(b.filename, 28))}</td>
          <td class="num">${b.total_rows}</td>
          <td class="num"><span class="up">${b.ok_rows}</span></td>
          <td class="num">${b.error_rows ? `<span class="down">${b.error_rows}</span>` : 0}</td>
          <td>${esc(b.created_by || "—")}</td>
          <td class="small muted">${fmt.date(b.created_at)}</td>
          <td class="num"><button class="btn btn-xs" data-act="batch-detail" data-bid="${b.id}">明细</button></td>
        </tr>`,
          )
          .join("")}</tbody></table>`
          : emptyState("暂无导入记录")
      }
    </div>
  </div>`;
}

/* ---------------- 结果面板（客户端预检 / 服务端权威校验 共用） ---------------- */
function resultPanel() {
  const v = lastResult;
  const s = schemas[curKind];
  const fields = s.fields;
  const isClient = v.source === "client";
  const errMap = new Map();
  for (const e of v.errors) errMap.set(e.row_no, e.errors);

  // 预览表：客户端模式直接用原始行；服务端模式用 sample + 错误行
  const rowsToShow = [];
  if (parsed) {
    parsed.rows.forEach((raw, i) => rowsToShow.push({ row_no: i + 2, raw }));
  } else {
    for (const r of (v.oks || []).slice(0, 10)) {
      rowsToShow.push({ row_no: r._row_no, raw: fields.map((f) => r[f.key]) });
    }
    for (const e of v.errors) {
      rowsToShow.push({
        row_no: e.row_no,
        raw: fields.map((f) => (e.raw || {})[f.key]),
      });
    }
  }
  rowsToShow.sort((a, b) => a.row_no - b.row_no);
  const shown = rowsToShow.slice(0, 30);
  const objMode = !parsed;

  return `
  <div class="panel mt16">
    <div class="panel-head">
      <h3>③ 字段映射 <span class="sub">自动匹配结果，可手动调整</span></h3>
      <div class="row tight">
        <span class="parse-badge ${isClient ? "" : "srv"}">${isClient ? "⚡ 客户端预检" : "🛡 服务端权威校验"}</span>
        ${parsed?.delimiter ? `<span class="tag tag-plain">${esc(parsed.delimiter)}</span>` : ""}
      </div>
    </div>
    <div class="panel-body">
      ${v.missing_required?.length ? `<div class="note danger mb12">缺少必填字段映射：${esc(v.missing_required.join("、"))}</div>` : ""}
      <div class="grid g2">
        ${(parsed?.headers || [])
          .filter(Boolean)
          .map(
            (hd) => `
          <div class="map-row ${mapping[hd] ? "" : "unmapped"}">
            <div class="src" title="${esc(hd)}">${esc(hd)}</div>
            <div class="arrow">→</div>
            <select class="map-sel" data-hd="${esc(hd)}">
              <option value="">（忽略此列）</option>
              ${fields
                .map(
                  (
                    f,
                  ) => `<option value="${f.key}" ${mapping[hd] === f.key ? "selected" : ""}>
                ${esc(f.label)}${f.required ? " *" : ""}</option>`,
                )
                .join("")}
            </select>
          </div>`,
          )
          .join("")}
      </div>
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>④ 校验结果 <span class="sub">文件：${esc(curFile?.name || "")}</span></h3>
      <div class="row tight">
        <span class="tag tag-success">可导入 ${v.ok_rows} 行</span>
        ${v.error_rows ? `<span class="tag tag-danger">错误 ${v.error_rows} 行</span>` : ""}
        <span class="tag tag-plain">总计 ${v.total_rows} 行</span>
      </div></div>
    <div class="panel-body">
      ${
        v.error_rows
          ? `<div class="k-label muted small">错误行明细（提交时这些行会被跳过，其余行正常入库）</div>
        <div class="scroll-y mt8">${v.errors
          .map(
            (e) => `<div class="err-row">
          <span class="er-no">第 ${e.row_no} 行</span>：${e.errors.map(esc).join("；")}
        </div>`,
          )
          .join("")}</div>`
          : '<div class="note ok">全部行校验通过，可安全提交</div>'
      }

      <div class="k-label muted small mt16">数据预览（错误行整行高亮，最多 30 行）</div>
      <div class="tbl-scroll mt8"><table class="tbl">
        <thead><tr><th>行号</th>${fields.map((f) => `<th>${esc(f.label)}</th>`).join("")}<th>校验</th></tr></thead>
        <tbody>${shown
          .map((r) => {
            const errs = errMap.get(r.row_no);
            return `<tr class="${errs ? "tr-error" : "tr-ok"}"><td class="mono">${r.row_no}</td>
            ${fields
              .map((f, i) => {
                let val;
                if (objMode) {
                  const raw = r.raw?.[i];
                  val = Array.isArray(raw) ? raw.join(";") : raw;
                } else {
                  val = r.raw?.[i];
                }
                return `<td>${esc(val === undefined || val === null || val === "" ? "—" : String(val))}</td>`;
              })
              .join("")}
            <td class="mono">${errs ? `<span class="cell-err">${esc(errs.join("；"))}</span>` : "通过"}</td>
          </tr>`;
          })
          .join("")}</tbody></table></div>

      <div class="row mt16">
        <button class="btn btn-primary" id="btnCommit" ${v.ok_rows && !submitting ? "" : "disabled"}>
          ${submitting ? "提交中…" : `提交导入（${v.ok_rows} 行）`}</button>
        ${isClient ? '<button class="btn" id="btnServer2">先做服务端权威校验</button>' : ""}
        <span class="small muted">提交采用局部事务控制：逐行入库，单行失败不影响其他行，失败明细完整保留</span>
      </div>
    </div>
  </div>`;
}

function paintResult() {
  const box = document.getElementById("resultBox");
  if (!box) return;
  box.innerHTML = lastResult ? resultPanel() : "";
  bindResult();
}

/* ---------------- 交互 ---------------- */
function bind(root, ctx) {
  const dz = root.querySelector("#dz");
  const input = root.querySelector("#fileInput");

  root.onclick = async (e) => {
    const el = e.target.closest("[data-act]");
    if (el?.dataset.act === "kind") {
      curKind = el.dataset.kind;
      clearFile();
      ctx.refresh();
      return;
    }
    if (el?.dataset.act === "batch-detail") {
      showBatch(el.dataset.bid);
      return;
    }
    if (e.target.closest("#btnClear")) {
      clearFile();
      ctx.refresh();
      return;
    }
    if (e.target.closest("#btnServer") || e.target.closest("#btnServer2")) {
      doServerPreview();
      return;
    }
    if (e.target.closest("#btnCommit")) {
      doCommit(ctx);
      return;
    }
  };

  dz.onclick = () => input.click();
  dz.ondragover = (e) => {
    e.preventDefault();
    dz.classList.add("over");
  };
  dz.ondragleave = () => dz.classList.remove("over");
  dz.ondrop = (e) => {
    e.preventDefault();
    dz.classList.remove("over");
    if (e.dataTransfer.files.length) setFile(e.dataTransfer.files[0], ctx);
  };
  input.onchange = () => {
    if (input.files.length) setFile(input.files[0], ctx);
  };
}

function bindResult() {
  const box = document.getElementById("resultBox");
  if (!box) return;
  box.querySelectorAll(".map-sel").forEach((sel) => {
    sel.onchange = () => {
      mapping[sel.dataset.hd] = sel.value;
      // 映射变化后用客户端规则立即重新校验，无需等待服务端
      if (parsed) runClientCheck();
    };
  });
}

function clearFile() {
  curFile = null;
  parsed = null;
  lastResult = null;
  mapping = {};
}

/* ---------------- 客户端解析 + 校验（即时反馈） ---------------- */
async function setFile(f, ctx) {
  curFile = f;
  parsed = null;
  lastResult = null;
  mapping = {};
  ctx.refresh();
  const box = document.getElementById("resultBox");
  if (box) box.innerHTML = skeleton(`正在浏览器内解析 ${esc(f.name)} …`);
  try {
    parsed = await parseTableFile(f);
    mapping = autoMapping(parsed.headers, schemas[curKind]);
    runClientCheck();
    const v = lastResult;
    if (v.error_rows)
      toast(
        "warn",
        `客户端预检发现 ${v.error_rows} 行问题`,
        "错误行已高亮，修正后可重新上传",
      );
    else toast("ok", "客户端预检通过", `${v.ok_rows} 行格式与逻辑校验均通过`);
  } catch (err) {
    parsed = null;
    lastResult = null;
    if (box) {
      box.innerHTML = `<div class="panel mt16"><div class="panel-body">
        <div class="note danger">客户端解析失败：${esc(err.message)}</div>
        <div class="small muted mt8">可改用 CSV 模板重新导出，或点击「服务端权威校验」交由服务端解析。</div></div></div>`;
    }
  }
}

function runClientCheck() {
  lastResult = validateClient(
    curKind,
    schemas[curKind],
    parsed.headers,
    parsed.rows,
    mapping,
  );
  paintResult();
}

/* ---------------- 服务端权威校验 ---------------- */
async function doServerPreview() {
  if (!curFile) return;
  const box = document.getElementById("resultBox");
  box.innerHTML = skeleton("正在由服务端做权威校验（含库内关联检查）…");
  const fd = new FormData();
  fd.append("kind", curKind);
  fd.append("file", curFile);
  fd.append("mapping", JSON.stringify(mapping));
  try {
    const r = await api.upload("/api/import/preview", fd);
    const pv = r.data;
    lastResult = {
      source: "server",
      total_rows: pv.total_rows,
      ok_rows: pv.ok_rows,
      error_rows: pv.error_rows,
      errors: pv.errors || [],
      oks: pv.sample || [],
      missing_required: pv.missing_required || [],
    };
    if (pv.mapping && Object.keys(pv.mapping).length)
      mapping = { ...mapping, ...pv.mapping };
    paintResult();
    if (pv.error_rows)
      toast(
        "warn",
        `服务端校验发现 ${pv.error_rows} 行错误`,
        "已在下方列出错误行明细",
      );
    else toast("ok", "服务端校验通过", `${pv.ok_rows} 行可导入`);
  } catch (e) {
    box.innerHTML = `<div class="panel mt16"><div class="panel-body"><div class="note danger">${esc(e.message)}</div></div></div>`;
  }
}

async function doCommit(ctx) {
  if (!curFile || submitting) return;
  submitting = true;
  paintResult();
  const fd = new FormData();
  fd.append("kind", curKind);
  fd.append("file", curFile);
  fd.append("mapping", JSON.stringify(mapping));
  try {
    const r = await api.upload("/api/import/commit", fd);
    const d = r.data;
    toast(
      "ok",
      `导入完成：成功 ${d.ok_rows} 行`,
      d.error_rows
        ? `失败 ${d.error_rows} 行（明细已保留在批次 #${d.batch_id}）`
        : "全部行入库成功",
    );
    clearFile();
    ctx.refresh();
  } catch (e) {
    toast("danger", "导入失败", e.message);
  } finally {
    submitting = false;
  }
}

async function showBatch(bid) {
  const b = await getData(`/api/import/batches/${bid}`);
  openModal({
    title: `导入批次 #${b.id} · 明细`,
    body: `
      <div class="grid g4">
        ${[
          ["类型", schemas[b.kind]?.label || b.kind],
          ["文件", b.filename],
          ["总行数", b.total_rows],
          ["成功", b.ok_rows],
          ["失败", b.error_rows],
          ["状态", b.status],
          ["操作人", b.created_by],
          ["时间", fmt.date(b.created_at)],
        ]
          .map(
            ([
              k,
              v,
            ]) => `<div class="kpi" style="padding:10px"><div class="k-label">${k}</div>
            <div class="k-value" style="font-size:13px">${esc(String(v ?? "—"))}</div></div>`,
          )
          .join("")}
      </div>
      <div class="mt16"><div class="k-label muted small">字段映射</div>
        <div class="chip-list mt8">${
          Object.entries(b.mapping_json || {})
            .map(
              ([k, v]) =>
                `<span class="tag tag-plain">${esc(k)} → ${esc(v)}</span>`,
            )
            .join("") || "—"
        }</div></div>
      <div class="mt16"><div class="k-label muted small">错误行明细（${(b.errors_json || []).length}）</div>
        <div class="scroll-y mt8">${
          (b.errors_json || [])
            .map(
              (e) => `<div class="err-row">
          <span class="er-no">第 ${e.row_no} 行</span>：${(e.errors || []).map(esc).join("；")}</div>`,
            )
            .join("") || '<div class="note ok">无错误行</div>'
        }</div></div>`,
    width: "wide",
  });
}
