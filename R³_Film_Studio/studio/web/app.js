import { tabDrafts } from "./workspace.js";
import { settings } from "./providers.js";
import { studioRequest } from "./client.js";
import { mountCreate, mountJob } from "./create.js";
import { mountStaged } from "./staged.js";
import { mountEditor } from "./edit.js";
import { mountExports } from "./exports.js";
import { projectNotes } from "./project-notes.js";
import { bindQuality } from "./quality.js";
import { mountAssets } from "./assets.js";
import { mountBoard } from "./board.js";
import { mountMarkers } from "./markers.js";
import { attachReview } from "./review.js";
import { bindPlayer, videoURL } from "./player.js";

const $ = (s) => document.querySelector(s);
const app = $("#app");
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const enc = encodeURIComponent;
const routes = {
  library: "影片库",
  create: "新建制作",
  staged: "分步制作",
  queue: "制作队列",
  project: "项目放映室",
  job: "制作现场",
  edits: "剪辑室",
  edit: "剪辑台",
  board: "分镜故事板",
  exports: "剪辑成片",
};
const statuses = {
  running: "制作中",
  completed: "已完成",
  completed_with_warnings: "已完成 · 待复核",
  stopped: "已停止",
  failed: "需处理",
  needs_review: "待复核",
  queued: "排队中",
  preflight: "预检",
  unknown: "待核实",
  ready: "已就绪",
  finished_stopped: "已归档",
  draft: "草稿",
  paused: "已暂停",
  pausing: "暂停中",
  awaiting_choice: "等待选案",
  awaiting_take: "等待导演选片",
  interrupted: "已中断",
  preparing: "准备中",
  casting: "选角中",
  error: "需处理",
};
const status = (s) => statuses[s] || s || "待核实";
const symbols = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  pulse: '<path d="M2 12h5l3-8 4 16 3-8h5"/>',
  cut: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="m8 8 12 12M8 16 20 4"/>',
  sliders:
    '<path d="M4 7h4m4 0h8M4 17h8m4 0h4"/><circle cx="10" cy="7" r="2"/><circle cx="14" cy="17" r="2"/>',
  refresh: '<path d="M20 9a8 8 0 1 0 0 7M20 3v6h-6"/>',
  x: '<path d="m6 6 12 12M6 18 18 6"/>',
  play: '<path d="m8 4 13 8-13 8z"/>',
  heart:
    '<path d="M20.5 4.8a5.3 5.3 0 0 0-7.6 0l-.9 1-.9-1a5.3 5.3 0 0 0-7.6 7.4L12 21l8.5-8.8a5.3 5.3 0 0 0 0-7.4z"/>',
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 5 5"/>',
  arrow: '<path d="M5 12h14m-5-5 5 5-5 5"/>',
  folder: '<path d="M3 6h7l2 2h9v12H3z"/>',
  chevron: '<path d="m14 6-6 6 6 6"/>',
};
const icon = (k) =>
  '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
  (symbols[k] || "") +
  "</svg>";
document
  .querySelectorAll("[data-icon]")
  .forEach((x) => (x.innerHTML = icon(x.dataset.icon)));
const media = (t) => (t ? "api/media/" + enc(t) : "");
const fmt = (n) => {
  if (!(n > 0)) return "";
  const t = Math.round(n);
  return Math.floor(t / 60) + ":" + String(t % 60).padStart(2, "0");
};
const niceTime = (t) =>
  t
    ? new Date(
        Number.isFinite(+t) ? (+t > 1e12 ? +t : +t * 1000) : t,
      ).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      })
    : "";
const site = (ok) => {
  const x = $("#connection");
  x.classList.toggle("online", ok);
  x.innerHTML = "<b></b>" + (ok ? "已连接制作服务器" : "连接中断，正在重试");
};
function api(path, body) {
  return studioRequest(path, body, site);
}
let toastTimer;
function toast(s) {
  const t = $("#toast");
  t.textContent = s;
  t.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove("show"), 3200);
}
function clearModal() {
  const body = $("#modalBody");
  body.querySelectorAll("video,audio").forEach((el) => {
    el.pause();
    el.removeAttribute("src");
    el.load();
  });
  body.replaceChildren();
}
function modal(title, html) {
  clearModal();
  $("#modalTitle").textContent = title;
  $("#modalBody").innerHTML = html;
  if (!$("#modal").open) $("#modal").showModal();
}
$("#dismiss").onclick = () => $("#modal").close();
$("#modal").addEventListener("close", () => {
  if (!$("#modal").open) clearModal();
});
const ui = { api, media, videoURL, esc, fmt, toast, modal, icon };
let rows = [],
  favs = new Set(),
  term = "",
  filter = "全部",
  limit = 24,
  epoch = 0,
  clean = () => {},
  sort = "newest";
