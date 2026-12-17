/* 素材审核队列页 */
import {
  getData,
  postData,
  fmt,
  esc,
  toast,
  openModal,
  promptDialog,
  skeleton,
  emptyState,
  ASTATUS,
} from "../api.js";

let rows = [];
let filter = "pending";

export async function render(root, { refresh }) {
  root.innerHTML = skeleton("正在加载素材审核队列…");
  rows = await getData("/api/assets/review-queue");
  root.innerHTML = layout();
  bind(root, { refresh });
}

function layout() {
  const pending = rows.filter((r) => r.status === "pending");
  const approved = rows.filter((r) => r.status === "approved");
  const list = rows.filter((r) => r.status === filter);
  return `
  <div class="grid g4">
    <div class="kpi"><div class="k-label">待审核</div><div class="k-value">${pending.length}</div>
      <div class="k-foot">跨商品汇总</div></div>
    <div class="kpi"><div class="k-label">已通过</div><div class="k-value">${approved.length}</div>
      <div class="k-foot">可进入投放素材池</div></div>
    <div class="kpi"><div class="k-label">素材文件总数</div><div class="k-value">${rows.length}</div>
      <div class="k-foot">图片 + 视频素材</div></div>
    <div class="kpi"><div class="k-label">审核动作留痕</div><div class="k-value">${rows.filter((r) => r.reviewed_by).length}</div>
      <div class="k-foot">记录审核人与时间</div></div>
  </div>

  <div class="panel mt16">
    <div class="panel-head">
      <h3>待审核素材队列 <span class="sub">审核 / 打标 / 归档，全程留痕</span></h3>
      <div class="row tight">
        ${[
          ["pending", "待审核"],
          ["approved", "已通过"],
          ["rejected", "已驳回"],
          ["archived", "已归档"],
        ]
          .map(
            ([k, l]) =>
              `<button class="btn btn-xs ${filter === k ? "btn-primary" : ""}" data-act="filter" data-f="${k}">${l}</button>`,
          )
          .join("")}
      </div>
    </div>
    <div class="panel-body">
      ${list.length ? `<div class="card-grid">${list.map(card).join("")}</div>` : emptyState("该状态下暂无素材", "可在商品工作台发起异步生成任务来产出素材")}
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>审核规范 <span class="sub">AI 生成内容必须经过人工确认</span></h3></div>
    <div class="panel-body">
      <div class="grid g3">
        <div class="note info"><b>① 文案合规</b><br/>检查是否含绝对化用语、承诺性表述、未授权品牌名；系统会提供自动合规自检结果作为参考。</div>
        <div class="note info"><b>② 视觉质量</b><br/>构图是否清晰、文案在移动端是否可读、主体是否完整、是否与商品档案一致。</div>
        <div class="note info"><b>③ 主张一致性</b><br/>素材主张须与商品核心卖点矩阵一致，不得夸大或与详情页承诺冲突。</div>
      </div>
    </div>
  </div>`;
}

function card(a) {
  const ver = a.version || 1;
  const verTotal = a.version_total || 1;
  return `<div class="mini-card">
    <a href="/api/assets/${a.id}/file" target="_blank" class="asset-thumb ${a.kind === "video" ? "wide" : ""}">
      <img src="/api/assets/${a.id}/file" loading="lazy" /></a>
    <div class="mc-head mt8">
      <div class="mc-title" style="font-size:12px">${esc(fmt.text(a.name, 24))}</div>
      <span class="tag ${a.status === "approved" ? "tag-success" : a.status === "rejected" ? "tag-danger" : "tag-warn"}">${ASTATUS[a.status] || a.status}</span>
    </div>
    <div class="row tight mt8" style="gap:5px">
      <span class="tag tag-primary">v${ver}${verTotal > 1 ? ` / 共 ${verTotal} 版` : ""}</span>
      <span class="tag tag-plain">${a.kind === "video" ? "视频" : "图片"}</span>
      ${a.creative_title ? `<span class="tag tag-plain">${esc(fmt.text(a.creative_title, 16))}</span>` : ""}
    </div>
    <div class="small muted mt8">${esc(fmt.text(a.product_title, 22))}</div>
    <div class="small muted mt8">归属素材库：商品 #${a.product_id}</div>
    ${a.reviewed_by ? `<div class="small muted">审核：${esc(a.reviewed_by)} · ${fmt.date(a.reviewed_at)}</div>` : ""}
    <div class="mc-foot">
      <button class="btn btn-xs" data-act="preview" data-aid="${a.id}">预览</button>
      ${a.creative_id ? `<button class="btn btn-xs" data-act="versions" data-cid="${a.creative_id}" data-pid="${a.product_id}">历史版本</button>` : ""}
      ${a.status !== "approved" ? `<button class="btn btn-xs btn-ok" data-act="review" data-aid="${a.id}" data-op="approve">通过</button>` : ""}
      ${a.status !== "rejected" ? `<button class="btn btn-xs btn-danger" data-act="review" data-aid="${a.id}" data-op="reject">驳回</button>` : ""}
      <button class="btn btn-xs" data-act="compliance" data-aid="${a.id}">合规自检</button>
      ${a.status !== "archived" ? `<button class="btn btn-xs" data-act="review" data-aid="${a.id}" data-op="archive">归档</button>` : ""}
    </div>
  </div>`;
}

