import { tabDrafts } from "./workspace.js";
import { roleKeys } from "./providers.js";
const states = {
  draft: "草稿",
  archived: "已归档",
  queued: "等待 GPU",
  preparing: "准备工程",
  casting: "角色选角",
  preflight: "运行预检",
  running: "制作中",
  paused: "已暂停",
  pausing: "待暂停",
  awaiting_choice: "等待选案",
  awaiting_take: "等待导演选片",
  interrupted: "进程中断",
  completed: "已完成",
  completed_with_warnings: "已完成 · 有评审提示",
  error: "需要处理",
  stopped: "已停止",
  finished_stopped: "已归档",
};
const finished = new Set([
  "completed",
  "completed_with_warnings",
  "finished_stopped",
  "error",
  "interrupted",
  "stopped",
  "archived",
]);
const names = {deepseek:"DeepSeek",openai:"OpenAI",qwen:"Qwen", glm: "GLM", doubao: "Doubao", gemini: "Gemini" };
const activity = (v) => states[v] || v || "准备中";
const clock = (seconds) => {
  const n = Math.max(0, Math.round(Number(seconds) || 0));
  return n >= 60
    ? n % 60
      ? Math.floor(n / 60) + " 分 " + (n % 60) + " 秒"
      : n / 60 + " 分钟"
    : n + " 秒";
};
function submissionId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) =>
    n.toString(16).padStart(2, "0"),
  ).join("");
}
const low = (value) => Math.max(0, Math.min(100, value || 0));
const errorMessage = (e) => String(e?.message || "无法连接服务器。");
const methods = (rows, e) =>
  (rows || [])
    .map((p) => `<option value="${e(p.id)}">${e(p.label)}</option>`)
    .join("");