const pid = (r) => enc(r.id);
const project = (r) => "#project/" + pid(r);
const withCover = (r) => !!(r.cover || r.poster_source);
const pic = (r, w = 640) => "api/poster/" + pid(r) + "/" + w;
const displayStatus = (r) =>
  status(r.review_pending || r.raw_status === "completed_with_warnings"
    ? "completed_with_warnings"
    : r.status);
const badge = (r) =>
  '<span class="badge ' +
  (r.status === "running" ? "running" : "") +
  '">' +
  (r.status === "running" ? '<b class="dot"></b>' : "") +
  esc(displayStatus(r)) +
  "</span>";
function meta(r) {
  return [
    r.case || r.category,
    r.total ? r.selected + "/" + r.total + " 段" : null,
    fmt(r.seconds),
  ]
    .filter(Boolean)
    .map(esc)
    .join(" · ");
}
function film(r, destination = "project") {
  return (
    '<article class="film"><a class="thumb" href="#' +
    destination +
    "/" +
    pid(r) +
    '"><span class="postername">' +
    esc(r.title) +
    "</span>" +
    (withCover(r)
      ? '<img loading="lazy" decoding="async" src="' + pic(r) + '" alt="">'
      : "") +
    badge(r) +
    '</a><div class="film-info"><div><h3><a href="#' +
    destination +
    "/" +
    pid(r) +
    '">' +
    esc(r.title) +
    "</a></h3><p>" +
    meta(r) +
    "</p></div>" +
    favorite(r) +
    "</div></article>"
  );
}
function favorite(r) {
  return (
    '<button class="fav ' +
    (favs.has(r.id) ? "on" : "") +
    '" data-favorite="' +
    esc(r.id) +
    '" aria-label="收藏 ' +
    esc(r.title) +
    '" aria-pressed="' +
    favs.has(r.id) +
    '">' +
    icon("heart") +
    "</button>"
  );
}
async function libraryData() {
  const d = await api("library/latest");
  rows = d.items;
  favs = new Set(d.favorites);
}
app.addEventListener(
  "error",
  (e) => {
    if (e.target.tagName === "IMG") {
      e.target.hidden = true;
    }
  },
  true,
);
app.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-favorite]");
  if (!btn) return;
  const id = btn.dataset.favorite;
  btn.disabled = true;
  try {
    const d = await api("favorites/" + enc(id), { favorite: !favs.has(id) });
    if (d.favorite) favs.add(id);
    else favs.delete(id);
    btn.classList.toggle("on", d.favorite);
    btn.setAttribute("aria-pressed", d.favorite);
    if (filter === "已收藏") renderCards();
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
  }
});
function ranked(list) {
  return [...list].sort((a, b) =>
    sort === "title"
      ? a.title.localeCompare(b.title, "zh-CN")
      : b.updated - a.updated,
  );
}
function empty(text) {
  return '<div class="empty">' + esc(text) + "</div>";
}
function renderCards() {
  const grid = $("#films");
  if (!grid) return;
  const txt = term.trim().toLowerCase();
  const editing = location.hash === "#edits";
  const found = ranked(
    rows.filter(
      (r) =>
        (filter === "全部" ||
          (filter === "已收藏" && favs.has(r.id)) ||
          r.category === filter) &&
        (!txt ||
          [r.title, r.group, r.case, r.id]
            .join(" ")
            .toLowerCase()
            .includes(txt)),
    ),
  );
  $("#shownCount").textContent = found.length;
  grid.innerHTML =
    found
      .slice(0, limit)
      .map((r) => film(r, editing ? "edit" : "project"))
      .join("") || empty("没有找到符合条件的作品");
  $("#more").hidden = found.length <= limit;
  $("#more").textContent =
    "显示更多（还有 " + Math.max(0, found.length - limit) + " 部）";
}
async function library(root, editing, g) {
  await libraryData();
  if (g !== epoch) return;
  const feature = rows.find(withCover);
  const cats = ["全部", ...new Set(rows.map((r) => r.category)), "已收藏"];
  root.innerHTML =
    (!editing && feature
      ? '<section class="hero">' +
        (withCover(feature)
          ? '<img class="poster" src="' + pic(feature, 1280) + '" alt="">'
          : "") +
        '<div class="hero-copy"><div class="micro feature-label">FEATURED  /  精选放映</div><span class="hero-label"><b class="dot"></b>' +
        esc(displayStatus(feature)) +
        "</span><h1>" +
        esc(feature.title) +
        '</h1><div class="hero-meta">' +
        meta(feature) +
        '</div><div class="hero-actions"><a class="primary" href="' +
        project(feature) +
        '">' +
        icon("play") +
        '进入放映室</a><a class="secondary" href="#edit/' +
        pid(feature) +
        '">' +
        icon("cut") +
        "剪辑</a></div></div></section>"
      : "") +
    '<div class="section-head"><h1>' +
    (editing ? "选择剪辑素材" : "影片库") +
    '<span class="count" id="shownCount"></span></h1><a class="quiet" href="#exports">剪辑成片</a></div><div class="toolbar"><div class="tabs">' +
    cats
      .map(
        (x) =>
          '<button data-filter="' +
          esc(x) +
          '" class="' +
          (x === filter ? "current" : "") +
          '">' +
          esc(x) +
          "</button>",
      )
      .join("") +
    '</div><div class="row"><label class="search">' +
    icon("search") +
    '<input id="query" type="search" aria-label="搜索片名或编号" placeholder="搜索片名或编号" value="' +
    esc(term) +
    '"></label><select id="sort" aria-label="排序"><option value="newest">最近更新</option><option value="title">片名排序</option></select></div></div><div class="grid" id="films"></div><button id="more" class="secondary loadmore"></button>';
  if(!feature&&!editing)root.insertAdjacentHTML("afterbegin",'<div class="hero welcome"><div class="hero-copy"><div class="micro">R³  /  FILM STUDIO</div><h1>从一个故事开始</h1><p>写下人物的选择，把它拍成一部短片。</p><a href="#create" class="primary">新建制作</a></div></div>');
  const hero = root.querySelector(".hero");
  if (editing) {
    const exported = document.createElement("section");
    root.prepend(exported);
    mountExports(exported, ui).catch((e) => {
      exported.textContent = e.message;
    });
  }
  if (hero) {
    const wrap = document.createElement("div");
    wrap.className = "home-head";
    hero.before(wrap);
    wrap.append(hero);
    const composer = document.createElement("form");
    composer.className = "brief-panel";
    composer.innerHTML =
      '<div class="brief-head"><span class="brief-symbol">' +
      icon("plus") +
      '</span><h2>开始创作</h2></div><label class="field" for="briefInput">故事设定</label><textarea id="briefInput" minlength="4" maxlength="50000" required placeholder="写下人物、冲突，或粘贴你想拍的剧本…"></textarea><div class="brief-foot"><button class="primary">自动制作</button><button class="secondary" data-mode="staged">分步制作</button></div>';
    const brief = composer.querySelector("textarea");
    brief.value = tabDrafts.getItem("r3-home-scratch") || "";
    brief.oninput = () =>
      tabDrafts.setItem("r3-home-scratch", brief.value);
    composer.onsubmit = (e) => {
      e.preventDefault();
      const prompt = brief.value.trim();
      if (prompt.length < 4) {
        brief.setCustomValidity("请至少输入四个字");
        brief.reportValidity();
        brief.setCustomValidity("");
        return;
      }
      const staged = e.submitter?.dataset.mode === "staged";
      tabDrafts.setItem(staged ? "r3-stage-home-brief" : "r3-film-home-brief", JSON.stringify({ prompt }));
      location.hash = staged ? "staged" : "create";
    };
    wrap.append(composer);
  }
  $("#sort").value = sort;
  $("#sort").onchange = (e) => {
    sort = e.target.value;
    renderCards();
  };
  $("#query").oninput = (e) => {
    term = e.target.value;
    limit = 24;
    renderCards();
  };
  root.querySelectorAll("[data-filter]").forEach(
    (el) =>
      (el.onclick = () => {
        filter = el.dataset.filter;
        limit = 24;
        root
          .querySelectorAll("[data-filter]")
          .forEach((x) => x.classList.toggle("current", x === el));
        renderCards();
      }),
  );
  $("#more").onclick = () => {
    limit += 36;
    renderCards();
  };
  renderCards();
}
function numshot(id) {
  return String(id || "").replace(/^clip_0*/, "") || "1";
}
const shotLabel = (s) =>
  s.title && s.title !== s.id ? s.title : "第 " + numshot(s.id) + " 段";
