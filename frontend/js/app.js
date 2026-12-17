/* ============================================================
   应用入口：路由、导航、全局状态
   ============================================================ */
import { state, setRole, getData, toast, closeModal, api } from "./api.js";
import * as dashboard from "./views/dashboard.js";
import * as workbench from "./views/workbench.js";
import * as imports from "./views/imports.js";
import * as assets from "./views/assets.js";
import * as settings from "./views/settings.js";

const VIEWS = { dashboard, workbench, imports, assets, settings };
const NAV = {
  dashboard: ["运营大盘", "多店铺运营核心概览"],
  workbench: ["商品智能运营工作台", "单品全生命周期闭环"],
  imports: ["批量导入与数据中心", "模板下载 · 字段映射 · 校验预览"],
  assets: ["素材审核队列", "生成素材的审核、打标与归档"],
  settings: ["系统与服务配置", "模型服务 · 任务队列 · 合规边界"],
};

let current = null;

export function navigate(route, params = {}) {
  Object.assign(state, params);
  const q = new URLSearchParams();
  if (state.productId) q.set("p", state.productId);
  if (route === "workbench" && state.wbTab) q.set("tab", state.wbTab);
  location.hash = `#/${route}${q.toString() ? "?" + q.toString() : ""}`;
}

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "") || "dashboard";
  const [route, qs] = raw.split("?");
  const q = new URLSearchParams(qs || "");
  return { route: VIEWS[route] ? route : "dashboard", q };
}

export async function refresh() {
  const { route, q } = parseHash();
  if (route === "workbench" && q.get("p")) state.productId = Number(q.get("p"));
  if (route === "workbench" && q.get("tab")) state.wbTab = q.get("tab");

  state.route = route;
  document.querySelectorAll("#nav .nav-item").forEach((a) => {
    a.classList.toggle("active", a.dataset.route === route);
  });
  const [title, sub] = NAV[route];
  document.getElementById("crumbs").innerHTML =
    `<b>${title}</b><span class="muted small">${sub}</span>`;

  const view = document.getElementById("view");
  view.innerHTML = "";
  try {
    current = VIEWS[route];
    await current.render(view, { query: q, refresh });
  } catch (e) {
    view.innerHTML = `<div class="panel"><div class="panel-body">
      <div class="note danger"><b>页面加载失败</b><br/>${e.message}</div>
      <div class="mt12"><button class="btn" onclick="location.reload()">重新加载</button></div>
    </div></div>`;
  }
  updateBadges();
}

async function updateBadges() {
  try {
    const rows = await getData("/api/assets/review-queue");
    const badge = document.getElementById("navAssetBadge");
    badge.hidden = !rows.length;
    badge.textContent = rows.length;
  } catch {
    /* 静默 */
  }
}

async function loadEngineInfo() {
  try {
    const st = await getData("/api/system/status");
    const q = st.queue;
    document.getElementById("engineInfo").innerHTML =
      `LLM <b>${st.ai.engine === "openai_compatible" ? "在线" : "离线引擎"}</b><br/>` +
      `队列并发 <b>${q.concurrency}</b>｜进行中 <b>${q.active_workers}</b><br/>` +
      `知识库 <b>${st.kb.documents}</b> 篇 / <b>${st.kb.chunks}</b> 片段<br/>` +
      (st.kg && st.kg.relations
        ? `知识图谱 <b>${st.kg.entities}</b> 实体 / <b>${st.kg.relations}</b> 关系<br/>`
        : "") +
      `AI 调用 <b>${st.ai.total_calls}</b> 次`;
  } catch {
    /* 静默 */
  }
}

/* ---------------- 移动端抽屉导航 ----------------
 * 窄屏（≤900px）下侧栏改为「离屏抽屉 + 汉堡按钮」，否则固定的 214px 侧栏会吃掉半个手机屏。
 * 抽屉显隐同时挂在 .sidebar.open、#sidebarMask.hidden 与 body.nav-open 三处上，
 * 必须保持一致，否则会出现「抽屉关掉了但页面滚不动」这种残留状态。
 */
let closeMobileNav = () => {};

function setupMobileNav() {
  const sidebar = document.querySelector(".sidebar");
  const mask = document.getElementById("sidebarMask");
  const toggle = document.getElementById("navToggle");
  if (!sidebar || !mask || !toggle) return;

  const isOpen = () => sidebar.classList.contains("open");
  const setOpen = (open) => {
    sidebar.classList.toggle("open", open);
    mask.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    document.body.classList.toggle("nav-open", open);
  };

  closeMobileNav = () => setOpen(false);
  toggle.onclick = () => setOpen(!isOpen());
  mask.onclick = closeMobileNav;
  // 选完菜单就该看到内容，而不是抽屉还挡着
  window.addEventListener("hashchange", closeMobileNav);
  // 回到宽屏时复位，避免抽屉状态残留
  window.addEventListener("resize", () => {
    if (window.innerWidth > 900) closeMobileNav();
  });
  setOpen(false);
}

/* ---------------- 启动 ---------------- */
function boot() {
  setupMobileNav();
  document.getElementById("roleSelect").value = state.role;
  document.getElementById("roleSelect").onchange = (e) => {
    setRole(e.target.value);
    toast(
      "ok",
      "身份已切换",
      `当前身份：${state.actor}${state.role === "operator" ? "（高风险投放审批需主管权限）" : ""}`,
    );
    refresh();
  };
  document.getElementById("btnRefresh").onclick = () => {
    refresh();
    toast("ok", "已刷新");
  };
  document.querySelectorAll("#nav .nav-item").forEach((a) => {
    a.onclick = (e) => {
      e.preventDefault();
      navigate(a.dataset.route);
      // 点当前路由时 hash 不变、不会触发 hashchange，这里显式收起抽屉
      closeMobileNav();
    };
  });
  document.querySelector("[data-close]")?.addEventListener("click", closeModal);
  // 全局关闭按钮（弹窗内的「取消 / 关闭」）
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-modal-close]")) closeModal();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeModal();
      closeMobileNav();
    }
  });
  window.addEventListener("hashchange", refresh);
  loadEngineInfo();
  setInterval(loadEngineInfo, 20000);
  refresh();
}

if (document.readyState === "loading")
  document.addEventListener("DOMContentLoaded", boot);
else boot();

export { api, state };
// 调试/验收用的最小抓手：除了内部函数，额外暴露 toast，
// 便于在 DevTools 或验收脚本里主动弹一条提示来复现「提示条是否遮挡顶栏」这类问题。
window.__ecom = { refresh, navigate, state, toast };
