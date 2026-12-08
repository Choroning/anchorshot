// 앵커샷 shared helpers
const OL = (() => {
  const LOGO = `<svg viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="8" fill="#00574A"/>
    <path d="M8 12V8h4M20 8h4v4M24 20v4h-4M12 24H8v-4" stroke="#fff" stroke-width="2.2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
    <path d="M11.5 16.5l3.2 3.2 6.3-6.9" stroke="#fff" stroke-width="2.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  const ICON = {
    pass: '<svg viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" stroke="currentColor" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    warn: '<svg viewBox="0 0 16 16"><path d="M8 3.5v5.5" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/><circle cx="8" cy="12.3" r="1.4" fill="currentColor"/></svg>',
    fail: '<svg viewBox="0 0 16 16"><path d="M4.5 4.5l7 7M11.5 4.5l-7 7" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg>',
    none: '<svg viewBox="0 0 16 16"><path d="M4.5 8h7" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
  };
  const VERDICT = {
    verified: { label: "원본 확인", cls: "v-verified", vf: "" },
    review: { label: "확인 필요", cls: "v-review", vf: "v-review" },
    danger: { label: "위험", cls: "v-danger", vf: "v-danger" },
  };
  const STATUS = { new: "검토 전", candidate: "보도 후보", requested: "원본 요청함", flagged: "위험 표시", published: "보도됨", resolved: "재제출됨", hold: "보도 보류 · 정정 확인" };
  const STATUS_WORD = { pass: "확인됨", warn: "주의", fail: "위험", none: "정보 없음" };

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function api(path, opts = {}) {
    const o = { ...opts, headers: { ...(opts.headers || {}) } };
    if (o.json !== undefined) { o.body = JSON.stringify(o.json); o.headers["Content-Type"] = "application/json"; o.method = o.method || "POST"; delete o.json; }
    const r = await fetch(path, o);
    let body = null;
    try { body = await r.json(); } catch (_) { /* non-JSON */ }
    if (!r.ok) { const e = new Error((body && (body.error || body.detail)) || `요청이 실패했습니다 (${r.status})`); e.status = r.status; throw e; }
    return body;
  }

  const pad = (n) => String(n).padStart(2, "0");
  const d = (iso) => new Date(iso);
  const time = (iso) => { const x = d(iso); return `${pad(x.getHours())}:${pad(x.getMinutes())}`; };
  const date = (iso) => { const x = d(iso); return `${x.getFullYear()}.${pad(x.getMonth() + 1)}.${pad(x.getDate())}`; };
  const dateTime = (iso) => `${date(iso)} ${time(iso)}`;
  function ago(iso) {
    const s = (Date.now() - d(iso).getTime()) / 1000;
    if (s < 45) return "방금";
    if (s < 3600) return `${Math.round(s / 60)}분 전`;
    if (s < 86400) return `${Math.round(s / 3600)}시간 전`;
    return dateTime(iso);
  }

  function toast(msg) {
    let t = document.querySelector(".toast");
    if (!t) { t = document.createElement("div"); t.className = "toast"; t.setAttribute("role", "status"); document.body.appendChild(t); }
    t.textContent = msg; t.classList.add("show");
    clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 2200);
  }

  const mark = (status) => `<span class="mark ${status}" title="${STATUS_WORD[status] || ""}">${ICON[status] || ICON.none}</span>`;
  const pill = (verdict) => { const v = VERDICT[verdict] || VERDICT.review; return `<span class="pill ${v.cls}">${v.label}</span>`; };
  const dots = (marks) => `<span class="dots" aria-hidden="true">${marks.map(([k, s]) => `<i class="${s}"></i>`).join("")}</span>`;
  const logo = (sub = true) => `<span class="logo">${LOGO}<span>앵커샷${sub ? '<span class="en">AnchorShot</span>' : ""}</span></span>`;

  return { api, esc, time, date, dateTime, ago, toast, mark, pill, dots, logo, LOGO, ICON, VERDICT, STATUS, STATUS_WORD };
})();