function selectedApi(id) {
  return names[id] || id || "—";
}
function titleField(title, opts, value, e) {
  return `<label class="field">${title}<select name="${value}">${methods(opts, e)}</select></label>`;
}
function shotProgress(j, e) {
  if (!j.total) return '<span class="minor">分镜表待生成</span>';
  return `<span class="mono">${e(j.selected)} / ${e(j.total)} 段</span>`;
}
function candidateReceipt(job, e) {
  const c = job.candidate;
  if (!c?.clip) return "";
  const state = c.receipt
    ? "生成回执已写入"
    : c.native
      ? "原生视频就绪状态待回执确认"
      : c.worker === "failed"
        ? "执行失败"
        : c.worker === "running"
          ? "H3 正在生成"
          : c.submitted
            ? "已提交给 H3"
            : "等待提交 H3";
  return `<div class="prod-current"><strong>第 ${Number(c.clip.split("_")[1])} 段 · 候选 ${e(c.take)}</strong><span>${e(state)}</span></div>`;
}
function recentRows(job, e) {
  if (!job.recent?.length) return "";
  return (
    '<h3 class="prod-recent-title">最近选片</h3><div class="prod-recent">' +
    job.recent
      .map(
        (r) =>
          `<div><strong>第 ${Number(r.clip.split("_")[1])} 段</strong><span>候选 ${e(r.take ?? "—")}${r.candidates ? " / " + e(r.candidates) : ""}</span></div>`,
      )
      .join("") +
    "</div>"
  );
}
function settings(j, e) {
  const rows = [
    ["创作方式", j.mode === "adaptation" ? "故事改编" : "原创故事"],
    ["画幅 / 时长", `${j.aspect} · ${clock(j.seconds)}`],
    ["剧本选案", j.manual ? "由我选择" : "Agent 自动"],
    ["分段选片", j.manual_takes ? "导演选片" : "Agent 自动"],
    ...(j.full_preflight ? [["全片剧本及资产预检", "已开启"]] : []),
    ["编剧与分镜", selectedApi(j.writer_api)],
    ["视觉评审", selectedApi(j.visual_api)],
    [
      "角色设定",
      Object.keys(j.cast || {}).length
        ? "指定角色"
        : selectedApi(j.cast_api) + " 自动选角",
    ],
    ["音视频评审", "Gemini"],
  ];
  return `<dl class="prod-facts">${rows.map(([k, v]) => `<div><dt>${k}</dt><dd>${e(v)}</dd></div>`).join("")}</dl>`;
}
const formFields = [
  "title",
  "prompt",
  "seconds",
  "aspect",
  "mode",
  "manual",
  "manual_takes",
  "full_preflight",
  "cast",
  "cast_api",
  "writer_api",
  "visual_api",
  "profile",
];
function tabValue(key) {
  try {
    return JSON.parse(tabDrafts.getItem(key));
  } catch {
    return null;
  }
}
function putTab(key, value) {
  try {
    if (value === null) tabDrafts.removeItem(key);
    else tabDrafts.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}
function bodyFrom(fields) {
  return {
    title: fields.title.trim(),
    prompt: fields.prompt.trim(),
    seconds: Number(fields.seconds),
    aspect: fields.aspect,
    mode: fields.mode,
    manual: fields.mode === "original" && fields.manual === "true",
    manual_takes: fields.manual_takes === "true",
    ...(fields.full_preflight === "true" ? { full_preflight: true } : {}),
    cast: fields.cast.trim(),
    cast_api: fields.cast_api,
    profile: fields.profile,
    writer_api: fields.writer_api,
    visual_api: fields.visual_api,
  };
}
function serverFields(draft) {
  return {
    ...draft,
    manual: String(Boolean(draft.manual)),
    manual_takes: String(Boolean(draft.manual_takes)),
    full_preflight: String(draft.full_preflight === true),
    cast: Object.entries(draft.cast || {})
      .map(([role, look]) => role + " | " + look)
      .join("\n"),
  };
}
function sameInput(left, right) {
  const normalized = (data) => {
    const cast = data.cast
      .split("\n")
      .filter((line) => line.trim())
      .map((line) => {
        const cut = line.indexOf("|");
        return cut < 0
          ? line.trim()
          : line.slice(0, cut).trim() + " | " + line.slice(cut + 1).trim();
      })
      .join("\n");
    return JSON.stringify({ ...data, cast });
  };
  return normalized(left) === normalized(right);
}

export async function mountCreate(root, ui) {
  const { api, esc: e } = ui;
  root.innerHTML = '<div class="loading">正在连接制作服务…</div>';
  const route = location.hash;
  const editId = /^#create\/(film_[a-f0-9]{32})$/.exec(route)?.[1];
  let disposed = false;
  const active = () => !disposed && location.hash === route && root.isConnected;
  // Namespace per private Studio URL without copying its access capability into storage.
  const pathBytes = new TextEncoder().encode(location.pathname);
  let namespace;
  if (crypto.subtle) {
    const digest = await crypto.subtle.digest("SHA-256", pathBytes);
    namespace = Array.from(new Uint8Array(digest).slice(0, 16), (b) =>
      b.toString(16).padStart(2, "0"),
    ).join("");
  } else {
    namespace = pathBytes
      .reduce((hash, b) => Math.imul(hash ^ b, 16777619) >>> 0, 2166136261)
      .toString(16);
  }
  const scope = "r3-studio-form:2:" + namespace;
  const formKey = scope + ":" + (editId || "new");
  const saved = tabValue(formKey);
  let bound = saved?.bound || (saved?.copy ? null : editId) || null;
  let revision = saved?.revision || null;
  let transaction = saved?.transaction || null;
  let token = saved?.token || submissionId();
  let copy = Boolean(saved?.copy),
    offline = false,
    conflict = false,
    pending = false;
  const optionsRequest = api("options")
    .then((v) => {
      putTab(scope + ":options", v);
      return v;
    })
    .catch((ex) => {
      const cached = tabValue(scope + ":options");
      if (!cached) throw ex;
      offline = true;
      return cached;
    });
  const jobRequest = bound
    ? api("jobs/" + bound).catch((ex) => {
        if (!saved?.fields) throw ex;
        offline = true;
        return null;
      })
    : null;
  const [opts, history, remote] = await Promise.all([
    optionsRequest,
    api("jobs").catch(() => ({ jobs: [] })),
    jobRequest,
  ]);
  let draft = remote;
  if (bound && remote && remote.status !== "draft" && !saved?.fields) {
    if (location.hash === route) location.hash = "#job/" + bound;
    return () => {};
  }
  if (!revision && remote && !saved?.fields) revision = remote.input_revision;
  let notice = saved?.fields ? "已恢复此标签页中的输入。" : "";
  if (offline) notice = "当前显示本标签页保存的内容。连接恢复后可同步草稿。";
  if (location.hash !== route || !root.isConnected) return () => {};
  const profiles = opts.profiles || [];
  const jobs = Array.isArray(history) ? history : history.jobs || [];
  const draftJobs = jobs.filter((j) => j.status === "draft").slice(0, 5);
  const profilesHtml = profiles.length
    ? profiles
        .map(
          (p) =>
            `<option value="${e(p.id)}">${e(p.label)}${p.enabled ? "" : " · 未就绪"}</option>`,
        )
        .join("")
    : '<option value="local">R³ 本地制作</option>';
  root.innerHTML = `<div class="section-head prod-head"><div><h1>${bound ? "修改草稿" : "新建制作"}</h1></div></div>
    ${bound ? "" : '<nav class="stage-modes" aria-label="制作方式"><a href="#create" aria-current="page">自动制作</a><a href="#staged">分步制作</a></nav>'}
    <form class="prod-compose two" id="newProduction">
      <div class="panel prod-script">
        <h2>故事设定</h2>
        <div data-recovery role="status" class="minor" hidden></div>
        <div data-recovery-actions class="actions" hidden><button type="button" class="secondary" data-use-server>采用服务器版本</button><button type="button" class="secondary" data-as-copy>保留本地并另存草稿</button></div>
        <label class="field">片名<input name="title" autocomplete="off" maxlength="100" placeholder="为这部作品命名" required></label>
        <label class="field prod-script-input">创作提示词<textarea name="prompt" minlength="4" maxlength="50000" placeholder="写下故事的起点、核心冲突或你想拍下的场面，也可以粘贴完整剧本。" required></textarea><small class="prod-wordcount"><output>0</output> / 50,000</small></label>
        <div class="formgrid">
          <label class="field">创作方式<select name="mode"><option value="original">原创故事</option><option value="adaptation">按剧本改编</option></select></label>
          <label class="field">剧本选案<select name="manual"><option value="false">Agent 自动选择</option><option value="true">由我选择关键戏</option></select></label>
          <label class="field">画幅<select name="aspect"><option value="16:9">16:9 · 横屏</option><option value="9:16">9:16 · 竖屏</option></select></label>
          <label class="field">目标时长（秒）<input type="number" name="seconds" min="${e(opts.min_seconds || 30)}" max="${e(opts.max_seconds || 600)}" step="1" value="120" required></label>
        </div>
        <label class="field">分段选片<select name="manual_takes"><option value="false">Agent 自动选片</option><option value="true">有多个可选版本时，由我看片决定</option></select></label>
        <details class="prod-expand"><summary>指定角色 <span>可选</span></summary>
          <label class="field"><span>角色与外观</span><textarea name="cast" placeholder="每行输入：角色名 | 外观描述" maxlength="8000"></textarea>
          <small>留空时，选角模型将从故事中提取角色。</small></label>
        </details>
      </div>
      <div class="prod-aside">
        <section class="panel"><h2>制作方案</h2>
          <label class="field">生成管线<select name="profile">${profilesHtml}</select></label>
          <p class="help prod-runtime" data-runtime></p>
          <label class="film-check-option">
            <input type="checkbox" name="full_preflight" aria-describedby="filmCheckHelp">
            <span class="film-check-text"><strong>全片剧本及资产预检</strong>
              <small id="filmCheckHelp">先核对全片分镜、对白、参考图、角色音色和 H3 提示词。通过后自动开拍，未通过则暂停。会提前生成资产和试音。</small>
            </span>
          </label>
          <div class="key-guide"><b>选择模型与 API Key</b><small>先选服务商，再设置 Key。同一服务商只需填一次。</small></div><div class="prod-models">
            ${titleField("编剧与分镜", opts.writer_apis, "writer_api", e)}
            ${titleField("角色设定", opts.cast_apis, "cast_api", e)}
            ${titleField("视觉评审", opts.visual_apis, "visual_api", e)}
            <div class="field" data-audio-key>音视频评审<div class="prod-fixed">Gemini</div></div>
          </div>
          <p class="pagemsg" role="alert" data-error hidden></p>
          <button class="primary prod-wide" type="submit">${bound ? "保存修改" : "保存草稿"}</button>
          <p class="help prod-submit-help">保存后可检查设置，再启动生成。</p>
        </section>
        ${draftJobs.length ? `<section class="panel"><h2>继续草稿</h2><div class="stack">${draftJobs.map((j) => `<a class="jobrow" href="#job/${e(j.id)}"><strong>${e(j.title)}</strong><span class="minor">${clock(j.seconds)} ›</span></a>`).join("")}</div></section>` : ""}
        <details class="panel prod-archive"><summary>归档草稿</summary><div class="stack" data-archives></div></details>
      </div>
    </form>`;
  const form = root.querySelector("form");
  const input = form.elements;
  const snapshot = () =>
    Object.fromEntries(formFields.map((k) => [
      k, k === "full_preflight" ? String(input[k].checked) : input[k].value,
    ]));
  const fill = (values) => {
    for (const k of formFields)
      if (values?.[k] !== undefined) {
        if (k === "full_preflight") input[k].checked = String(values[k]) === "true";
        else input[k].value = String(values[k]);
      }
  };
  const recovered = Boolean(saved?.fields);
  if (remote) fill(serverFields(remote));
  if (recovered) fill(saved.fields);
  const persist = () =>
    putTab(formKey, {
      fields: snapshot(),
      token,
      bound,
      revision,
      transaction,
      copy,
    });
  const recovery = form.querySelector("[data-recovery]");
  const actions = form.querySelector("[data-recovery-actions]");
  const visibleNotice = () => {
    recovery.textContent = notice;
    recovery.hidden = !notice;
    actions.hidden = !conflict;
  };
  function checkConflict(job) {
    if (!job || (!recovered && !revision)) return;
    const same = sameInput(bodyFrom(snapshot()), bodyFrom(serverFields(job)));
    if (
      job.status === "draft" &&
      transaction?.id === job.id &&
      sameInput(transaction.body, bodyFrom(serverFields(job)))
    ) {
      revision = job.input_revision;
      transaction = null;
      persist();
      return;
    }
    if (job.status !== "draft" || (revision !== job.input_revision && !same)) {
      conflict = true;
      notice =
        "服务器草稿已变更，本地输入已保留。可采用服务器版本，或将本地内容另存。";
    } else if (same) {
      revision = job.input_revision;
      if (transaction?.id === job.id) transaction = null;
    }
  }
  if (bound && remote && recovered) checkConflict(remote);
  if (!editId) {
    const brief = tabValue("r3-film-home-brief");
    if (typeof brief?.prompt === "string") {
      if (!saved?.fields) {
        input.prompt.value = brief.prompt.slice(0, 50000);
        persist();
      } else if (input.prompt.value !== brief.prompt) {
        const use = document.createElement("button");
        use.type = "button";
        use.className = "secondary";
        use.textContent = "使用首页提示词";
        recovery.after(use);
        use.onclick = () => {
          input.prompt.value = brief.prompt.slice(0, 50000);
          input.prompt.dispatchEvent(new Event("input", { bubbles: true }));
          use.remove();
          putTab("r3-film-home-brief", null);
        };
        notice = "已保留原草稿，也可改用刚在首页输入的提示词。";
      }
      if (!saved?.fields || input.prompt.value === brief.prompt)
        putTab("r3-film-home-brief", null);
    }
  }
  if (transaction && !conflict)
    notice = "上次保存的结果待核对。再次保存将续用同一提交记录。";
  visibleNotice();
  const error = form.querySelector("[data-error]");
  const sync = () => {
    const profile = profiles.find((p) => p.id === input.profile.value);
    form.querySelector("[data-runtime]").textContent = profile
      ? profile.enabled
        ? `服务器 GPU ${profile.gpu} · Qwen 图像 · H3 视频与参考音色`
        : profile.storage?.message || "该运行环境尚未就绪，仍可保存草稿。"
      : "已进入草稿模式。";
    form.querySelector('[type="submit"]').disabled =
      pending || conflict || opts.draft_writable === false;
    if (opts.draft_writable === false) {
      error.hidden = false;
      error.textContent = "服务器存储空间不足，暂时无法保存草稿。";
    }
    input.manual.disabled = input.mode.value !== "original";
    input.cast_api.disabled = !!input.cast.value.trim();
    form.querySelector("output").textContent =
      input.prompt.value.length.toLocaleString();
  };
  let archivesLoaded = false;
  const archivePanel = form.querySelector(".prod-archive");
  archivePanel.addEventListener("toggle", async () => {
    if (!archivePanel.open || archivesLoaded) return;
    const el = archivePanel.querySelector("[data-archives]");
    el.textContent = "正在读取…";
    try {
      const archived = await api("jobs/archived");
      const rows = archived.jobs || [];
      el.innerHTML =
        rows
          .map(
            (j) =>
              `<a class="jobrow" href="#job/${e(j.id)}"><strong>${e(j.title)}</strong><span class="minor">查看 ›</span></a>`,
          )
          .join("") || '<p class="minor">暂无归档草稿</p>';
      archivesLoaded = true;
    } catch (ex) {
      el.textContent = errorMessage(ex);
    }
  });
  form.addEventListener("input", () => {
    if (!persist()) notice = "浏览器未能暂存输入，请在离开本页前保存草稿。";
    else if (!conflict && !transaction)
      notice = "未提交的输入已暂存于此标签页。";
    sync();
    visibleNotice();
  });
  form.querySelector("[data-use-server]").onclick = () => {
    if (!draft) return;
    if (draft.status !== "draft") {
      putTab(formKey, null);
      location.hash = "#job/" + draft.id;
      return;
    }
    fill(serverFields(draft));
    bound = draft.id;
    revision = draft.input_revision;
    transaction = null;
    conflict = false;
    notice = "已载入服务器版本。";
    persist();
    sync();
    visibleNotice();
  };
  form.querySelector("[data-as-copy]").onclick = () => {
    if (!conflict) return;
    bound = null;
    revision = null;
    transaction = null;
    token = submissionId();
    copy = true;
    conflict = false;
    notice = "将把本地内容保存为独立草稿。";
    persist();
    sync();
    visibleNotice();
    form.requestSubmit();
  };
  sync();
  roleKeys(form,opts);
  async function send(tx) {
    return tx.id
      ? api("jobs/" + tx.id + "/update", {
          ...tx.body,
          input_revision: tx.revision,
        })
      : api("jobs", { ...tx.body, submission: token });
  }
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    if (
      pending ||
      conflict ||
      opts.draft_writable === false ||
      !form.reportValidity()
    )
      return;
    const desired = bodyFrom(snapshot());
    pending = true;
    sync();
    error.hidden = true;
    const controls = [...form.querySelectorAll("input,textarea,select")];
    controls.forEach((control) => {
      control.disabled = true;
    });
    try {
      // Complete an unacknowledged save first. A changed brief can then update that exact server draft.
      let job;
      if (transaction) {
        try {
          job = await send(transaction);
        } catch (ex) {
          if (
            ex.status === 400 ||
            ex.status === 413 ||
            ex.status === 415 ||
            ex.status === 422
          ) {
            if (sameInput(transaction.body, desired)) {
              transaction = null;
              persist();
              throw ex;
            }
            transaction = null;
            persist();
          } else throw ex;
        }
        if (!active()) return;
        if (job) {
          bound = job.id;
          draft = job;
          revision = job.input_revision;
          if (
            job.status !== "draft" ||
            (!sameInput(transaction.body, bodyFrom(serverFields(job))) &&
              !sameInput(desired, bodyFrom(serverFields(job))))
          ) {
            transaction = null;
            conflict = true;
            notice = "服务器已有其他修改。请选择保留哪个版本。";
            persist();
            return;
          }
          transaction = null;
          persist();
        }
      }
      if (!job || !sameInput(desired, bodyFrom(serverFields(job)))) {
        if (bound && !revision) throw Error("需先重新连接并核对服务器草稿。");
        transaction = { id: bound, revision, body: desired };
        persist();
        job = await send(transaction);
      }
      if (!active()) return;
      transaction = null;
      putTab(formKey, null);
      if (location.hash === route) location.hash = "#job/" + job.id;
    } catch (ex) {
      if (!active()) return;
      // Explicit validation failures never commit. Transport failures keep the exact previous request.
      if ([400, 413, 415, 422].includes(ex.status)) transaction = null;
      if (bound) {
        try {
          const latest = await api("jobs/" + bound);
          if (!active()) return;
          const expected = transaction?.body;
          if (
            expected &&
            latest.status === "draft" &&
            sameInput(expected, bodyFrom(serverFields(latest)))
          ) {
            revision = latest.input_revision;
            transaction = null;
            draft = latest;
            if (sameInput(desired, bodyFrom(serverFields(latest)))) {
              putTab(formKey, null);
              if (location.hash === route) location.hash = "#job/" + bound;
              return;
            }
          } else if (
            latest.status !== "draft" ||
            latest.input_revision !== revision
          ) {
            draft = latest;
            transaction = null;
            conflict = true;
            notice = "服务器草稿已变更，本地输入已保留。";
          }
        } catch {
          /* The server can be offline while the local copy remains available. */
        }
      }
      persist();
      error.textContent = errorMessage(ex);
      error.hidden = false;
      if (!conflict)
        notice = transaction
          ? "保存回执待核对。重试会使用同一提交记录。"
          : "输入已保留，可修改后重试。";
    } finally {
      pending = false;
      controls.forEach((control) => {
        control.disabled = false;
      });
      sync();
      visibleNotice();
    }
  });
  return () => {
    disposed = true;
  };
}

