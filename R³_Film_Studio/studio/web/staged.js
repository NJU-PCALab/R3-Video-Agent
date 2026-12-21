import { tabDrafts } from "./workspace.js";
import { roleKeys } from "./providers.js";
import {
  fieldAt,
  readDocument,
  renderFields,
  setField,
  structuredEntries,
} from "./staged-document.js";

const stages = ["screenplay", "storyboard", "assets", "video"];
const names = {
  screenplay: "剧本",
  storyboard: "分镜",
  assets: "参考资产",
  video: "视频制作",
};
const states = {
  empty: "待生成",
  review: "待确认",
  approved: "已确认",
  stale: "上游已修改",
};
const operationStates = {
  queued: "已排队",
  running: "生成中",
  waiting_gpu: "等待 GPU",
};
const encode = encodeURIComponent;
const token = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
const str = (value) => JSON.stringify(value, null, 2);
const storage = {
  get(key) {
    try {
      return JSON.parse(tabDrafts.getItem(key));
    } catch {
      return null;
    }
  },
  put(key, obj) {
    try {
      if (obj === null) tabDrafts.removeItem(key);
      else tabDrafts.setItem(key, JSON.stringify(obj));
    } catch {}
  },
};
const modes =
  '<nav class="stage-modes" aria-label="制作方式"><a href="#create">自动制作</a><a href="#staged" aria-current="page">分步制作</a></nav>';