function player(token) {
  return token
    ? '<video controls preload="metadata" playsinline src="' +
        videoURL(token) +
        '"></video>'
    : empty("等待可播放素材");
}
function phase(d) {
  const s = d.current || {},
    x = s.stage || d.stage || "";
  const key = x.toLowerCase();
  const what = key.includes("render")
    ? "视频生成"
    : key.includes("review")
      ? "候选评审"
      : key.includes("local")
        ? "镜头规划"
        : key.includes("asset")
          ? "准备参考资产"
          : key.includes("delivery")
            ? "影片交付"
            : key.includes("plan")
              ? "分镜规划"
              : key.includes("select")
                ? "选片"
                : x;
  return [
    what,
    s.clip_id ? "第 " + numshot(s.clip_id) + " 段" : "",
    s.take ? "候选 " + s.take : "",
  ]
    .filter(Boolean)
    .join(" · ");
}
async function projectView(root, id, g, focus) {
  let d = await api("projects/" + enc(id));
  if (g !== epoch) return;
  const mainVersion = () =>
    d.final || d.preview || (d.versions || []).filter((v) => v.kind === "preview").at(-1)?.video || null;
  let activeTab = "分镜与候选",
    chosen =
      (focus === "latest"
        ? [...d.shots].reverse().find((s) => s.selected && s.video)?.id
        : d.shots.find((s) => s.id === focus)?.id) ||
      d.shots.find((s) => s.selected && s.video)?.id ||
      d.candidate_preview?.clip_id ||
      d.shots[0]?.id,
    video = focus ? null : mainVersion(),
    take = initialTake(),
    viewerClean = () => {},
    qualityClean = () => {},
    notes = projectNotes(id, ui),
    assetViewer = null,
    busy = false;
  root.innerHTML =
    '<a class="back" href="#library">' +
    icon("chevron") +
    '影片库</a><div class="section-head"><div><h1>' +
    esc(d.title) +
    '</h1><p class="minor">' +
    meta(d) +
    '</p></div><div class="row"><a class="secondary" href="#board/' +
    enc(id) +
    '">' +
    icon("grid") +
    '故事板</a><a class="secondary" href="#edit/' +
    enc(id) +
    '">' +
    icon("cut") +
    '进入剪辑台</a></div></div><div class="desk"><section><div class="viewer" id="viewer"></div><div class="row between smallspace"><strong id="playing"></strong><div class="row"><span id="screenQuality" class="screen-quality" hidden></span><button class="quiet" id="whole">播放完整影片</button></div></div><div class="panel" id="shotmeta"></div></section><aside class="panel"><div class="row between"><h2 style="margin:0">制作进度</h2><span id="projectStatus"></span></div><div class="progress"><b id="pct"></b></div><p class="minor" id="projectPhase"></p><div id="joblink"></div><div class="tabbar">' +
    ["分镜与候选", "资产", "剧本", "记录", "笔记"]
      .map(
        (k, i) =>
          '<button class="' +
          (!i ? "current" : "") +
          '" data-tab="' +
          k +
          '">' +
          k +
          "</button>",
      )
      .join("") +
    '</div><div class="tabbody" id="side"></div></aside></div>';
  function initialTake() {
    const s = d.shots.find((item) => item.id === chosen);
    if (video || s?.video) return null;
    const recorded = d.candidate_preview;
    if (recorded?.clip_id === chosen && s?.takes.some((t) => t.number === recorded.take && t.video))
      return recorded.take;
    return s?.takes.find((t) => t.video)?.number || null;
  }
  const shot = () => d.shots.find((s) => s.id === chosen);
  function view() {
    viewerClean();
    qualityClean();
    viewerClean = () => {};
    const s = shot(),
      t = s?.takes.find((x) => x.number === take);
    const whole = Boolean(video);
    const source = t || s;
    const token = video || source?.video;
    const aud = whole ? null : source?.audio;
    $("#viewer").innerHTML = player(token);
    const v = $("#viewer video");
    qualityClean = bindQuality($("#screenQuality"), id, whole && token, v, ui);
    if (v && aud)
      viewerClean =
        bindPlayer(v, media(aud), {
          hasAudio: source.embedded_audio,
          onError: toast,
        }) || (() => {});
    $("#playing").textContent = whole
      ? (video === d.final ? "完整影片" : "阶段预览")
      : s
        ? shotLabel(s) + (take ? " · 候选 " + take : "")
        : "";
    $("#whole").textContent = d.final ? "播放完整影片" : "播放阶段预览";
    const main = mainVersion();
    $("#whole").hidden = !main || video === main;
    const focusedTake = document.activeElement?.dataset.take;
    $("#shotmeta").innerHTML = whole
      ? "<h2>影片信息</h2><p>" +
        esc(d.synopsis || d.title) +
        '</p><p class="minor smallspace">' +
        meta(d) +
        "</p>"
      : s
        ? "<h2>" +
          esc(shotLabel(s)) +
          '</h2><p class="text">' +
          esc(s.action || s.scene || "") +
          "</p>" +
          s.dialogue
            .map(
              (x) =>
                '<p class="smallspace"><strong>' +
                esc(x.speaker) +
                "</strong>　" +
                esc(x.text) +
                "</p>",
            )
            .join("") +
          '<div class="row smallspace">' +
          s.takes
            .filter((x) => x.video)
            .map(
              (x) =>
                '<button class="' +
                (x.number === (take || s.take) ? "primary" : "secondary") +
                '" aria-pressed="' + (x.number === (take || s.take)) + '" data-take="' +
                x.number +
                '">候选 ' +
                x.number +
                (x.picked ? " · 已选" : "") +
                "</button>",
            )
            .join("") +
          "</div>"
        : empty("尚未发布分镜");
    if (focusedTake)
      root.querySelector(`[data-take="${CSS.escape(focusedTake)}"]`)?.focus({ preventScroll: true });
    if (!whole && s && (take || s.take)) {
      const ev = document.createElement("div");
      $("#shotmeta").append(ev);
      attachReview(ev, id, s, take || s.take, ui);
    }
    if (v && token) {
      const markers = document.createElement("div");
      $("#shotmeta").append(markers);
      mountMarkers(markers, id, token, v, ui);
    }
    root.querySelectorAll("[data-take]").forEach(
      (x) =>
        (x.onclick = () => {
          take = Number(x.dataset.take);
          video = null;
          view();
        }),
    );
  }
  function progress() {
    $("#pct").style.width =
      (d.total ? Math.min(100, (d.selected * 100) / d.total) : 0) + "%";
    $("#projectStatus").innerHTML = badge(d);
    $("#projectPhase").textContent = [
      d.total ? d.selected + " / " + d.total + " 段已选" : "",
      phase(d),
    ]
      .filter(Boolean)
      .join("　");
    $("#joblink").innerHTML = id.startsWith("film_")
      ? '<a class="primary smallspace" href="#job/' + enc(id) + '">制作控制</a>'
      : "";
    const newest =
      d.status === "running" &&
      [...d.shots].reverse().find((s) => s.selected && s.video);
    if (newest && newest.id !== chosen) {
      const link = document.createElement("a");
      link.className = "quiet smallspace";
      link.href = "#project/" + enc(id) + "/" + enc(newest.id);
      link.textContent = "看最新选定的第 " + numshot(newest.id) + " 段";
      $("#joblink").append(link);
    }
  }
  async function side() {
    if (activeTab !== "资产" && assetViewer) {
      assetViewer.unmount();
      assetViewer = null;
    }
    const panel = $("#side");
    if (!panel || g !== epoch) return;
    if (activeTab === "分镜与候选") {
      const scroll = panel.querySelector(".shotlist")?.scrollTop || 0;
      const focusedShot = document.activeElement?.dataset.shot;
      panel.innerHTML =
        '<div class="shotlist">' +
        d.shots
          .map(
            (s) =>
              '<button data-shot="' +
              esc(s.id) +
              '" aria-pressed="' + (chosen === s.id && !video) + '" class="shotrow ' +
              (chosen === s.id && !video ? "current" : "") +
              '"><span class="num">' +
              esc(numshot(s.id)) +
              "</span><strong>" +
              esc(shotLabel(s)) +
              '</strong><small class="end">' +
              (s.video
                ? "已选"
                : s.takes.some((x) => x.video)
                  ? "有候选"
                  : "待制作") +
              "</small></button>",
          )
          .join("") +
        "</div>";
      if (!d.shots.length)
        panel.innerHTML = empty("此作品仅提供成片，或分镜仍在准备");
      else {
        panel.querySelector(".shotlist").scrollTop = scroll;
        if (focusedShot)
          panel.querySelector(`[data-shot="${CSS.escape(focusedShot)}"]`)?.focus({ preventScroll: true });
      }
      panel.querySelectorAll("[data-shot]").forEach(
        (x) =>
          (x.onclick = () => {
            chosen = x.dataset.shot;
            take = null;
            video = null;
            if (!shot()?.video)
              take = shot()?.takes.find((t) => t.video)?.number;
            view();
            side();
          }),
      );
    } else if (activeTab === "资产") {
      if (assetViewer) assetViewer.update(d.assets || []);
      else assetViewer = mountAssets(panel, id, d.assets || [], ui);
    } else if (activeTab === "剧本") {
      panel.innerHTML =
        '<p class="text">' +
        esc(d.synopsis) +
        "</p>" +
        d.screenplay
          .map(
            (s, i) =>
              '<details class="script"><summary>' +
              esc(s.title || "第 " + (i + 1) + " 场") +
              '</summary><p class="text">' +
              esc(s.action || s.purpose) +
              "</p></details>",
          )
          .join("");
      if (!d.synopsis && !d.screenplay.length)
        panel.innerHTML = empty("此作品尚无可浏览的剧本");
    } else if (activeTab === "记录") {
      panel.innerHTML =
        d.events
          .slice()
          .reverse()
          .map(
            (e) =>
              '<div class="event"><time>' +
              esc(niceTime(e.time)) +
              "</time><span>" +
              esc(
                [e.kind, e.stage, e.clip_id, e.take ? "候选 " + e.take : ""]
                  .filter(Boolean)
                  .join(" · "),
              ) +
              "</span></div>",
          )
          .join("") || empty("尚无运行记录");
    } else {
      await notes.mount(panel);
    }
  }
  root.querySelectorAll("[data-tab]").forEach(
    (x) =>
      (x.onclick = () => {
        notes.unmount();
        activeTab = x.dataset.tab;
        root
          .querySelectorAll("[data-tab]")
          .forEach((t) => t.classList.toggle("current", t === x));
        side().catch((e) => toast(e.message));
      }),
  );
  $("#whole").onclick = () => {
    video = mainVersion();
    view();
    side();
  };
  progress();
  view();
  await side();
  async function update() {
    if (busy || document.hidden || g !== epoch) return;
    busy = true;
    try {
      const next = await api("projects/" + enc(id));
      if (g !== epoch) return;
      const changed =
        next.updated !== d.updated ||
        next.status !== d.status ||
        next.selected !== d.selected;
      const previouslyPlaying = Boolean(root.querySelector("#viewer video"));
      d = next;
      if (
        !previouslyPlaying &&
        (!chosen || !root.querySelector("#shotmeta [data-take]"))
      ) {
        if (!chosen)
          chosen =
            d.shots.find((s) => s.selected && s.video)?.id || d.candidate_preview?.clip_id || d.shots[0]?.id;
        if (!video && !focus) video = mainVersion();
        take = initialTake();
        if (video || shot()?.video || take) view();
      }
      progress();
      if (changed && activeTab !== "笔记") await side();
    } catch (e) {
      if (g === epoch) $("#projectPhase").textContent = "连接中断，稍后重试";
    } finally {
      busy = false;
    }
  }
  let stream;
  function connect() {
    stream?.close();
    stream = null;
    if (document.hidden || g !== epoch || !window.EventSource) return;
    stream = new EventSource("api/watch/" + enc(id));
    stream.onmessage = (e) => {
      try {
        const msg = JSON.parse(e.data);
        if (
          msg.updated !== d.updated ||
          msg.stage !== d.stage ||
          msg.status !== d.status ||
          msg.selected !== d.selected
        )
          update();
      } catch (_) {}
    };
  }
  connect();
  document.addEventListener("visibilitychange", connect);
  const tick = setInterval(update, 45000);
  return () => {
    clearInterval(tick);
    stream?.close();
    document.removeEventListener("visibilitychange", connect);
    viewerClean();
    qualityClean();
    notes.unmount();
    assetViewer?.unmount();
  };
}
async function queueView(root, g) {
  let busy = false;
  async function show() {
    if (busy) return;
    busy = true;
    try {
      const lib=await api("library/latest");
      if(g!==epoch)return;
      const films=lib.items.filter(x=>x.final && x.playable!==false && ["completed","completed_with_warnings"].includes(x.status));
      root.innerHTML='<div class="section-head"><h1>制作队列 <span class="count">'+films.length+'</span></h1><a class="secondary" href="#create">新建制作</a></div><section class="panel delivered"><div class="micro">DELIVERED　 /　 已完成作品</div>'+
        (films.map(x=>'<a class="jobrow" href="'+project(x)+'"><img alt="" loading="lazy" src="'+pic(x,640)+'"><div><strong>'+esc(x.title)+'</strong><p class="minor">'+meta(x)+'</p></div><span class="badge">'+esc(displayStatus(x))+'</span>'+icon('play')+'</a>').join('')||empty('完成的影片会出现在这里'))+'</section>';
    } finally {
      busy = false;
    }
  }
  await show();
  const t = setInterval(() => {
    if (!document.hidden && g === epoch) show().catch((e) => toast(e.message));
  }, 12000);
  return () => clearInterval(t);
}