function renderPitch(root, job, e) {
  const box = root.querySelector("[data-choices]");
  if (!job.pitches?.length) {
    box.hidden = true;
    return;
  }
  const editable = job.actions.includes("select");
  box.innerHTML = `<div class="row between"><h2>剧本选案</h2>
    <span class="minor">${job.choice ? "已选方案 " + e(job.choice) : editable ? "阅读关键戏后选择方案" : "候选方案"}</span></div>
    <div class="prod-pitches">${job.pitches
      .map(
        (
          p,
        ) => `<article class="prod-pitch ${job.choice === p.id ? "prod-chosen" : ""}">
      <h3><span class="prod-letter">${e(p.id)}</span> ${e(p.title)}</h3>
      <dl class="prod-pitch-facts">${[
        ["人物选择", p.choice],
        ["冲突", p.opposition],
        ["代价", p.cost],
      ]
        .map(([k, v]) => `<div><dt>${k}</dt><dd>${e(v || "")}</dd></div>`)
        .join("")}</dl>
      ${
        Array.isArray(p.key_scene) && p.key_scene.length
          ? `<details class="prod-expand"><summary>关键戏</summary>
         <div class="text prod-keyscene">${p.key_scene.map((x) => e(x)).join("<br>")}</div></details>`
          : ""
      }
      ${editable ? `<button type="button" class="secondary" data-choice="${e(p.id)}">采用方案 ${e(p.id)}</button>` : ""}
      </article>`,
      )
      .join("")}</div>`;
  box.hidden = false;
}

