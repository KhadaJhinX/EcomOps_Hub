/* ============================================================
   基础工具：API 客户端、身份、格式化、Toast、Modal
   ============================================================ */

export const state = {
  role: "operator",
  actor: "运营人员·小林",
  route: "dashboard",
  productId: null,
  wbTab: "archive",
  meta: null,
};

const ROLES = {
  operator: "运营人员·小林",
  supervisor: "运营主管·周工",
  admin: "管理员·admin",
};

export function setRole(role) {
  state.role = role;
  state.actor = ROLES[role] || role;
}

/* ---------------- HTTP ---------------- */

export async function request(method, path, body, opts = {}) {
  const headers = {
    // HTTP 头只支持 latin-1，中文身份需 percent-encode
    "X-Actor": encodeURIComponent(state.actor),
    "X-Role": state.role,
  };
  let payload;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined && body !== null) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const res = await fetch(path, { method, headers, body: payload });
  const txt = await res.text();
  let data;
  try {
    data = txt ? JSON.parse(txt) : {};
  } catch {
    data = { ok: false, error: { message: txt.slice(0, 300) } };
  }
  if (!res.ok || data.ok === false) {
    const err = data.error || {};
    const e = new Error(err.message || `请求失败（${res.status}）`);
    e.code = err.code;
    e.status = res.status;
    if (!opts.silent) toast("err", "操作未完成", e.message);
    throw e;
  }
  return data;
}

export const api = {
  get: (p, o) => request("GET", p, null, o),
  post: (p, b, o) => request("POST", p, b ?? {}, o),
  put: (p, b, o) => request("PUT", p, b ?? {}, o),
  del: (p, o) => request("DELETE", p, null, o),
  upload: (p, fd, o) => request("POST", p, fd, o),
};

/** 取 data 字段（后端统一 {ok:true, data:...}） */
export async function getData(path, opts) {
  const r = await api.get(path, opts);
  return r.data;
}
export async function postData(path, body, opts) {
  const r = await api.post(path, body, opts);
  return r.data;
}

/* ---------------- 格式化 ---------------- */

export const fmt = {
  num(v, d = 0) {
    if (v === null || v === undefined || v === "") return "—";
    const n = Number(v);
    if (Number.isNaN(n)) return String(v);
    return n.toLocaleString("zh-CN", {
      minimumFractionDigits: d,
      maximumFractionDigits: d,
    });
  },
  money(v, d = 2) {
    if (v === null || v === undefined || v === "") return "—";
    const n = Number(v);
    if (Number.isNaN(n)) return String(v);
    return (
      "¥" +
      n.toLocaleString("zh-CN", {
        minimumFractionDigits: d,
        maximumFractionDigits: d,
      })
    );
  },
  money0(v) {
    return fmt.money(v, 0);
  },
  compact(v) {
    const n = Number(v) || 0;
    if (Math.abs(n) >= 10000) return (n / 10000).toFixed(1) + " 万";
    return fmt.num(n);
  },
  pct(v, d = 2) {
    if (v === null || v === undefined || v === "") return "—";
    return Number(v).toFixed(d) + "%";
  },
  delta(v) {
    if (v === null || v === undefined) return '<span class="flat">—</span>';
    const n = Number(v);
    const cls = n > 0.05 ? "up" : n < -0.05 ? "down" : "flat";
    const sign = n > 0 ? "+" : "";
    return `<span class="${cls}">${sign}${n.toFixed(1)}%</span>`;
  },
  date(s) {
    if (!s) return "—";
    return String(s).replace("T", " ").slice(0, 16);
  },
  day(s) {
    return s ? String(s).slice(0, 10) : "—";
  },
  text(s, n = 60) {
    const t = String(s ?? "");
    return t.length > n ? t.slice(0, n) + "…" : t;
  },
};

export const LC = {
  cold_start: "冷启动",
  growth: "成长期",
  mature: "成熟期",
  defense: "防守期",
};
export const PSTATUS = {
  draft: "草稿",
  on_sale: "在售",
  off_sale: "下架",
  archived: "归档",
};
export const TSTATUS = {
  pending: "排队中",
  running: "生成中",
  succeeded: "生成成功",
  failed: "失败",
  timeout: "超时",
  canceled: "已取消",
};
export const ASTATUS = {
  pending: "待审核",
  approved: "审核通过",
  rejected: "已驳回",
  archived: "已归档",
};
export const CSTATUS = { draft: "草稿", adopted: "已采纳", archived: "已归档" };
export const CAMSTATUS = {
  draft: "草稿",
  pending_approval: "待审批",
  approved: "已确认采纳",
  rejected: "已驳回",
  executed: "执行中",
};