export function canGenerate(project, stage) {
  if (project.operation || project.video_job) return false;
  const index = stages.indexOf(stage);
  return (
    index >= 0 &&
    stages
      .slice(0, index)
      .every((k) => project.stages[k]?.status === "approved")
  );
}
export function imageRows(project) {
  const story = project.stages.storyboard.document;
  const registry = (story?.storyboard || story)?.assets || [];
  const expected = Array.isArray(registry)
    ? registry.filter((v) => v && (!v.kind || v.kind === "image"))
    : [];
  const assetStage = project.stages.assets;
  const actual =
    assetStage.status === "stale" ? [] : assetStage.document?.images || [];
  const out = new Map();
  for (const item of [...expected, ...actual])
    if (item?.id) out.set(item.id, { ...out.get(item.id), ...item });
  return [...out.values()];
}
function defaultStage(p) {
  if (p.video_job) return "video";
  return (
    p.operation?.stage ||
    stages.find((k) => p.stages[k]?.status !== "approved") ||
    "video"
  );
}
function updated(value) {
  if (!value) return "";
  const date = new Date(
    typeof value === "number" && value < 1e12 ? value * 1000 : value,
  );
  return Number.isNaN(date.getTime())
    ? ""
    : date.toLocaleString("zh-CN", {
        month: "numeric",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
}
function formField(label, key, rows, e) {
  return `<label class="field">${label}<select name="${key}">${rows.map((r) => `<option value="${e(r.id)}">${e(r.label)}</option>`).join("")}</select></label>`;
}
async function createProject(root, ui) {
  const { api, esc: e } = ui;
  const [directory, options] = await Promise.all([
    api("staged"),
    api("options"),
  ]);
  if (!root.isConnected) return;
  const items = directory.items || [];
  const namespace = Array.from(location.pathname).reduce(
    (n, c) => Math.imul(n ^ c.charCodeAt(0), 16777619) >>> 0,
    2166136261,
  );
  const key = "r3-stage-new:" + namespace.toString(16);
  const copy = storage.get(key) || {};
  const home = storage.get("r3-stage-home-brief");
  root.innerHTML = `<div class="section-head prod-head"><h1>新建制作</h1></div>${modes}
    <div class="two"><form class="panel" data-new><h2>分步制作</h2><p class="minor">先生成剧本，逐步确认分镜和参考图，再开始正式拍摄。</p>
      <label class="field smallspace">片名<input name="title" maxlength="100" required autocomplete="off"></label>
      <label class="field">故事设定<textarea name="prompt" minlength="4" maxlength="50000" required placeholder="写下故事的主角、冲突和结局，或粘贴要改编的原文。"></textarea></label>
      <div class="formgrid"><label class="field">画幅<select name="aspect"><option>16:9</option><option>9:16</option></select></label>
      <label class="field">目标时长（秒）<input name="seconds" type="number" min="${e(options.min_seconds || 30)}" max="${e(options.max_seconds || 600)}" step="1" value="120" required></label></div>
      <details class="prod-expand" open><summary>制作与 API Key 设置</summary><p class="minor">先选服务商，再设置 Key。同一服务商只需填一次。</p>
      <label class="field">创作方式<select name="mode"><option value="original">原创故事</option><option value="adaptation">故事改编</option></select></label>
      <div class="formgrid">${formField("编剧与分镜", "writer_api", options.writer_apis || [], e)}${formField("视觉评审", "visual_api", options.visual_apis || [], e)}
      ${formField("角色设定", "cast_api", options.cast_apis || [], e)}${formField("生成管线", "profile", options.profiles || [], e)}<div class="field" data-audio-key>音视频评审<div class="prod-fixed">Gemini</div></div></div></details>
      <div class="actions"><button type="submit" class="primary">建立分步项目</button><span class="minor">创建后可编辑剧本提示词。</span></div><p data-message role="alert" class="stage-notice" hidden></p></form>
      <aside class="panel"><h2>继续制作</h2>${items.length ? '<div class="stage-contents">' + items.map((p) => `<a href="#staged/${encode(p.id)}"><strong>${e(p.title)}</strong><small class="minor">${e(updated(p.updated_at))} ›</small></a>`).join("") + "</div>" : '<p class="minor">这里会列出你的分步制作项目。</p>'}</aside></div>`;
  const form = root.querySelector("form"),
    notice = root.querySelector("[data-message]");
  if (copy.fields)
    for (const [k, v] of Object.entries(copy.fields))
      if (form.elements.namedItem(k)) form.elements.namedItem(k).value = v;
  if (home?.prompt && !copy.fields?.prompt) {
    form.elements.prompt.value = home.prompt;
    storage.put("r3-stage-home-brief", null);
  } else if (home?.prompt && copy.fields?.prompt !== home.prompt) {
    notice.hidden = false;
    notice.textContent = "已恢复当前草稿，也可载入刚在首页输入的故事。";
    const use = document.createElement("button");
    use.type = "button";
    use.className = "quiet";
    use.textContent = "采用首页设定";
    use.onclick = () => {
      form.elements.prompt.value = home.prompt;
      storage.put("r3-stage-home-brief", null);
      form.oninput();
      notice.hidden = true;
    };
    notice.append(use);
  }
  roleKeys(form, options);
  const fields = () => Object.fromEntries(new FormData(form));
  let prior = copy.prior,
    busy = false;
  form.oninput = () => storage.put(key, { fields: fields(), prior });
  if (home?.prompt && !copy.fields?.prompt) form.oninput();
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (busy || !form.reportValidity()) return;
    busy = true;
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    const body = { ...fields(), seconds: Number(form.elements.seconds.value) };
    if (prior && JSON.stringify(prior.body) !== JSON.stringify(body)) {
      notice.hidden = false;
      notice.textContent =
        "上次创建的回执待核对。请先恢复上次提交的设置，再取回项目。";
      const restore = document.createElement("button");
      restore.type = "button";
      restore.className = "quiet";
      restore.textContent = "恢复上次提交";
      restore.onclick = () => {
        for (const [k, v] of Object.entries(prior.body))
          if (form.elements[k]) form.elements[k].value = v;
        form.oninput();
        notice.hidden = true;
      };
      notice.append(restore);
      button.disabled = false;
      busy = false;
      return;
    }
    prior = prior || { body, submission: token() };
    storage.put(key, { fields: fields(), prior });
    try {
      const p = await api("staged", {
        ...prior.body,
        submission: prior.submission,
      });
      storage.put(key, null);
      if (root.isConnected) location.hash = "staged/" + encode(p.id);
    } catch (err) {
      if (err.status && err.status < 500) prior = null;
      storage.put(key, { fields: fields(), prior });
      notice.hidden = false;
      notice.textContent = err.message;
    } finally {
      busy = false;
      button.disabled = false;
    }
  };
}
function projectEntry(url, id) {
  const parts = String(url || "").split("/");
  if (
    parts.length !== 4 ||
    parts[0] !== "staged" ||
    parts[1] !== id ||
    parts[2] !== "images" ||
    !/^[A-Za-z0-9_-]+$/.test(parts[3])
  )
    return "";
  return "api/" + parts.map(encode).join("/");
}
export async function mountStaged(root, id, ui) {
  if (!id) return createProject(root, ui);
  const { api, esc: e, toast } = ui,
    prefix = "staged/" + encode(id),
    key = "r3-stage:" + id;
  let project = await api(prefix);
  if (!root.isConnected) return;
  const cache = storage.get(key) || {};
  const drafts = cache.drafts || {};
  let step = stages.includes(cache.step) ? cache.step : defaultStage(project);
  let pending = cache.pending || null,
    working = false,
    polling = false,
    disposed = false,
    message = "";
  let version = 0;
  const keep = () => storage.put(key, { step, drafts, pending });
  const stage = () => project.stages[step];
  const isActive = () => !disposed && root.isConnected;
  function draft() {
    const s = stage();
    if (!drafts[step])
      drafts[step] = {
        revision: s?.revision,
        doc: null,
        rawMode: false,
        entry: 0,
        imageEdits: {},
        imageNotes: {},
      };
    const d = drafts[step];
    d.imageNotes ??= {};
    if (d.raw == null && d.doc == null && d.prompt == null) {
      d.revision = s?.revision;
      d.basePrompt = s?.prompt;
    }
    return d;
  }
  function staleDraft(d, s) {
    return (
      !!s &&
      (d.raw != null || d.doc != null || d.prompt != null) &&
      (d.revision !== s.revision ||
        (d.prompt != null && d.basePrompt !== s.prompt))
    );
  }
  function currentPrompt(s, d) {
    return d.prompt ?? s.prompt ?? s.default_prompt ?? "";
  }
  function readChanges(d, s) {
    return d.raw != null ? readDocument(d.raw) : d.doc || s.document;
  }
  function buttons(kind, text, style = "secondary", disabled = false) {
    return `<button type="button" class="${style}" data-action="${kind}"${disabled ? " disabled" : ""}>${text}</button>`;
  }
  const hasEdits = (v) =>
    v != null && (v.doc != null || v.raw != null || v.prompt != null);
  function phaseStatus(k) {
    if (project.operation?.stage === k)
      return operationStates[project.operation.status] || "处理中";
    if (k === "video") return project.video_job ? "已提交" : "待提交";
    return states[project.stages[k]?.status] || "待生成";
  }
  function sidebar() {
    const i = project.input || {};
    return `<aside><section class="panel"><h2>制作设定</h2><p class="stage-input">${e(i.prompt || "")}</p><p class="stage-info smallspace">${e([i.aspect, i.seconds ? i.seconds + " 秒" : "", i.writer_api].filter(Boolean).join(" · "))}</p></section>
      <section class="panel"><h2>确认记录</h2><dl class="prod-facts">${stages
        .slice(0, 3)
        .map(
          (k) =>
            `<div><dt>${names[k]}</dt><dd>${e(phaseStatus(k))}${project.stages[k].revision ? " · v" + e(project.stages[k].revision) : ""}</dd></div>`,
        )
        .join("")}</dl></section></aside>`;
  }
  function promptEditor(s, d, lock) {
    return `<label class="field">本次生成提示词<textarea data-prompt rows="5" maxlength="16000"${lock ? " disabled" : ""}>${e(currentPrompt(s, d))}</textarea></label>
      <details><summary>查看默认提示词</summary><p class="stage-input">${e(s.default_prompt || "")}</p>${buttons("default", "使用默认提示词", "quiet", lock)}</details>
      <div class="stage-actions">${buttons("generate", s.document ? "按当前提示词重新生成" : "生成" + names[step], "primary", lock || !canGenerate(project, step))}
      ${buttons("saveprompt", "保存提示词", "secondary", lock || d.prompt == null)}</div>`;
  }
  function documentEditor(s, d, locked) {
    if (!s.document) return "";
    let obj = d.doc || s.document;
    const entries = structuredEntries(obj, step),
      n = Math.min(Math.max(0, Number(d.entry) || 0), entries.length - 1);
    const entry = entries[n];
    const fieldView = d.rawMode
      ? `<label class="field">完整文档 JSON<textarea class="stage-raw" data-raw spellcheck="false">${e(d.raw ?? str(obj))}</textarea></label>`
      : `<label class="field">${step === "screenplay" ? "场次" : "镜头"}<select data-entry>${entries.map((v, i) => `<option value="${i}"${i === n ? " selected" : ""}>${e(v.title)}</option>`).join("")}</select></label>${renderFields(fieldAt(obj, entry.path), entry.path, e)}`;
    return `<section class="stage-doc stage-footer"><div class="stage-split"><h2>审核与修改${names[step]}</h2>
      ${buttons("viewmode", d.rawMode ? "按" + (step === "screenplay" ? "场次" : "镜头") + "编辑" : "完整文档", "quiet", locked)}</div>
      <fieldset class="stage-edit-fields"${locked ? " disabled" : ""}>${fieldView}</fieldset>
      <div class="stage-actions">${buttons("savedoc", "保存文稿修改", "secondary", locked || (d.doc == null && d.raw == null))}
      ${buttons("approve", s.status === "approved" ? "已确认" + names[step] : "确认这版" + names[step], "primary", locked || s.status !== "review" || d.doc != null || d.raw != null || d.prompt != null)}</div></section>`;
  }
  function imageCards(s, d, lock) {
    const all = imageRows(project);
    if (!all.length && !s.document) return "";
    const missing = s.document?.missing_ids || [];
    return `<section class="stage-footer"><h2>逐张调整与审阅</h2>
      ${missing.length ? `<p class="stage-notice">分镜还需要 ${e(missing.length)} 张图。可在下方逐张生成。</p>` : ""}<div class="stage-assets">${all
        .map((a) => {
          const src = projectEntry(a.preview_url, id),
            ready = !!(a.sha256 && src),
            interest = d.imageEdits[a.id] ?? "";
          const title = a.name || a.id,
            review = a.review;
          return `<article class="stage-asset" data-asset="${e(a.id)}">${src ? `<a href="${e(src)}" target="_blank" rel="noopener noreferrer" aria-label="查看${e(title)}原图"><img src="${e(src)}" alt="${e(title)}" loading="lazy"></a>` : ""}
      <h3>${e(title)}</h3><small class="minor">${e([a.role, a.version ? "v" + a.version : "", ready ? (review ? (review.approved ? "已通过" : "需重做") : "待审阅") : "待生成"].filter(Boolean).join(" · "))}</small>
      ${a.prompt || a.description ? `<details><summary>原始图像要求</summary><p class="stage-input">${e(a.prompt || a.description)}</p></details>` : ""}
      <label class="field">单图调整指令<textarea rows="2" maxlength="4000" data-image-prompt${lock ? " disabled" : ""} placeholder="例如：保留同一张脸，把机位转到左侧。">${e(interest)}</textarea></label>
      <div class="stage-actions">${buttons("generate-image", ready ? "重生成此图" : "生成此图", "secondary", lock || !canGenerate(project, "assets"))}
      ${
        ready
          ? `</div><label class="field">复核备注（可选）<input data-review-note="${e(a.sha256)}" maxlength="2000" value="${e(d.imageNotes[a.sha256] ?? review?.note ?? "")}"${lock ? " disabled" : ""}></label><div class="stage-actions"><button type="button" class="quiet" data-review="yes" aria-pressed="${review?.approved === true}"${lock ? " disabled" : ""}>通过</button>
      <button type="button" class="quiet" data-review="no" aria-pressed="${review?.approved === false}"${lock ? " disabled" : ""}>需重做</button>`
          : ""
      }</div>
      ${review?.note ? `<p class="stage-info">${e(review.note)}</p>` : ""}</article>`;
        })
        .join(
          "",
        )}</div><div class="stage-actions">${buttons("approve", s.status === "approved" ? "已确认整套资产" : "确认整套资产", "primary", lock || s.status !== "review" || d.prompt != null || missing.length > 0 || all.some((a) => a.review?.approved === false))}</div></section>`;
  }
  function upstream(s) {
    const previous = stages[stages.indexOf(step) - 1];
    if (!previous) return "";
    const bound = s?.input_revisions || {};
    const shown = Object.entries(bound)
      .map(([k, v]) => names[k] + " v" + v)
      .join(" · ");
    const current = project.stages[previous];
    return `<details class="stage-upstream"><summary>${shown ? "生成时引用：" + e(shown) : "查看上游" + names[previous]}</summary>
      <p class="stage-info">当前${names[previous]} · ${e(phaseStatus(previous))}${current.revision ? " · v" + e(current.revision) : ""}</p>
      ${current.document ? `<pre class="stage-preview">${e(str(current.document))}</pre>` : ""}</details>`;
  }
  function render() {
    if (!isActive()) return;
    const s = stage(),
      d = draft(),
      frozen =
        !!project.operation ||
        !!project.video_job ||
        working ||
        !!pending ||
        (step !== "video" && project.status === "submitting");
    const changed = staleDraft(d, s);
    const upstreamEdits = stages
      .slice(0, stages.indexOf(step))
      .filter((k) => hasEdits(drafts[k]));
    const blocked = frozen || changed || upstreamEdits.length > 0;
    let content;
    if (step === "video") {
      const dirty = Object.entries(drafts).some(
        ([k, v]) =>
          k !== "video" && (v.doc != null || v.raw != null || v.prompt != null),
      );
      content = `<h2>提交正式视频制作</h2><p class="minor">制作任务使用已确认的剧本、分镜和参考资产，在制作队列中跟踪。</p>
        <dl class="prod-facts">${stages
          .slice(0, 3)
          .map(
            (k) =>
              `<div><dt>${names[k]}</dt><dd>${e(phaseStatus(k))} · v${e(project.stages[k].revision || 0)}</dd></div>`,
          )
          .join("")}</dl>
        ${dirty ? '<p class="stage-notice">仍有未保存的本页修改，请先在对应阶段保存或撤销。</p>' : ""}
        <div class="stage-actions">${project.video_job ? `<a class="primary" href="#job/${encode(project.video_job)}">进入制作现场</a>` : buttons("video", "使用确认版本提交视频制作", "primary", frozen || dirty || !canGenerate(project, "video"))}</div>`;
    } else {
      content = `<div class="stage-split"><h2>${names[step]}</h2><span class="stage-pill" data-state="${e(s.status)}">${e(phaseStatus(step))}${s.revision ? " · v" + e(s.revision) : ""}</span></div>
        ${s.status === "stale" ? '<p class="stage-notice">上游已修改。重新生成并确认本阶段后，才能用于正式制作。</p>' : ""}
        ${changed ? '<p class="stage-notice">服务器文稿已更新。此页保留你的未保存修改，可复制后采用服务器版本。</p>' : ""}
        ${upstreamEdits.length ? `<p class="stage-notice">${upstreamEdits.map((k) => names[k]).join("、")}有未保存修改。请先保存或撤销，再继续生成。</p>` : ""}
        ${changed ? `<details><summary>查看可复制的本地修改</summary><label class="field">未保存稿<textarea readonly rows="5">${e(d.raw ?? str({ prompt: d.prompt, document: d.doc }))}</textarea></label></details>` : ""}
        ${upstream(s)}${promptEditor(s, d, blocked)}
        ${step === "assets" ? imageCards(s, d, blocked) : documentEditor(s, d, blocked || s.status === "stale")}
        <button type="button" data-action="discard" class="quiet" ${hasEdits(d) || changed ? "" : "hidden"}${working ? " disabled" : ""}>撤销本页未保存修改</button>
        ${s.status === "approved" && !changed ? `<div class="stage-footer">${buttons("next", "进入" + names[stages[stages.indexOf(step) + 1]], "secondary", working)}</div>` : ""}`;
    }
    root.innerHTML = `<section class="stage-shell"><a class="back" href="#staged">‹ 分步项目</a><div class="stage-page-head"><div><h1>${e(project.title)}</h1><p class="minor">${e(updated(project.updated_at))}</p></div><a class="quiet" href="#create">自动制作</a></div>
      <nav class="stage-journey" aria-label="制作阶段">${stages.map((k) => `<button type="button" data-step="${k}"${k === step ? ' aria-current="step"' : ""}><strong>${names[k]}</strong><small>${e(phaseStatus(k))}</small></button>`).join("")}</nav>
      ${project.operation ? `<p class="stage-busy" role="status"><b class="dot"></b>${e(names[project.operation.stage] || "任务")} · ${e(operationStates[project.operation.status] || "处理中")}</p>` : ""}
      ${project.error ? `<p class="stage-notice" role="alert">${e(project.error)}</p>` : ""}
      <p role="status" data-notice class="stage-notice"${message ? "" : " hidden"}>${e(message)}</p>
      ${pending && !working ? buttons("repeat", "核对并重试上次提交", "secondary") : ""}
      <div class="stage-desk"><section class="panel">${content}</section>${sidebar()}</div></section>`;
  }
  function notice(text) {
    message = text;
    const el = root.querySelector("[data-notice]");
    if (el) {
      el.textContent = text;
      el.hidden = !text;
    }
  }
  function clearDraft(k) {
    delete drafts[k];
  }
  async function mutate(path, body, onSuccess, clearStep = null) {
    if (working || !isActive()) return;
    working = true;
    version++;
    if (!pending)
      pending = {
        path,
        body: { ...body, base: project.revision, request_id: token() },
        clearStep,
      };
    keep();
    render();
    try {
      const request = pending;
      const result = await api(prefix + "/" + request.path, request.body);
      project = result;
      if (request.clearStep) clearDraft(request.clearStep);
      else if (request.path === "assets/review" && drafts.assets?.imageNotes)
        delete drafts.assets.imageNotes[request.body.sha256];
      else if (
        request.path.endsWith("/prompt") ||
        request.path.endsWith("/generate")
      ) {
        const stored = drafts[request.path.split("/")[0]];
        if (stored) delete stored.prompt;
      }
      pending = null;
      message = "";
      if (onSuccess && isActive()) onSuccess();
      keep();
    } catch (err) {
      if (err.status && err.status < 500) {
        pending = null;
        keep();
        if (err.status === 409)
          try {
            project = await api(prefix);
          } catch {}
        message = err.message;
      } else message = "提交回执暂未取得。可以用同一请求核对结果。";
    } finally {
      working = false;
      if (isActive()) render();
    }
  }
  async function action(button) {
    const act = button.dataset.action;
    if (act === "repeat")
      return mutate(pending.path, pending.body, null, pending.clearStep);
    if (pending || working) return;
    const d = draft(),
      s = stage();
    if (act === "discard") {
      clearDraft(step);
      keep();
      message = "";
      render();
      return;
    }
    if (act === "next") {
      step = stages[stages.indexOf(step) + 1];
      keep();
      render();
      return;
    }
    if (act === "default") {
      d.prompt = s.default_prompt || "";
      keep();
      render();
      return;
    }
    if (act === "viewmode") {
      if (d.rawMode && d.raw != null) {
        d.doc = readDocument(d.raw);
        delete d.raw;
      }
      d.rawMode = !d.rawMode;
      keep();
      render();
      return;
    }
    if (act === "saveprompt")
      return mutate(step + "/prompt", { prompt: currentPrompt(s, d) }, () => {
        delete d.prompt;
      });
    if (act === "savedoc") {
      const invalid = root.querySelector(".stage-edit-fields :invalid");
      if (invalid) {
        invalid.reportValidity();
        throw Error("请补全当前文稿中的数字字段。");
      }
      return mutate(
        step + "/edit",
        { document: readChanges(d, s) },
        null,
        step,
      );
    }
    if (act === "approve") return mutate(step + "/approve", {}, null, step);
    if (act === "video") return mutate("video", {});
    if (act === "generate" || act === "generate-image") {
      if (d.doc != null || d.raw != null)
        throw Error("请先保存或撤销文稿修改，再生成新版本。");
      const body = { prompt: currentPrompt(s, d) };
      if (step === "assets") {
        const chosen =
          act === "generate-image"
            ? [button.closest("[data-asset]").dataset.asset]
            : null;
        if (chosen) body.asset_ids = chosen;
        body.image_edits = Object.fromEntries(
          Object.entries(d.imageEdits).filter(
            ([k, v]) => v.trim() && (!chosen || chosen.includes(k)),
          ),
        );
      }
      return mutate(step + "/generate", body, () => {
        delete d.prompt;
        keep();
      });
    }
    if (button.dataset.review) {
      const id = button.closest("[data-asset]").dataset.asset;
      const img = imageRows(project).find((v) => v.id === id);
      if (!img?.sha256) throw Error("请先生成这张图。");
      return mutate("assets/review", {
        asset_id: id,
        sha256: img.sha256,
        approved: button.dataset.review === "yes",
        note: d.imageNotes[img.sha256] ?? img.review?.note ?? "",
      });
    }
  }
  function input(event) {
    const t = event.target,
      d = draft(),
      s = stage();
    try {
      if (t.matches("[data-prompt]")) {
        if (t.value === (s.prompt ?? s.default_prompt ?? "")) delete d.prompt;
        else d.prompt = t.value;
      } else if (t.matches("[data-field]")) {
        const p = JSON.parse(t.dataset.field);
        const value =
          t.dataset.kind === "number"
            ? t.valueAsNumber
            : t.dataset.kind === "boolean"
              ? t.checked
              : t.value;
        if (t.dataset.kind === "number" && !Number.isFinite(value)) {
          notice("请输入有效数字。");
          return;
        }
        d.doc ??= structuredClone(s.document);
        setField(d.doc, p, value);
      } else if (t.matches("[data-raw]")) d.raw = t.value;
      else if (t.matches("[data-image-prompt]"))
        d.imageEdits[t.closest("[data-asset]").dataset.asset] = t.value;
      else if (t.matches("[data-review-note]"))
        d.imageNotes[t.dataset.reviewNote] = t.value;
      else return;
      keep();
      notice("");
      const lock =
        working ||
        pending ||
        project.operation ||
        project.video_job ||
        staleDraft(d, s);
      const save = root.querySelector("[data-action=savedoc]"),
        sp = root.querySelector("[data-action=saveprompt]"),
        approve = root.querySelector("[data-action=approve]");
      const discard = root.querySelector("[data-action=discard]");
      if (discard) discard.hidden = !hasEdits(d);
      if (save) save.disabled = !!lock || (d.doc == null && d.raw == null);
      if (sp) sp.disabled = !!lock || d.prompt == null;
      if (approve && s.status === "review")
        approve.disabled =
          !!lock ||
          d.doc != null ||
          d.raw != null ||
          d.prompt != null ||
          (step === "assets" &&
            ((s.document?.missing_ids || []).length > 0 ||
              imageRows(project).some((i) => i.review?.approved === false)));
    } catch (err) {
      notice(err.message);
    }
  }
  root.onclick = (event) => {
    const b = event.target.closest("button");
    if (!b || b.disabled) return;
    if (b.dataset.step) {
      step = b.dataset.step;
      message = "";
      keep();
      render();
      return;
    }
    if (b.dataset.action || b.dataset.review)
      action(b).catch((err) => notice(err.message));
  };
  root.oninput = input;
  root.onchange = (event) => {
    if (event.target.matches("[data-entry]")) {
      draft().entry = Number(event.target.value);
      keep();
      render();
    }
  };
  let lastCheck = 0;
  async function refresh() {
    if (disposed || document.hidden || polling || working || !root.isConnected)
      return;
    const epoch = version;
    polling = true;
    try {
      const result = await api(prefix);
      if (!isActive() || working || epoch !== version) return;
      const changed =
        result.revision !== project.revision ||
        result.operation?.status !== project.operation?.status;
      if (changed) {
        project = result;
        render();
      }
      if (message === "进度连接暂时中断，正在重连。") notice("");
      lastCheck = Date.now();
    } catch (err) {
      if (isActive()) notice("进度连接暂时中断，正在重连。");
    } finally {
      polling = false;
    }
  }
  render();
  const interval = setInterval(() => {
    if (Date.now() - lastCheck > (project.operation ? 2000 : 11000)) refresh();
  }, 2600);
  document.addEventListener("visibilitychange", refresh);
  return () => {
    disposed = true;
    clearInterval(interval);
    document.removeEventListener("visibilitychange", refresh);
    root.onclick = null;
    root.oninput = null;
    root.onchange = null;
  };
}