function renderTakes(root, job, e) {
  const box = root.querySelector("[data-takes]"),
    offer = job.take_offer;
  if (!offer) {
    box.hidden = true;
    return;
  }
  const editable = job.actions.includes("pick"),
    segment = Number(offer.clip.split("_")[1]);
  const content = offer.takes
    .map((row) => {
      const src =
        "api/jobs/" +
        encodeURIComponent(job.id) +
        "/takes/" +
        encodeURIComponent(offer.set_id) +
        "/" +
        row.take;
      const label = row.take === offer.recommended ? " · Agent 推荐" : "";
      const decision = offer.choice === row.take ? " · 已选" : "";
      const note = row.accepted
        ? "评审通过"
        : row.issues
          ? "待复核 · " +
            row.issues +
            " 项观察，其中 " +
            row.serious +
            " 项较严重"
          : "保留评审意见";
      const selection =
        editable && row.eligible
          ? `<button type="button" class="secondary" data-take="${e(row.take)}">采用候选 ${e(row.take)}</button>`
          : "";
      return `<article class="prod-take"><h3>候选 ${e(row.take)}<small>${e(label + decision)}</small></h3>
      <video controls playsinline preload="none" src="${e(src)}" aria-label="第 ${segment} 段候选 ${e(row.take)}"></video>
      <p class="minor">${e(note)}${row.eligible ? "" : " · 仅供对照"}</p>${selection}</article>`;
    })
    .join("");
  box.innerHTML = `<h2>第 ${segment} 段 · 导演选片</h2><p class="minor">${offer.choice ? "已保留本段选择，可回看候选。" : "先看完整声画，再选择用于后续制作的候选。"}</p><div class="prod-takes">${content}</div>`;
  box.hidden = false;
}