export function esc(s) {
  return String(s ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
}

export function statusTag(status, labelMap) {
  const cls = `st-${status}`;
  const label = (labelMap && labelMap[status]) || status;
  return `<span class="tag tag-plain"><i class="st-dot ${cls}"></i>${esc(label)}</span>`;
}

/* ---------------- Toast ---------------- */

export function toast(type, title, msg = "") {
  const wrap = document.getElementById("toastWrap");
  const el = document.createElement("div");
  el.className = `toast ${type === "ok" ? "ok" : type === "err" ? "err" : type === "warn" ? "warn" : ""}`;
  el.innerHTML = `<div class="t-title">${esc(title)}</div>${msg ? `<div class="t-msg">${esc(msg)}</div>` : ""}`;
  wrap.appendChild(el);
  setTimeout(
    () => {
      el.style.transition = "opacity .25s, transform .25s";
      el.style.opacity = "0";
      el.style.transform = "translateX(14px)";
      setTimeout(() => el.remove(), 260);
    },
    type === "err" ? 5200 : 3200,
  );
}

/* ---------------- Modal ----------------
 *
 * ★ 关键约定：弹窗里「确定 / 移除 / 驳回」这类按钮，必须 **先结算 Promise、再调 closeModal()**。
 *
 * 原因：closeModal() 会同步触发 onModalClose 回调，而该回调正是「取消 / 关闭 / ESC / 点遮罩」
 * 这一路的结算入口（resolve(null) / resolve(false)）。一旦顺序反了，点「确定」时
 * closeModal() 会抢先把 Promise 结算成「取消」，随后的 resolve(真实值) 变成无效调用 ——
 * Promise 一旦 settle 就不可再改，于是所有 await 到 false/null 的调用方直接 return，
 * 表现为**删除 / 驳回点了完全没反应、连 toast 都没有**（服务端其实一切正常）。
 *
 * 这里用 done 守卫把两条结算路径收敛为「先到先得」，顺序即语义。
 */

let modalOnClose = null;

export function openModal({ title, body, footer = "", width = "" }) {
  const root = document.getElementById("modalRoot");
  const panel = document.getElementById("modalPanel");
  panel.className = `modal-panel ${width}`;
  panel.innerHTML = `
    <div class="modal-head">
      <h3>${title}</h3>
      <button class="btn btn-ghost btn-sm" data-modal-close="1">✕ 关闭</button>
    </div>
    <div class="modal-body">${body}</div>
    ${footer ? `<div class="modal-foot">${footer}</div>` : ""}`;
  // 每个新弹窗都重置退出回调：否则上一个弹窗的回调会残留下来，
  // 被本次「关闭」误触发（例如用旧弹窗的 resolve 去结算新弹窗的 Promise）。
  modalOnClose = null;
  root.hidden = false;
  return panel;
}

export function closeModal() {
  document.getElementById("modalRoot").hidden = true;
  document.getElementById("modalPanel").innerHTML = "";
  if (modalOnClose) {
    const f = modalOnClose;
    modalOnClose = null;
    f();
  }
}

export function onModalClose(fn) {
  modalOnClose = fn;
}

/** 把「确定分支」与「取消分支」收敛为只结算一次。 */
function onceResolver(resolve) {
  let done = false;
  return (v) => {
    if (done) return;
    done = true;
    resolve(v);
  };
}

export function confirmDialog({
  title,
  message,
  danger = false,
  okText = "确认",
}) {
  return new Promise((resolve) => {
    const settle = onceResolver(resolve);
    const panel = openModal({
      title,
      body: `<div class="${danger ? "note danger" : "note info"}">${esc(message)}</div>`,
      footer: `<button class="btn" data-modal-close="1">取消</button>
               <button class="btn ${danger ? "btn-danger" : "btn-primary"}" id="cfmOk">${esc(okText)}</button>`,
      width: "narrow",
    });
    panel.querySelector("#cfmOk").onclick = () => {
      settle(true); // ★ 先结算，再关闭
      closeModal();
    };
    onModalClose(() => settle(false));
  });
}

/** 通用文本输入弹窗：返回用户输入；「取消 / 关闭 / ESC / 点遮罩」返回 null。 */
export function promptDialog({
  title,
  label,
  def = "",
  required = false,
  okText = "确定",
}) {
  return new Promise((resolve) => {
    const settle = onceResolver(resolve);
    const panel = openModal({
      title,
      body: `<div class="field"><label>${esc(label)}</label><textarea id="pmd-val" style="min-height:80px">${esc(def)}</textarea></div>`,
      footer: `<button class="btn" data-modal-close="1">取消</button>
               <button class="btn btn-primary" id="pmd-ok">${esc(okText)}</button>`,
      width: "narrow",
    });
    const input = panel.querySelector("#pmd-val");
    panel.querySelector("#pmd-ok").onclick = () => {
      const v = input.value.trim();
      if (required && !v) {
        // 必填项为空时不关闭弹窗，保留用户已输入的内容
        input.focus();
        toast("warn", "请填写内容后再提交");
        return;
      }
      settle(v); // ★ 先结算，再关闭
      closeModal();
    };
    onModalClose(() => settle(null));
  });
}

/* ---------------- 简易 Markdown 渲染 ---------------- */

export function renderMarkdown(md) {
  const lines = String(md || "").split("\n");
  const out = [];
  let inTable = false,
    inList = false,
    inQuote = false;

  const inline = (s) =>
    esc(s)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`(.+?)`/g, "<code>$1</code>")
      .replace(/\[(.+?)\]\((.+?)\)/g, '<a href="$2" target="_blank">$1</a>');

  const closeAll = () => {
    if (inTable) {
      out.push("</tbody></table>");
      inTable = false;
    }
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
    if (inQuote) {
      out.push("</blockquote>");
      inQuote = false;
    }
  };

  for (const raw of lines) {
    const line = raw.replace(/\s+$/, "");
    if (!line.trim()) {
      closeAll();
      continue;
    }
    if (/^\|.*\|$/.test(line.trim())) {
      const cells = line
        .trim()
        .replace(/^\||\|$/g, "")
        .split("|")
        .map((c) => c.trim());
      if (cells.every((c) => /^-{2,}$/.test(c))) continue;
      if (!inTable) {
        out.push(
          "<table><thead><tr>" +
            cells.map((c) => `<th>${inline(c)}</th>`).join("") +
            "</tr></thead><tbody>",
        );
        inTable = true;
      } else
        out.push(
          "<tr>" + cells.map((c) => `<td>${inline(c)}</td>`).join("") + "</tr>",
        );
      continue;
    }
    if (inTable) {
      out.push("</tbody></table>");
      inTable = false;
    }
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      closeAll();
      out.push(`<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`);
      continue;
    }
    if (/^---+$/.test(line.trim())) {
      closeAll();
      out.push("<hr/>");
      continue;
    }
    if (/^\s*[-*]\s+/.test(line) || /^\s{2,}[-*]\s+/.test(line)) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      out.push(`<li>${inline(line.replace(/^\s*[-*]\s+/, ""))}</li>`);
      continue;
    }
    if (/^\s*\d+\.\s+/.test(line)) {
      if (!inList) {
        out.push("<ul>");
        inList = true;
      }
      const t = line.replace(/^\s*(\d+)\.\s+/, "$1. ");
      out.push(`<li>${inline(t)}</li>`);
      continue;
    }
    if (inList) {
      out.push("</ul>");
      inList = false;
    }
    if (/^>\s?/.test(line)) {
      if (!inQuote) {
        out.push("<blockquote>");
        inQuote = true;
      }
      out.push(inline(line.replace(/^>\s?/, "")) + " ");
      continue;
    }
    if (inQuote) {
      out.push("</blockquote>");
      inQuote = false;
    }
    out.push(`<p>${inline(line)}</p>`);
  }
  closeAll();
  return out.join("\n");
}

/* ---------------- DOM helpers ---------------- */

export function h(html) {
  const t = document.createElement("template");
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}

export function html(strings, ...vals) {
  return strings.reduce((acc, s, i) => acc + s + (vals[i] ?? ""), "");
}

export function skeleton(text = "正在加载…") {
  return `<div class="loading"><span class="spinner"></span> ${esc(text)}</div>`;
}

export function emptyState(title, sub = "", action = "") {
  return `<div class="empty"><div class="big">◌</div><div><strong>${esc(title)}</strong></div>
    ${sub ? `<div class="small mt8">${esc(sub)}</div>` : ""}
    ${action ? `<div class="mt12">${action}</div>` : ""}</div>`;
}