function bind(root, ctx) {
  root.onclick = async (e) => {
    const el = e.target.closest("[data-act]");
    if (!el) return;
    const act = el.dataset.act;

    if (act === "filter") {
      filter = el.dataset.f;
      ctx.refresh();
      return;
    }

    if (act === "preview") {
      const a = rows.find((x) => String(x.id) === el.dataset.aid);
      openModal({
        title: `素材预览 · ${a.name}`,
        body: `<div class="lightbox"><img src="/api/assets/${a.id}/file" /></div>
          <div class="grid g4 mt16">
            ${[
              ["类型", a.kind],
              ["状态", ASTATUS[a.status]],
              ["尺寸", `${a.width}×${a.height}`],
              ["归属商品", fmt.text(a.product_title, 14)],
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
          <div class="note info mt16"><b>生成提示词</b><br/><span class="small mono">${esc(fmt.text(a.meta_json?.prompt || "由商品档案与创意方案自动拼装（含卖点、人群、构图与合规要求）", 500))}</span></div>`,
        footer: `<a class="btn" href="/api/assets/${a.id}/download" download>下载</a>
                 <a class="btn" href="#/workbench?p=${a.product_id}&tab=creative" data-modal-close="1">进入商品工作台</a>
                 <button class="btn btn-primary" data-modal-close="1">关闭</button>`,
        width: "wide",
      });
      return;
    }

    if (act === "review") {
      const op = el.dataset.op;
      let note = "";
      if (op === "reject") {
        note = await promptDialog({
          title: "驳回素材",
          label: "请填写驳回原因（会记录到审计日志）",
          def: "画面信息与主图主张不一致，请调整后重新生成",
          required: true,
          okText: "确认驳回",
        });
        if (note === null) return;
      } else if (op === "approve") {
        note = "审核通过，可进入投放素材池";
      }
      await postData(`/api/assets/${el.dataset.aid}/review`, {
        action: op,
        note,
      });
      toast("ok", "素材状态已更新", "审核人与时间已记录");
      ctx.refresh();
      return;
    }

    if (act === "versions") {
      const cid = el.dataset.cid;
      const groups = await getData(
        `/api/products/${el.dataset.pid}/asset-versions`,
      );
      const g = (groups || []).find(
        (x) => String(x.creative_id) === String(cid),
      );
      openModal({
        title: `素材历史版本 · ${g?.creative_title || "创意 #" + cid}`,
        body: g
          ? `
          <div class="note info">同一创意每重新生成一次即递增版本号；同一次生成产出的全部文件共享同一版本。</div>
          <div class="mt12 tbl-scroll"><table class="tbl">
            <thead><tr><th>版本</th><th>文件</th><th>类型</th><th>状态</th><th>生成时间</th></tr></thead>
            <tbody>${g.version_list
              .map((v) =>
                v.assets
                  .map(
                    (x, i) => `<tr>
              <td class="mono">${i === 0 ? `<b>v${v.version}</b>` : ""}${i === 0 && v.version === g.latest_version ? ' <span class="tag tag-primary">最新</span>' : ""}</td>
              <td>${esc(x.name)}</td>
              <td>${x.kind === "video" ? "视频" : "图片"}</td>
              <td><span class="tag tag-plain">${ASTATUS[x.status] || x.status}</span></td>
              <td class="small muted">${fmt.date(x.created_at)}</td>
            </tr>`,
                  )
                  .join(""),
              )
              .join("")}</tbody></table></div>`
          : '<div class="note warn">未找到该创意的版本记录</div>',
        width: "wide",
      });
      return;
    }

    if (act === "compliance") {
      const r = await postData(
        `/api/assets/${el.dataset.aid}/compliance-check`,
        {},
      );
      const d = r.data;
      openModal({
        title: "素材合规自检结果",
        body: d.passed
          ? `<div class="note ok">自检通过：对外文案未命中绝对化用语、承诺性表述与指名竞品。</div>`
          : `<div class="note danger"><b>命中 ${d.issues.length} 条风险项</b></div>
             <div class="tbl-scroll mt12"><table class="tbl"><thead><tr><th>规则</th><th>命中词</th><th>等级</th><th>修改建议</th></tr></thead>
             <tbody>${d.issues
               .map(
                 (i) => `<tr><td>${esc(i.rule)}</td><td>${esc(i.hit)}</td>
               <td><span class="tag ${i.level === "high" ? "tag-danger" : "tag-warn"}">${esc(i.level)}</span></td>
               <td>${esc(i.suggest)}</td></tr>`,
               )
               .join("")}</tbody></table></div>`,
        width: "wide",
      });
    }
  };
}
