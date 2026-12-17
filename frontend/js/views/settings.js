/* 系统与服务配置页 */
import {
  getData,
  postData,
  api,
  fmt,
  esc,
  toast,
  openModal,
  closeModal,
  skeleton,
  emptyState,
} from "../api.js";

let cfg = null;
let sys = null;
let auths = null;
let shops = [];
let logs = [];

const SECTION_META = {
  llm: {
    title: "大语言模型服务",
    desc: "驱动商品诊断、主图策略、分镜脚本、投放建议与复盘报告的结构化生成",
  },
  image_service: {
    title: "图像生成服务",
    desc: "异步任务队列中的生图执行器（图片素材产出）",
  },
  video_service: {
    title: "视频生成服务",
    desc: "异步任务队列中的生视频执行器（视频素材产出）",
  },
  rag: {
    title: "知识库与检索参数",
    desc: "文档切块、检索条数与混合检索权重（BM25 + 向量）",
  },
  queue: {
    title: "异步任务队列与并发配额",
    desc: "并发线程数、失败重试、超时回收、心跳与轮询节奏",
  },
  compliance: {
    title: "合规与安全边界",
    desc: "资金安全、凭据策略与人工审批闸门（部分为只读硬约束）",
  },
};

const READONLY_KEYS = {
  compliance: [
    "allow_auto_ad_launch",
    "allow_plaintext_credential",
    "require_approval_for_campaign",
  ],
};

const KEY_LABEL = {
  provider: "服务提供方",
  base_url: "接口地址",
  api_key: "API 密钥",
  model: "模型名称",
  temperature: "温度（0-2）",
  max_tokens: "最大输出 Token",
  timeout_sec: "超时时间（秒）",
  enabled: "启用",
  size: "生成尺寸",
  duration_sec: "视频时长（秒）",
  simulated_latency_sec: "模拟耗时（秒，离线模式）",
  embedding_model: "向量模型",
  top_k: "检索条数 top_k",
  chunk_size: "切块大小（字符）",
  chunk_overlap: "切块重叠（字符）",
  hybrid_alpha: "向量权重 α（BM25 权重 = 1-α）",
  max_concurrency: "并发工作线程数",
  max_retry: "失败自动重试次数",
  retry_backoff_sec: "重试退避基数（秒）",
  poll_interval_sec: "调度轮询间隔（秒）",
  heartbeat_sec: "心跳/超时扫描间隔（秒）",
  task_timeout_sec: "任务超时回收阈值（秒）",
  allow_auto_ad_launch: "允许自动创建广告计划并扣费",
  allow_plaintext_credential: "允许保存明文凭据",
  require_approval_for_campaign: "投放方案需人工审批",
};

export async function render(root, { refresh }) {
  root.innerHTML = skeleton("正在加载系统配置…");
  const [s, st, a, sh, l] = await Promise.all([
    getData("/api/settings"),
    getData("/api/system/status"),
    getData("/api/platform-auths"),
    getData("/api/shops"),
    getData("/api/audit-logs?limit=60"),
  ]);
  cfg = s;
  sys = st;
  auths = a;
  shops = sh || [];
  logs = l;
  root.innerHTML = layout();
  bind(root, { refresh });
}