export async function mountJob(root, id, ui) {
  if (!/^film_[a-f0-9]{32}$/.test(id)) throw new Error("项目编号无效。");
  const { api, esc: e } = ui;
  const route = location.hash;
  root.innerHTML = '<div class="loading">正在读取制作任务…</div>';
  const url = "jobs/" + encodeURIComponent(id);
  const [first, options] = await Promise.all([api(url), api("options")]);
  if (location.hash !== route || !root.isConnected) return () => {};
  const profile = options.profiles?.find((p) => p.id === first.profile);
  root.innerHTML = `<a class="back" href="#queue">‹ 制作队列</a><div class="section-head prod-head">
    <div><h1>${e(first.title)}</h1><p class="minor">${e(first.aspect)} · ${clock(first.seconds)} · ${e(profile?.label || "R³ 本地制作")}</p></div>
  </div><div class="two prod-work"><div class="prod-stack">
    <section class="panel"><div data-status></div><p role="alert" class="pagemsg" data-job-error hidden></p></section>
    <section class="panel" data-choices hidden></section>
    <section class="panel" data-takes hidden></section>
    <section class="panel"><h2>故事设定</h2><p class="text prod-brief">${e(first.prompt)}</p></section>
    </div><aside class="panel"><h2>制作设置</h2>${settings(first, e)}
      ${
        Object.keys(first.cast || {}).length
          ? `<details class="prod-expand"><summary>角色设定 · ${Object.keys(first.cast).length}</summary>
        <dl class="prod-pitch-facts">${Object.entries(first.cast)
          .map(([k, v]) => `<div><dt>${e(k)}</dt><dd>${e(v)}</dd></div>`)
          .join("")}</dl></details>`
          : ""
      }
    </aside></div>`;
  let current = first,
    disposed = false,
    inFlight = false,
    busy = false,
    timer,
    revision = 0,
    lastChoices = "",
    lastStatus = "",
    lastTakes = "";
  const error = root.querySelector("[data-job-error]");
  const live = () => !disposed && root.isConnected && location.hash === route;
  const draw = (job) => {
    current = job;
    const visibleStatus = JSON.stringify([
      job.status,
      job.detail,
      job.stage,
      job.selected,
      job.total,
      job.actions,
      job.candidate,
      job.recent,
      job.start_blocker,
      job.preflight_summary,
    ]);
    if (visibleStatus !== lastStatus) {
      const startOK = Boolean(profile?.enabled) && !job.start_blocker;
      const buttons = job.actions
        .filter((a) => a !== "select" && a !== "update" && a !== "archive")
        .map((a) => {
          const label = {
            start: "开始生成",
            pause: "暂停制作",
            resume: "继续制作",
            restore: "恢复草稿",
          }[a];
          return label
            ? `<button type="button" class="${a === "pause" ? "secondary" : "primary"}" data-action="${a}" ${a === "start" && !startOK ? "disabled" : ""}>${label}</button>`
            : "";
        })
        .join("");
      root.querySelector("[data-status]").innerHTML =
        `<div class="row between"><h2 class="prod-now" role="status"><i class="prod-light ${!finished.has(job.status) && job.status !== "draft" ? "lit" : ""}"></i>${e(activity(job.status))}</h2>
         ${shotProgress(job, e)}</div><div class="progress" aria-label="已选片段"><b style="width:${low((100 * job.selected) / job.total)}%"></b></div>
         <p class="minor">${e(job.detail)}${job.stage ? " · " + e(job.stage) : ""}</p>
         ${job.full_preflight && job.preflight_summary ? `<div class="film-check-summary" role="status">${e(job.preflight_summary)}</div>` : ""}
         ${candidateReceipt(job, e)}${recentRows(job, e)}
         <div class="actions">${buttons}${job.actions.includes("update") ? `<a class="secondary" href="#create/${e(id)}">修改草稿</a>` : ""}${job.actions.includes("archive") ? '<button type="button" class="quiet" data-action="archive">归档草稿</button>' : ""}${job.selected || job.total ? `<a class="secondary" href="#project/${e(id)}">查看片段与时间线</a>` : ""}</div>
         ${job.status === "draft" && !startOK ? `<p class="pagemsg">${e(job.start_blocker || profile?.storage?.message || "生成环境尚未就绪。可在服务接入后启动此草稿。")}</p>` : ""}`;
      lastStatus = visibleStatus;
    }
    const pc = JSON.stringify([
      job.pitch_set,
      job.choice,
      job.actions.includes("select"),
    ]);
    if (pc !== lastChoices) {
      renderPitch(root, job, e);
      lastChoices = pc;
    }
    const takeKey = JSON.stringify([
      job.take_offer?.set_id,
      job.take_offer?.choice,
      job.actions.includes("pick"),
    ]);
    if (takeKey !== lastTakes) {
      renderTakes(root, job, e);
      lastTakes = takeKey;
    }
  };
  const schedule = () => {
    clearTimeout(timer);
    if (live() && !finished.has(current.status))
      timer = setTimeout(refresh, document.hidden ? 15000 : 4500);
  };
  const refresh = async () => {
    if (!live()) return;
    if (busy || inFlight) {
      schedule();
      return;
    }
    const epoch = revision;
    inFlight = true;
    try {
      const job = await api(url);
      if (live() && epoch === revision) {
        draw(job);
        error.hidden = true;
      }
    } catch (ex) {
      if (live()) {
        error.textContent = "更新暂时中断。" + errorMessage(ex);
        error.hidden = false;
      }
    } finally {
      inFlight = false;
      schedule();
    }
  };
  const onClick = async (ev) => {
    const b = ev.target.closest("[data-action],[data-choice],[data-take]");
    if (!b || !live() || busy) return;
    const action = b.dataset.take ? "pick" : b.dataset.action || "select";
    if (!current.actions.includes(action)) return;
    busy = true;
    revision++;
    b.disabled = true;
    error.hidden = true;
    try {
      let payload = {};
      if (action === "select")
        payload = { choice: b.dataset.choice, set_id: current.pitch_set };
      if (action === "pick")
        payload = {
          take: Number(b.dataset.take),
          set_id: current.take_offer.set_id,
        };
      const result = await api(url + "/" + action, payload);
      if (live()) draw(result);
    } catch (ex) {
      if (live()) {
        error.textContent = errorMessage(ex);
        error.hidden = false;
      }
    } finally {
      busy = false;
      if (b.isConnected) b.disabled = false;
      schedule();
    }
  };
  root.addEventListener("click", onClick);
  const onVisible = () => {
    if (!document.hidden) refresh();
  };
  document.addEventListener("visibilitychange", onVisible);
  draw(first);
  schedule();
  return () => {
    disposed = true;
    clearTimeout(timer);
    root.removeEventListener("click", onClick);
    document.removeEventListener("visibilitychange", onVisible);
  };
}