let currentRoute;
$(".skip-main").onclick = (event) => {
  event.preventDefault();
  app.focus();
};
async function route() {
  const g = ++epoch;
  if ($("#modal").open) $("#modal").close();
  clean();
  clean = () => {};
  const [key = "library", raw = "", focus = ""] = location.hash
    .slice(1)
    .split("/");
  const where = routes[key] ? key : "library";
  let id;
  try {
    id = decodeURIComponent(raw);
  } catch {
    id = raw;
  }
  $("#pageName").textContent = routes[where];
  document.title = routes[where] + " · R³ Film Studio";
  const section = ({
          project: "library",
          job: "queue",
          staged: "create",
          edit: "edits",
          board: "library",
          exports: "edits",
        }[where] || where);
  for (const link of document.querySelectorAll("[data-nav]")) {
    const active = link.dataset.nav === section;
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", where === section ? "page" : "location");
    else link.removeAttribute("aria-current");
  }
  const root = document.createElement("div");

  app.replaceChildren(root);
  app.setAttribute("aria-label", routes[where]);
  if (currentRoute !== undefined && currentRoute !== location.hash)
    app.focus({ preventScroll: true });
  currentRoute = location.hash;
  root.innerHTML = '<div class="loading">正在读取…</div>';
  window.scrollTo(0, 0);
  try {
    let done;
    if (where === "library" || where === "edits")
      await library(root, where === "edits", g);
    else if (where === "create") done = await mountCreate(root, ui);
    else if (where === "staged") done = await mountStaged(root, id, ui);
    else if (where === "job") done = await mountJob(root, id, ui);
    else if (where === "edit") {
      const d = await api("projects/" + enc(id));
      if (g === epoch) done = await mountEditor(root, id, d, ui);
    } else if (where === "board") done = await mountBoard(root, id, ui);
    else if (where === "exports") done = await mountExports(root, ui);
    else if (where === "queue") done = await queueView(root, g);
    else done = await projectView(root, id, g, focus);
    if (typeof done === "function") {
      if (g === epoch) clean = done;
      else done();
    }
  } catch (e) {
    if (g !== epoch) return;
    root.innerHTML =
      '<div class="error"><p>' +
      esc(e.message) +
      '</p><button class="secondary" id="retry">重试</button></div>';
    $("#retry").onclick = route;
  }
}
$("#reload").onclick = () => {
  if (["edit", "create", "staged"].includes(location.hash.slice(1).split("/")[0])) {
    toast("编辑内容会保留在当前页面，导出和任务状态自动更新");
    return;
  }
  route();
};
async function setupKey(target) {
  try {
    const [o, hw] = await Promise.all([api("options"), api("hardware")]);
    settings({api,esc,toast}, modal,o,hw,target);
  } catch (e) {
    toast(e.message);
  }
};
$("#apis").onclick=()=>setupKey();
$("#mobileApi").onclick = () => $("#apis").click();
window.addEventListener("hashchange", route);
route();

app.addEventListener("click",event=>{
  const target=event.target.closest("[data-keys]");
  if (target) setupKey(target);
});