function layout() {
  const q = sys.queue;
  return `
  <div class="grid g4">
    <div class="kpi"><div class="k-label">大模型引擎</div><div class="k-value" style="font-size:17px">${sys.ai.engine === "openai_compatible" ? "在线模型" : "离线内置引擎"}</div>
      <div class="k-foot">调用 ${sys.ai.total_calls} 次</div></div>
    <div class="kpi"><div class="k-label">任务队列</div><div class="k-value" style="font-size:17px">并发 ${q.concurrency}</div>
      <div class="k-foot">排队 ${q.queue_depth} · 进行中 ${q.active_workers}</div></div>
    <div class="kpi"><div class="k-label">知识库</div><div class="k-value" style="font-size:17px">${sys.kb.documents} 篇</div>
      <div class="k-foot">${sys.kb.chunks} 个检索片段</div></div>
    <div class="kpi"><div class="k-label">自动投放扣费</div><div class="k-value" style="font-size:17px" style="color:var(--success)">永久关闭</div>
      <div class="k-foot">合规硬约束</div></div>
  </div>

  <div class="grid g2 mt16">
    ${Object.keys(SECTION_META).map(sectionForm).join("")}
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>店铺接入管理 <span class="sub">主营类目 / 授权范围 / 授权状态</span></h3>
      <span class="tag tag-plain">${shops.length} 家店铺</span></div>
    <div class="panel-body">
      <div class="note info">店铺账号只保存脱敏后的接入标识（如 tmall_****8821），不保存任何明文密码或 Cookie。</div>
      <div class="tbl-scroll mt12"><table class="tbl">
        <thead><tr><th>店铺</th><th>平台</th><th>商户标识（脱敏）</th><th>主营类目</th>
          <th>授权范围</th><th>状态</th><th>最近同步</th><th></th></tr></thead>
        <tbody>${shops
          .map(
            (s) => `<tr>
          <td>${esc(s.name)}</td><td><span class="tag tag-plain">${esc(s.platform)}</span></td>
          <td class="mono">${esc(s.seller_id)}</td>
          <td class="small">${esc(s.category_focus || "—")}</td>
          <td class="small muted">${esc(s.auth_scope || "—")}</td>
          <td>${
            s.auth_status === "authorized"
              ? '<span class="tag tag-success">已授权</span>'
              : s.auth_status === "expired"
                ? '<span class="tag tag-danger">已过期</span>'
                : '<span class="tag tag-warn">待授权</span>'
          }</td>
          <td class="small muted">${fmt.date(s.last_sync_at)}</td>
          <td class="num"><button class="btn btn-xs" data-act="edit-shop" data-sid="${s.id}">编辑</button></td>
        </tr>`,
          )
          .join("")}</tbody></table></div>
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>平台授权占位 <span class="sub">仅保存接入标识与脱敏状态</span></h3></div>
    <div class="panel-body">
      <div class="note info">${esc(auths.notice)}</div>
      <div class="tbl-scroll mt12"><table class="tbl">
        <thead><tr><th>平台</th><th>商户标识（脱敏）</th><th>授权类型</th><th>密钥引用</th><th>状态</th><th>到期</th><th></th></tr></thead>
        <tbody>${auths.items
          .map(
            (a) => `<tr>
          <td>${esc(a.platform)}</td><td class="mono">${esc(a.merchant_hint || "—")}</td>
          <td>${esc(a.auth_type)}</td>
          <td class="mono small">${esc(a.credential_ref || "（未配置）")}</td>
          <td>${a.status === "authorized" ? '<span class="tag tag-success">已授权</span>' : '<span class="tag tag-warn">待配置</span>'}</td>
          <td class="small muted">${fmt.date(a.expire_at)}</td>
          <td class="num"><button class="btn btn-xs" data-act="edit-auth" data-aid="${a.id}">配置</button></td>
        </tr>`,
          )
          .join("")}</tbody></table></div>
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>RAG 知识库检索测试 <span class="sub">验证混合检索效果</span></h3>
      <span class="tag tag-plain">切块 ${sys.kb.chunks} 片 · ${esc(cfg.settings.rag.provider)}</span></div>
    <div class="panel-body">
      <div class="row">
        <input id="kbQuery" placeholder="输入检索词，例如：冷启动测款 转化卡点 主图钩子" style="flex:1" />
        <button class="btn btn-primary" id="kbSearch">检索</button>
      </div>
      <div id="kbResult" class="mt12"></div>
      <div class="mt16"><div class="k-label muted small">知识库文档（${sys.kb.files.length} 个文件）</div>
        <div class="chip-list mt8">${sys.kb.files.map((f) => `<span class="tag tag-plain">${esc(f)}</span>`).join("")}</div>
        <div class="chip-list mt8">${sys.kb.categories.map((c) => `<span class="tag tag-teal">${esc(c.category)} × ${c.c}</span>`).join("")}</div>
      </div>
    </div>
  </div>

  <div class="grid g2 mt16">
    <div class="panel">
      <div class="panel-head"><h3>异步任务队列运行状态</h3>
        <span class="tag ${q.running ? "tag-success" : "tag-danger"}">${q.running ? "运行中" : "已停止"}</span></div>
      <div class="panel-body">
        <div class="grid g3">
          ${[
            ["处理总数", q.stats.processed],
            ["成功", q.stats.succeeded],
            ["失败", q.stats.failed],
            ["超时", q.stats.timeout],
            ["已取消", q.stats.canceled],
            ["自动重试", q.stats.retried],
          ]
            .map(
              ([k, v]) =>
                `<div class="kpi" style="padding:10px"><div class="k-label">${k}</div><div class="k-value" style="font-size:16px">${v}</div></div>`,
            )
            .join("")}
        </div>
        <div class="mt12 small muted">各状态任务数：${
          Object.entries(q.counts)
            .map(([k, v]) => `${k} ${v}`)
            .join("　") || "无"
        }</div>
        <div class="note info mt12 small">调度策略：N 个工作线程按并发配额消费；执行中持续刷新心跳；失败按退避策略自动重试（最多 ${q.config.max_retry} 次）；心跳超过 ${q.config.task_timeout_sec}s 由独立看门线程回收。</div>
      </div>
    </div>

    <div class="panel">
      <div class="panel-head"><h3>AI 调用统计</h3><span class="tag tag-plain">共 ${sys.ai.total_calls} 次</span></div>
      <div class="panel-body tight tbl-scroll">
        ${
          sys.ai.usage_by_scene.length
            ? `<table class="tbl">
          <thead><tr><th>场景</th><th class="num">调用次数</th><th class="num">平均耗时</th><th class="num">失败</th></tr></thead>
          <tbody>${sys.ai.usage_by_scene
            .map(
              (u) => `<tr>
            <td>${esc({ diagnosis: "商品诊断", main_image: "主图方案", video_script: "分镜脚本", campaign: "投放建议", review: "经营复盘" }[u.scene] || u.scene)}</td>
            <td class="num">${u.calls}</td><td class="num">${Math.round(u.avg_latency)} ms</td>
            <td class="num">${u.failures || 0}</td></tr>`,
            )
            .join("")}</tbody></table>`
            : emptyState("暂无调用记录")
        }
        <div class="scroll-y mt12">
          ${
            sys.ai.recent_calls
              .slice(0, 12)
              .map(
                (c) => `<div class="list-row" style="padding:7px 0">
            <div class="lr-main"><div class="lr-title" style="font-size:12px">${esc(c.scene)} <span class="tag tag-plain">${esc(c.engine)}</span></div>
            <div class="lr-sub">${fmt.date(c.created_at)} · ${c.latency_ms}ms ${c.ok ? "" : "· 失败：" + esc(fmt.text(c.error_msg, 40))}</div></div>
          </div>`,
              )
              .join("") || '<div class="small muted">暂无</div>'
          }
        </div>
      </div>
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>操作审计日志 <span class="sub">所有 AI 生成与人工动作均可追溯</span></h3>
      <span class="tag tag-plain">最近 ${logs.length} 条</span></div>
    <div class="panel-body tight tbl-scroll">
      <table class="tbl">
        <thead><tr><th>时间</th><th>角色</th><th>操作人</th><th>动作</th><th>对象</th><th>明细</th></tr></thead>
        <tbody>${logs
          .map(
            (l) => `<tr>
          <td class="small muted">${fmt.date(l.created_at)}</td>
          <td><span class="tag ${l.role === "admin" ? "tag-purple" : l.role === "supervisor" ? "tag-warn" : "tag-plain"}">${esc(l.role)}</span></td>
          <td>${esc(l.actor)}</td>
          <td class="mono small">${esc(l.action)}</td>
          <td class="small">${esc(l.target_type)}#${esc(l.target_id)}</td>
          <td class="small muted" style="max-width:320px">${esc(fmt.text(JSON.stringify(l.detail_json, null, 0).replace(/[{}"]/g, " "), 80))}</td>
        </tr>`,
          )
          .join("")}</tbody>
      </table>
    </div>
  </div>

  <div class="panel mt16">
    <div class="panel-head"><h3>环境与合规状态</h3></div>
    <div class="panel-body">
      <div class="grid g2">
        <div>
          <div class="small"><b>数据库</b>：<span class="mono">${esc(sys.server.db_path)}</span></div>
          <div class="small mt8"><b>服务运行时长</b>：${Math.floor(sys.server.uptime_sec / 60)} 分钟</div>
          <div class="small mt8"><b>服务器时间</b>：${esc(sys.server.server_time)}</div>
        </div>
        <div>
          <div class="small"><b>自动创建广告计划 / 扣费</b>：<span class="tag tag-success">永久关闭（硬约束）</span></div>
          <div class="small mt8"><b>凭据策略</b>：${esc(sys.compliance.credential_policy)}</div>
          <div class="small mt8"><b>投放方案需人工审批</b>：${sys.compliance.campaign_requires_approval ? '<span class="tag tag-success">是</span>' : '<span class="tag tag-danger">否</span>'}</div>
        </div>
      </div>
      <div class="note warn mt12">${esc(sys.compliance.locked_note)}</div>
    </div>
  </div>`;
}

function sectionForm(section) {
  const meta = SECTION_META[section];
  const values = cfg.settings[section] || {};
  const ro = READONLY_KEYS[section] || [];
  const providers =
    cfg.providers[section] ||
    (section.endsWith("_service") ? cfg.providers.media : null) ||
    cfg.providers.rag ||
    [];
  return `<div class="panel">
    <div class="panel-head"><h3>${meta.title}</h3>
      <button class="btn btn-xs" data-act="save-section" data-sec="${section}">保存</button></div>
    <div class="panel-body">
      <div class="small muted" style="margin-bottom:12px">${meta.desc}</div>
      <div class="form-grid g2f">
        ${Object.entries(values)
          .map(([k, v]) => fieldHtml(section, k, v, ro.includes(k), providers))
          .join("")}
      </div>
      ${ro.length ? `<div class="note danger mt12">以下为只读合规硬约束，前端不可开启：${ro.map((k) => KEY_LABEL[k]).join("、")}</div>` : ""}
    </div>
  </div>`;
}

function fieldHtml(section, key, value, readonly, providers) {
  const id = `${section}__${key}`;
  const label = KEY_LABEL[key] || key;
  const prov = providers.find((p) => p.value === key) ? providers : null;
  const isProviderKey = key === "provider" && prov;

  if (key === "enabled" || readonly) {
    return `<div class="field"><label>${label}</label>
      <select id="${id}" ${readonly ? "disabled" : ""}>
        <option value="true" ${value === true ? "selected" : ""}>开启</option>
        <option value="false" ${value === false ? "selected" : ""}>关闭</option>
      </select>${readonly ? '<div class="small muted">只读硬约束</div>' : ""}</div>`;
  }
  if (isProviderKey) {
    return `<div class="field"><label>${label}</label><select id="${id}">
      ${providers.map((p) => `<option value="${p.value}" ${p.value === value ? "selected" : ""}>${esc(p.label)}</option>`).join("")}
    </select></div>`;
  }
  if (key === "api_key") {
    return `<div class="field"><label>${label}</label><input id="${id}" type="password" value="${esc(value)}" />
      <div class="small muted">密钥仅用于服务端调用，返回前端时会掩码显示</div></div>`;
  }
  if (typeof value === "boolean") {
    return `<div class="field"><label>${label}</label><select id="${id}">
      <option value="true" ${value ? "selected" : ""}>开启</option><option value="false" ${!value ? "selected" : ""}>关闭</option></select></div>`;
  }
  if (typeof value === "number") {
    const step = Number.isInteger(value) ? 1 : 0.05;
    return `<div class="field"><label>${label}</label><input id="${id}" type="number" step="${step}" value="${value}" /></div>`;
  }
  return `<div class="field"><label>${label}</label><input id="${id}" value="${esc(value ?? "")}" /></div>`;
}

/* ---------------- 交互 ---------------- */
function bind(root, ctx) {
  root.onclick = async (e) => {
    const el = e.target.closest("[data-act]");
    if (!el) return;
    const act = el.dataset.act;

    if (act === "save-section") {
      const section = el.dataset.sec;
      const body = {};
      const ro = READONLY_KEYS[section] || [];
      Object.keys(cfg.settings[section]).forEach((k) => {
        if (ro.includes(k)) return;
        const node = document.getElementById(`${section}__${k}`);
        if (!node) return;
        let v = node.value;
        const orig = cfg.settings[section][k];
        if (
          typeof orig === "boolean" ||
          (node.tagName === "SELECT" && (v === "true" || v === "false"))
        ) {
          if (v === "true" || v === "false") v = v === "true";
        } else if (typeof orig === "number") v = Number(v);
        body[k] = v;
      });
      try {
        await api.put(`/api/settings/${section}`, body);
        toast("ok", `${SECTION_META[section].title} 已保存`);
        ctx.refresh();
      } catch {
        /* toast 已提示 */
      }
      return;
    }

    if (act === "edit-shop") {
      const s = shops.find((x) => String(x.id) === el.dataset.sid);
      openModal({
        title: `编辑店铺接入 · ${s.name}`,
        body: `<div class="note info">商户标识为脱敏接入标识，未打码的明文会被服务端自动掩码；密码 / Cookie 一律禁止入库。</div>
          <div class="form-grid mt16">
            <div class="field"><label>店铺名称</label><input id="s-name" value="${esc(s.name)}" /></div>
            <div class="field"><label>平台</label><select id="s-platform">
              ${[
                "天猫",
                "抖音",
                "京东",
                "拼多多",
                "淘宝",
                "小红书",
                "快手",
                "其他",
              ]
                .map(
                  (p) =>
                    `<option value="${p}" ${s.platform === p ? "selected" : ""}>${p}</option>`,
                )
                .join("")}</select></div>
            <div class="field"><label>商户标识（脱敏）</label><input id="s-seller" class="mono" value="${esc(s.seller_id || "")}" /></div>
            <div class="field"><label>主营类目</label><input id="s-focus" value="${esc(s.category_focus || "")}" /></div>
            <div class="field"><label>授权范围</label><input id="s-scope" value="${esc(s.auth_scope || "")}" /></div>
            <div class="field"><label>授权状态</label><select id="s-status">
              ${[
                ["authorized", "已授权"],
                ["pending", "待授权"],
                ["expired", "已过期"],
              ]
                .map(
                  ([v, t]) =>
                    `<option value="${v}" ${s.auth_status === v ? "selected" : ""}>${t}</option>`,
                )
                .join("")}</select></div>
          </div>`,
        footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="s-save">保存</button>`,
        width: "wide",
      });
      document.getElementById("s-save").onclick = async () => {
        try {
          await api.put(`/api/shops/${s.id}`, {
            name: document.getElementById("s-name").value,
            platform: document.getElementById("s-platform").value,
            seller_id: document.getElementById("s-seller").value,
            category_focus: document.getElementById("s-focus").value,
            auth_status: document.getElementById("s-status").value,
            auth_scope: document.getElementById("s-scope").value,
          });
          closeModal();
          toast("ok", "店铺接入信息已更新");
          ctx.refresh();
        } catch {
          /* toast 已提示 */
        }
      };
      return;
    }

    if (act === "edit-auth") {
      const a = auths.items.find((x) => String(x.id) === el.dataset.aid);
      openModal({
        title: `配置平台授权占位 · ${a.platform}`,
        body: `<div class="note danger">系统禁止保存明文密码、Cookie 或 Access Token。
            密钥引用必须以 <span class="mono">vault://</span> 开头，仅保存引用路径。</div>
          <div class="form-grid g2f mt16">
            <div class="field"><label>商户标识（脱敏）</label><input id="a-hint" value="${esc(a.merchant_hint || "")}" /></div>
            <div class="field"><label>密钥引用</label><input id="a-ref" class="mono" value="${esc(a.credential_ref || "")}" placeholder="vault://tmall/qingye-8821" /></div>
            <div class="field"><label>授权状态</label><select id="a-status">
              ${["authorized", "pending", "expired", "not_configured"].map((s) => `<option value="${s}" ${a.status === s ? "selected" : ""}>${s}</option>`).join("")}</select></div>
            <div class="field"><label>到期时间</label><input id="a-exp" value="${esc((a.expire_at || "").slice(0, 10))}" placeholder="2027-03-01" /></div>
          </div>`,
        footer: `<button class="btn" data-modal-close="1">取消</button><button class="btn btn-primary" id="a-save">保存</button>`,
      });
      document.getElementById("a-save").onclick = async () => {
        try {
          await api.put(`/api/platform-auths/${a.id}`, {
            merchant_hint: document.getElementById("a-hint").value,
            credential_ref: document.getElementById("a-ref").value,
            status: document.getElementById("a-status").value,
            expire_at: document.getElementById("a-exp").value,
          });
          closeModal();
          toast("ok", "授权占位配置已更新");
          ctx.refresh();
        } catch {
          /* toast 已提示 */
        }
      };
    }
  };

  const q = root.querySelector("#kbQuery");
  const btn = root.querySelector("#kbSearch");
  if (btn) {
    const run = async () => {
      const query = q.value.trim();
      if (!query) return toast("warn", "请输入检索词");
      const box = document.getElementById("kbResult");
      box.innerHTML = skeleton("检索中…");
      const r = await postData("/api/kb/search", { query, top_k: 5 });
      const d = r.data;
      box.innerHTML = d.hits.length
        ? `<table class="tbl">
          <thead><tr><th>排名</th><th>知识来源</th><th>分类</th><th class="num">综合分</th><th class="num">BM25</th><th class="num">向量</th><th>命中片段</th></tr></thead>
          <tbody>${d.hits
            .map(
              (hh, i) => `<tr>
            <td>${i + 1}</td><td>${esc(hh.title)}</td><td>${esc(hh.category)}</td>
            <td class="num"><b>${hh.score}</b></td><td class="num muted">${hh.bm25}</td><td class="num muted">${hh.vector}</td>
            <td class="small" style="max-width:520px">${esc(fmt.text(hh.text, 190))}</td></tr>`,
            )
            .join("")}</tbody></table>`
        : emptyState("没有命中任何知识片段");
      const row = `<div class="small muted mt8">检索策略：BM25 稀疏召回 + 向量稠密召回加权融合（α=${cfg.settings.rag.hybrid_alpha}）；双通道同时命中的片段额外加权。</div>`;
      box.innerHTML += row;
    };
    btn.onclick = run;
    q.onkeydown = (e) => {
      if (e.key === "Enter") run();
    };
    q.value = "冷启动测款 转化卡点 主图钩子";
  }
}
