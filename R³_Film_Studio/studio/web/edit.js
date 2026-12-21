import { savedDrafts } from "./workspace.js";
import { roughCut, sourceCut } from "./sequence.js";
import { mountWave } from "./wave.js";
import { bindPlayer, videoURL, playbackRoute } from "./player.js";
// The DOM owns only view state. Original media and numbered cuts stay on the server.
const RATE = 24;
const frames = (seconds) => Math.round(Number(seconds) * RATE);
const at = (frame) => frame / RATE;
const timecode = (seconds) => {
  const n = Math.max(0, frames(seconds) || 0);
  return [Math.floor(n / (RATE * 60)), Math.floor(n / RATE) % 60, n % RATE]
    .map((value) => String(value).padStart(2, "0"))
    .join(":");
};
const activeJob = (job) => ["running", "queued"].includes(job.status);
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const uid = () =>
  globalThis.crypto?.randomUUID?.() ||
  Date.now().toString(36) + Math.random().toString(36).slice(2);
const phases = {
  queued: "等待剪辑资源",
  probing: "核对素材",
  assembling: "组接画面与原声",
  muxing: "封装成片",
  verifying: "校验音画",
  finished: "已完成",
  failed: "导出失败",
  cancelled: "已取消",
};
const copy = (value) => JSON.parse(JSON.stringify(value));
const shortDate = (date) =>
  new Date(date).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });

export async function mountEditor(root, id, detail, ui) {
  const { esc, api, media, toast } = ui;
  const prefix = "edits/" + encodeURIComponent(id);
  const savedKey = "film-studio-cut/" + id;
  const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const status = await api(prefix);
  if (!root.isConnected) return () => {};
  let state = status,
    disposed = false,
    draft = [],
    cursor = 0,
    undo = [],
    redo = [],
    current = status.current;
  let playback = false,
    loading = false,
    railTab = "shots",
    previewToken = null,
    previewRevision = 0;
  let detachAudio = () => {},
    timing = 0,
    interval = 0,
    dragged = null,
    errorText = "",
    activeCompare = null,
    inFlight = false;
  let dirty = false,
    savedRequest = null,
    savedSignature = "",
    showArchived = false,
    conflict = false;
  let knownRevision = 0,
    sharedSnapshot = null,
    savingDraft = false,
    showDraftHistory = false;
  let editTitle = "粗剪",
    editStyle = "original";
  const sources = [],
    byToken = new Map(),
    groups = new Map();
  function register(
    clipId,
    title,
    token,
    audio,
    seconds,
    take,
    selected,
    embedded = null,
    annotation = {},
  ) {
    if (!token) return;
    const existing = byToken.get(token);
    if (existing) {
      Object.assign(existing, annotation);
      if (selected) existing.selected = true;
      return;
    }
    const item = {
      clip_id: clipId,
      title: title || clipId,
      media_id: token,
      audio_id: audio || null,
      seconds: Number(seconds) || 0,
      take,
      selected,
      embedded,
      ...annotation,
    };
    byToken.set(token, item);
    sources.push(item);
    if (!groups.has(clipId)) groups.set(clipId, []);
    groups.get(clipId).push(item);
  }
  let selectedSequence = [];
  function readSources(film) {
    selectedSequence = roughCut(film, RATE);
    for (const shot of film.shots || []) {
      for (const s of groups.get(shot.id) || []) s.selected = false;
      const name = /^clip_(\d+)$/i.exec(shot.title || shot.id);
      const title = name ? "片段 " + Number(name[1]) : shot.title;
      const dialogue = (shot.dialogue || [])
        .map((line) => [line.speaker, line.text].filter(Boolean).join(" · "))
        .join(" / ");
      const context = { line: (dialogue || shot.action || "").slice(0, 280) };
      const trim = sourceCut(shot, RATE);
      const useRange = trim.out_s !== null;
      register(
        shot.id,
        title,
        shot.video,
        shot.audio,
        useRange ? shot.source_seconds : shot.seconds,
        shot.take,
        true,
        shot.embedded_audio,
        {
          ...context,
          defaultIn: trim.in_s,
          defaultOut: trim.out_s,
        },
      );
      for (const t of shot.takes || [])
        register(
          shot.id,
          title,
          t.video,
          t.audio,
          t.seconds,
          t.number,
          !!t.picked,
          t.embedded_audio,
          { ...context, reviewed: t.reviewed, accepted: t.accepted },
        );
    }
    const onlyFilm = !sources.length;
    if (film.final)
      register(
        "film",
        (film.title || "作品") + " · 制作成片",
        film.final,
        null,
        film.seconds,
        null,
        onlyFilm,
      );
    if (film.preview && !byToken.has(film.preview)) {
      const edition = film.versions?.find((v) => v.video === film.preview);
      register(
        "edition-" + film.preview,
        edition?.label || "阶段预览",
        film.preview,
        null,
        edition?.seconds,
        null,
        onlyFilm && !film.final,
      );
    }
    for (const edition of film.versions || film.editions || []) {
      if (edition.video && !byToken.has(edition.video)) {
        register(
          "edition-" + edition.video,
          edition.label || "影片版本",
          edition.video,
          null,
          edition.seconds,
          null,
          onlyFilm && !film.final && !!edition.default,
        );
      }
    }
  }
  readSources(detail);
  const newClip = (source) => ({
    clip_id: source.clip_id,
    media_id: source.media_id,
    audio_id: source.audio_id,
    in_s: source.defaultIn ?? 0,
    out_s: source.defaultOut ?? null,
  });
  const restored = (rows) =>
    rows
      .filter((s) => byToken.has(s.media_id))
      .map((s) => ({
        clip_id: s.clip_id,
        media_id: s.media_id,
        audio_id: s.audio_id || null,
        in_s: Number(s.in_s) || 0,
        out_s: s.out_s == null ? null : Number(s.out_s),
      }));
  const baseline = () =>
    state.current && state.timeline?.length
      ? restored(state.timeline)
      : copy(selectedSequence);
  draft = baseline();
  function draftSnapshot() {
    return JSON.stringify([current, draft, editTitle, editStyle, cursor]);
  }
  function applyCloud(record) {
    const rows = restored(record.clips);
    if (rows.length !== record.clips.length)
      throw Error("这份草稿有素材尚未载入，请先同步素材");
    draft = rows;
    cursor = clamp(record.cursor || 0, 0, Math.max(0, rows.length - 1));
    current = record.base;
    conflict = current !== state.current;
    editTitle = record.title || "粗剪";
    editStyle = record.style || "original";
    undo = [];
    redo = [];
    savedRequest = null;
    dirty = true;
    playback = false;
    const isHead = record.revision === (state.draft?.revision || 0);
    sharedSnapshot = isHead ? draftSnapshot() : null;
    knownRevision = state.draft?.revision || 0;
  }
  let savedLocal = null;
  try {
    savedLocal = JSON.parse(savedDrafts.getItem(savedKey));
  } catch {}
  if (
    savedLocal &&
    Array.isArray(savedLocal.rows) &&
    savedLocal.rows.length <= 400 &&
    restored(savedLocal.rows).length === savedLocal.rows.length
  ) {
    draft = restored(savedLocal.rows);
    dirty = true;
    current = savedLocal.base;
    conflict = current !== state.current;
    cursor = clamp(savedLocal.cursor || 0, 0, Math.max(0, draft.length - 1));
    knownRevision = savedLocal.revision || 0;
    editTitle = savedLocal.title || editTitle;
    editStyle = savedLocal.style || editStyle;
  } else if (state.draft?.revision && state.draft.base === current) {
    try {
      const record = await api(prefix + "/draft/" + state.draft.revision);
      if (!root.isConnected) return () => {};
      applyCloud(record);
    } catch (e) {
      errorText = e.message || "云端草稿暂时无法载入，可在草稿历史中重试";
    }
  } else {
    knownRevision = state.draft?.revision || 0;
  }
  function persist() {
    try {
      if (dirty && draftSnapshot() !== sharedSnapshot)
        savedDrafts.setItem(
          savedKey,
          JSON.stringify({
            base: current,
            rows: draft,
            cursor,
            revision: knownRevision,
            title: editTitle,
            style: editStyle,
          }),
        );
      else savedDrafts.removeItem(savedKey);
    } catch {}
  }
  function commit(next, nextCursor = cursor) {
    if (eq(next, draft)) return;
    undo.push({ draft: copy(draft), cursor });
    if (undo.length > 40) undo.shift();
    redo = [];
    draft = next;
    cursor = clamp(nextCursor, 0, Math.max(0, draft.length - 1));
    dirty = true;
    playback = false;
    savedRequest = null;
    persist();
    renderWorkspace();
  }
  function history(direction) {
    const from = direction === "undo" ? undo : redo,
      to = direction === "undo" ? redo : undo;
    if (!from.length) return;
    to.push({ draft: copy(draft), cursor });
    ({ draft, cursor } = from.pop());
    dirty = true;
    playback = false;
    savedRequest = null;
    persist();
    renderWorkspace();
  }
  function sourceLength(c) {
    return byToken.get(c?.media_id)?.seconds || 0;
  }
  function endAt(c) {
    return c.out_s ?? sourceLength(c);
  }
  function lengthOf(c) {
    return Math.max(0, endAt(c) - c.in_s);
  }
  function titleOf(c) {
    return byToken.get(c?.media_id)?.title || c?.clip_id || "";
  }
  function labelOf(c) {
    const n = byToken.get(c.media_id)?.take;
    return n != null ? "候选 " + n : "成片";
  }
  function move(from, to) {
    if (
      from === to ||
      from < 0 ||
      to < 0 ||
      from >= draft.length ||
      to >= draft.length
    )
      return;
    const next = draft.slice();
    next.splice(to, 0, next.splice(from, 1)[0]);
    commit(next, to);
  }

  root.innerHTML = `<section class="ed-workspace" aria-label="视频剪辑室">
    <div class="ed-title"><div><a class="back" href="#project/${encodeURIComponent(id)}">‹ 项目</a><h1>${esc(detail.title || id)}</h1></div>
      <div class="ed-meta"><span id="ed-save"></span><span>24 fps</span>
        <button type="button" class="secondary" data-act="savedraft">保存草稿</button>
        <button type="button" class="quiet" data-act="drafthistory">草稿历史</button></div></div>
    <div class="ed-drafts"></div>
    <div class="ed-main"><section class="ed-monitor"><header><h2>预览监视器</h2><span class="ed-monitor-mode">素材</span></header>
      <div class="ed-screen"><video playsinline controls preload="metadata" aria-label="剪辑预览"></video><span class="ed-screen-empty" hidden>暂无可预览片段</span></div>
      <div class="ed-transport"><div><button type="button" data-act="prev" title="上一个片段" aria-label="上一个片段">‹</button>
        <button type="button" data-act="sequence">▶ 连播时间线</button>
        <button type="button" data-act="next" title="下一个片段" aria-label="下一个片段">›</button>
      </div><output id="ed-clock">00:00:00</output></div>
    </section><aside class="ed-bin"><div class="ed-tabs" role="group" aria-label="素材及版本"><button data-tab="shots">素材</button><button data-tab="versions">导出版本</button><button data-act="refreshsources" class="ed-sources-refresh">同步素材</button></div>
      <div class="ed-bin-items"></div></aside></div>
    <section class="ed-timeline"><header><div><h2>剪辑时间线</h2><span id="ed-duration"></span></div><div>
      <button class="ed-autocut" data-act="autocut">自动粗剪</button><button data-act="undo" title="撤销上次调整">撤销</button><button data-act="redo" title="恢复上次调整">重做</button></div></header>
      <div class="ed-rail-scroll"><div class="ed-lane" role="group" aria-label="时间线片段，使用左右方向键选择"></div></div>
      <div class="ed-inspector"></div><details class="ed-wave"></details>
    </section><section class="ed-export"><div><label>版本名称<input class="ed-name" maxlength="100" value="粗剪"></label>
      <label>剪辑方式<select class="ed-style"><option value="original">保留已选剪点</option><option value="dialogue">收紧对白前后静音</option></select></label></div>
      <button class="primary" data-act="export">导出新版本</button></section>
    <div class="ed-conflict" role="status"></div><div class="ed-job" role="status"></div><div class="ed-compare"></div><div class="ed-error" role="alert"></div>
    </section>`;
  const $ = (s) => root.querySelector(s);
  function restoreForm() {
    $(".ed-name").value = editTitle;
    $(".ed-style").value = editStyle;
  }
  restoreForm();
  const video = $("video");
  const wave = mountWave($(".ed-wave"), video, api, id, (t) => {
    if (
      activeCompare ||
      previewToken !== draft[cursor]?.media_id ||
      video.readyState < 1
    ) {
      toast("请先选择时间线片段并等待素材载入");
      return;
    }
    playback = false;
    syncTransport();
    video.pause();
    video.currentTime = Math.min(
      t,
      Number.isFinite(video.duration) ? video.duration : t,
    );
  });
  const setError = (e) => {
    errorText = e?.message || String(e || "");
    if (!disposed) $(".ed-error").textContent = errorText;
  };
  if (errorText) setError(errorText);
  function paintTimeline(scroll = false) {
    let elapsed = 0;
    const lane = $(".ed-lane");
    const restoreFocus = lane.contains(document.activeElement);
    lane.innerHTML =
      draft
        .map((c, i) => {
          const start = elapsed;
          elapsed += lengthOf(c);
          const duration = lengthOf(c),
            width = clamp(70 + duration * 7, 78, 210);
          return `<button type="button" draggable="true" class="ed-piece ${i === cursor ? "is-current" : ""}" style="width:${width}px" data-index="${i}" tabindex="${i === cursor ? 0 : -1}" aria-pressed="${i === cursor}" aria-label="${esc(titleOf(c))}，时长 ${duration.toFixed(2)} 秒">
       <small>${timecode(start)}</small><img src="api/still/${encodeURIComponent(id)}/${encodeURIComponent(c.media_id)}" loading="lazy" decoding="async" draggable="false" alt=""><span>${String(i + 1).padStart(2, "0")} · ${esc(titleOf(c))}</span><i></i></button>`;
        })
        .join("") || '<div class="ed-noitems">从素材栏添加一个片段</div>';
    $("#ed-duration").textContent = draft.length + " 段 · " + timecode(elapsed);
    $("#ed-save").textContent =
      sharedSnapshot === draftSnapshot()
        ? "云端草稿 " + knownRevision
        : dirty
          ? "本机草稿"
          : state.current
            ? "已保存版本"
            : "已选素材";
    $('[data-act="undo"]').disabled = !undo.length;
    $('[data-act="redo"]').disabled = !redo.length;
    $('[data-act="prev"]').disabled = cursor <= 0;
    $('[data-act="next"]').disabled = cursor >= draft.length - 1;
    $('[data-act="sequence"]').disabled = !draft.length;
    const currentPiece = lane.querySelector(".is-current");
    if (restoreFocus) currentPiece?.focus({ preventScroll: true });
    if (scroll && currentPiece) {
      // Follow the cut on the horizontal timeline while the viewer watches the monitor.
      const rail = lane.parentElement;
      const track = rail.getBoundingClientRect();
      const clip = currentPiece.getBoundingClientRect();
      if (clip.left < track.left) rail.scrollLeft += clip.left - track.left;
      else if (clip.right > track.right) rail.scrollLeft += clip.right - track.right;
    }
  }
  function renderInspector() {
    const c = draft[cursor],
      box = $(".ed-inspector");
    if (!c) {
      box.innerHTML = "";
      wave.update(null);
      return;
    }
    const opts = groups.get(c.clip_id) || [],
      len = sourceLength(c),
      end = endAt(c);
    wave.update({
      token: c.audio_id || c.media_id,
      seconds: len,
      in_s: c.in_s,
      out_s: end,
      label: titleOf(c) + " · " + labelOf(c),
    });
    box.innerHTML = `<div class="ed-clipline"><b>${esc(titleOf(c))}</b><select aria-label="当前片段候选" class="ed-take" ${opts.length < 2 ? "disabled" : ""}>
      ${opts.map((s) => `<option value="${esc(s.media_id)}" ${s.media_id === c.media_id ? "selected" : ""}>${s.take != null ? "候选 " + esc(String(s.take)) : "成片"}${s.selected ? " · 已选" : s.accepted === false ? " · 需复核" : s.reviewed ? " · 已评审" : ""}</option>`).join("")}</select>
      <small>音画联动</small></div>${byToken.get(c.media_id)?.line ? `<p class="ed-shot-context">${esc(byToken.get(c.media_id).line)}</p>` : ""}<div class="ed-cutcontrols"><div>
      <label>入点（秒）<input class="ed-in" type="number" min="0" max="${len}" step="0.001" value="${c.in_s.toFixed(3)}"></label>
      <label>出点（秒）<input class="ed-out" type="number" min="0" max="${len}" step="0.001" value="${end.toFixed(3)}"></label>
      <button data-act="applytrim">应用剪点</button></div><div class="ed-marktools"><button data-act="setin">播放头设为入点</button><button data-act="setout">播放头设为出点</button><button data-act="extend" ${frames(len) - frames(end) < 12 ? "disabled" : ""}>尾部延长 0.5 秒</button></div><div>
      <button data-act="earlier" ${cursor === 0 ? "disabled" : ""}>前移</button><button data-act="later" ${cursor === draft.length - 1 ? "disabled" : ""}>后移</button>
      <button data-act="split">按播放头分割</button><button data-act="remove">移除</button></div></div>`;
  }
  function paintBin() {
    root
      .querySelectorAll("[data-tab]")
      .forEach((b) =>
        b.classList.toggle("is-current", b.dataset.tab === railTab),
      );
    const box = $(".ed-bin-items");
    if (railTab === "versions") {
      const versions = showArchived
        ? state.archived || []
        : state.versions || [];
      const archiveSwitch =
        state.archived?.length || showArchived
          ? `<button class="ed-archive-toggle quiet" data-archive-list>${showArchived ? "返回版本列表" : "已归档（" + state.archived.length + "）"}</button>`
          : "";
      box.innerHTML =
        (versions
          .map(
            (
              v,
            ) => `<article class="ed-version"><div><b>${v.revision ? "V" + Number(v.revision) + " · " : ""}${esc(v.title)}</b>
      <small>${esc(shortDate(v.created_at))} · ${timecode(v.seconds)}${v.id === state.current ? " · 当前版本" : ""}</small></div>
      <div><button data-version-preview="${esc(v.id)}">播放</button>
      ${
        showArchived
          ? `<button data-restore="${esc(v.id)}">恢复</button>`
          : `
      ${state.versions.length > 1 ? `<button data-compare="${esc(v.id)}">对比</button>` : ""}
      <button data-version-use="${esc(v.id)}" ${v.id === state.current ? "disabled" : ""}>切换</button>
      ${v.id !== state.current ? `<button data-archive="${esc(v.id)}">归档</button>` : ""}`
      }</div></article>`,
          )
          .join("") ||
          `<div class="ed-noitems">${showArchived ? "归档为空" : "导出后可在这里播放和切换版本"}</div>`) +
        archiveSwitch;
      return;
    }
    box.innerHTML =
      Array.from(groups.entries())
        .map(([key, items], i) => {
          const s = items.find((s) => s.selected) || items[0];
          return `<div class="ed-source"><span>${String(i + 1).padStart(2, "0")}</span><div><b>${esc(s.title)}</b>
        <small>${s.seconds ? s.seconds.toFixed(2) + " 秒" : "完整素材"}${items.length > 1 ? " · " + items.length + " 个候选" : ""}</small></div>
        <button data-add="${esc(s.media_id)}" aria-label="添加${esc(s.title)}到时间线" title="添加到时间线">＋</button></div>`;
        })
        .join("") || '<div class="ed-noitems">这个项目尚无可用视频</div>';
  }
  let stopComparison = null;
  function compareVersion(firstId) {
    stopComparison?.();
    const versions = state.versions || [],
      second = versions.find((v) => v.id !== firstId);
    if (!second) return;
    playback = false;
    video.pause();
    syncTransport();
    const box = $(".ed-compare");
    function options(selected) {
      return versions
        .map(
          (v) =>
            `<option value="${esc(v.id)}" ${v.id === selected ? "selected" : ""}>${v.revision ? "V" + Number(v.revision) + " · " : ""}${esc(v.title)} · ${esc(shortDate(v.created_at))}</option>`,
        )
        .join("");
    }
    box.innerHTML = `<section aria-label="版本对比"><header><h2>版本对比</h2><button class="quiet" data-compare-close>关闭</button></header>
      <div class="ed-compare-grid">${[firstId, second.id]
        .map(
          (
            selected,
            i,
          ) => `<div><label>${i ? "版本 B" : "版本 A"}<select>${options(selected)}</select></label>
        <video playsinline preload="metadata" ${i ? "muted" : ""} aria-label="版本 ${i ? "B" : "A"}"></video></div>`,
        )
        .join("")}</div>
      <div class="ed-compare-tools"><button type="button" class="secondary" data-link-play>同步播放</button>
        <input type="range" min="0" max="0" step="0.041667" value="0" aria-label="对比播放时间">
        <output>00:00:00</output><button type="button" class="quiet" data-link-audio>监听 A</button></div></section>`;
    const players = [...box.querySelectorAll("video")],
      selectors = [...box.querySelectorAll("select")],
      scrub = box.querySelector("input"),
      label = box.querySelector("output");
    const playButton = box.querySelector("[data-link-play]"),
      sound = box.querySelector("[data-link-audio]");
    let listening = 0,
      live = false;
    const pause = () => {
      live = false;
      players.forEach((p) => p.pause());
      playButton.textContent = "同步播放";
    };
    function range() {
      const times = players.map((p) => p.duration);
      scrub.max = times.every((t) => Number.isFinite(t) && t > 0)
        ? Math.min(...times)
        : 0;
    }
    function load(i) {
      pause();
      players.forEach((p) => {
        if (p.readyState) p.currentTime = 0;
      });
      scrub.value = 0;
      label.textContent = timecode(0);
      players[i].src =
        "./api/" +
        prefix +
        "/" +
        playbackRoute() +
        "/" +
        encodeURIComponent(selectors[i].value);
      players[i].load();
    }
    for (const [i, p] of players.entries()) {
      selectors[i].onchange = () => load(i);
      p.onloadedmetadata = range;
      p.onended = pause;
      p.onerror = () => {
        pause();
        setError("对比版本暂时无法播放");
      };
      load(i);
    }
    players[0].ontimeupdate = () => {
      if (!live) return;
      const t = players[0].currentTime;
      label.textContent = timecode(t);
      scrub.value = t;
      if (t >= Number(scrub.max)) {
        pause();
        return;
      }
      if (
        !players[1].seeking &&
        Math.abs(players[1].currentTime - t) > 2 / RATE
      )
        players[1].currentTime = t;
    };
    scrub.oninput = () => {
      const t = Number(scrub.value);
      for (const p of players) if (p.readyState) p.currentTime = t;
      label.textContent = timecode(t);
    };
    playButton.onclick = async () => {
      if (live) {
        pause();
        return;
      }
      if (!Number(scrub.max)) return;
      const t =
        Number(scrub.value) >= Number(scrub.max) - 0.05
          ? 0
          : Number(scrub.value);
      players.forEach((p) => {
        p.currentTime = t;
      });
      live = true;
      playButton.textContent = "暂停对比";
      try {
        await Promise.all(players.map((p) => p.play()));
      } catch {
        pause();
      }
    };
    sound.onclick = () => {
      listening = 1 - listening;
      players.forEach((p, i) => {
        p.muted = i !== listening;
      });
      sound.textContent = "监听 " + (listening ? "B" : "A");
    };
    stopComparison = () => {
      pause();
      players.forEach((p) => {
        p.onerror = null;
        p.removeAttribute("src");
        p.load();
      });
      box.replaceChildren();
      stopComparison = null;
    };
    box.querySelector("[data-compare-close]").onclick = () =>
      stopComparison?.();
    box.scrollIntoView({ block: "nearest" });
  }
  function paintJob() {
    const head = state.draft?.revision || 0,
      diverged = head !== knownRevision;
    const conflictBody = conflict
      ? `<p>另一窗口更新了当前版本，你的时间线草稿仍在本机。</p><div>
      <button class="secondary" data-act="rebase">基于新版本保留草稿</button>
      <button class="quiet" data-act="acceptcurrent">载入服务器版本</button></div>`
      : "";
    const draftConflict = diverged
      ? `<p>云端已有草稿 ${head}，本机修改已保留。</p><div>
      <button class="secondary" data-act="loadcloud">载入云端草稿</button>
      <button class="quiet" data-act="keepdraft">保留本机，另存下一版</button></div>`
      : "";
    $(".ed-conflict").innerHTML = conflictBody + draftConflict;
    $('[data-act="savedraft"]').disabled = savingDraft || conflict || diverged;
    $('[data-act="drafthistory"]').disabled = !head;
    const j = state.jobs?.[0];
    const busy = state.jobs.some(activeJob) || inFlight;
    $('[data-act="export"]').disabled = !draft.length || busy || conflict;
    if (!j) {
      $(".ed-job").innerHTML = "";
      return;
    }
    const isActive = activeJob(j);
    $(".ed-job").innerHTML =
      `<div><b>${esc(phases[j.phase] || j.status)}</b><span>${esc(j.title || "")} · ${j.done}/${j.total} 段</span>
      ${isActive ? `<button data-cancel="${esc(j.id)}">取消导出</button>` : ""}</div>
      ${isActive ? `<progress max="${Number(j.total) || 1}" value="${Number(j.done) || 0}"></progress>` : ""}
      ${j.error ? `<p>${esc(j.error)}</p>` : ""}`;
  }
  function paintDraftHistory() {
    const historyBox = $(".ed-drafts"),
      head = state.draft?.revision || 0;
    if (!showDraftHistory || !head) {
      historyBox.replaceChildren();
      return;
    }
    historyBox.innerHTML = `<div><b>服务器草稿</b><label>版本 <input type="number" min="1" max="${head}" step="1" value="${head}" aria-label="草稿版本"></label>
      <span>共 ${head} 版 · 最近保存 ${esc(shortDate(state.draft.updated_at))}</span>
      <button class="secondary" data-act="openhistory">载入</button><button class="quiet" data-act="drafthistory">收起</button></div>`;
  }
  function updateClock() {
    const start = draft.slice(0, cursor).reduce((s, c) => s + lengthOf(c), 0);
    const seconds = activeCompare
      ? video.currentTime
      : start + Math.max(0, video.currentTime - (draft[cursor]?.in_s || 0));
    $("#ed-clock").textContent = timecode(seconds);
  }
  function displayClip(play = false, seek = true) {
    activeCompare = null;
    const revision = ++previewRevision;
    const c = draft[cursor];
    if (!c) {
      detachAudio();
      detachAudio = () => {};
      video.pause();
      video.removeAttribute("src");
      video.load();
      video.hidden = true;
      previewToken = null;
      $(".ed-screen-empty").hidden = false;
      return;
    }
    video.hidden = false;
    $(".ed-screen-empty").hidden = true;
    $(".ed-monitor-mode").textContent = labelOf(c);
    const changed = previewToken !== c.media_id;
    previewToken = c.media_id;
    if (changed) {
      detachAudio();
      video.pause();
      video.src = videoURL(c.media_id);
      video.load();
      const info = byToken.get(c.media_id);
      detachAudio = bindPlayer(video, c.audio_id ? media(c.audio_id) : null, {
        hasAudio: info?.embedded,
        onError: setError,
      });
    }
    const apply = () => {
      if (
        disposed ||
        revision !== previewRevision ||
        previewToken !== c.media_id ||
        activeCompare
      )
        return;
      if (
        Number.isFinite(video.duration) &&
        video.duration > 0 &&
        !sourceLength(c)
      ) {
        byToken.get(c.media_id).seconds = video.duration;
        paintTimeline();
        renderInspector();
      }
      if (seek || changed) video.currentTime = c.in_s;
      if (play)
        video.play().catch(() => {
          playback = false;
          syncTransport();
        });
      updateClock();
    };
    if (video.readyState >= 1) apply();
    else video.addEventListener("loadedmetadata", apply, { once: true });
  }
  function syncTransport() {
    $('[data-act="sequence"]').textContent = playback
      ? "Ⅱ 暂停连播"
      : "▶ 连播时间线";
  }
  function pick(i, play = false) {
    cursor = clamp(i, 0, Math.max(0, draft.length - 1));
    playback = play;
    paintTimeline(true);
    renderInspector();
    displayClip(play, true);
    syncTransport();
    persist();
  }
  function renderWorkspace() {
    paintTimeline();
    renderInspector();
    paintBin();
    paintJob();
    paintDraftHistory();
    syncTransport();
    displayClip(false, true);
  }
  function sourceBoundary() {
    if (disposed || activeCompare || loading || (video.paused && !video.ended))
      return;
    updateClock();
    const c = draft[cursor],
      end = c ? endAt(c) : 0;
    if (c && end && (video.ended || video.currentTime >= end - 0.01)) {
      if (playback && cursor + 1 < draft.length) {
        loading = true;
        pick(cursor + 1, true);
        queueMicrotask(() => {
          loading = false;
        });
      } else {
        video.pause();
        playback = false;
        syncTransport();
      }
    }
  }
  const onTick = () => {
    timing = 0;
    if (disposed || video.paused) return;
    sourceBoundary();
    if (!video.paused) timing = requestAnimationFrame(onTick);
  };
  const watchFrames = () => {
    if (!timing && !disposed) timing = requestAnimationFrame(onTick);
  };
  video.addEventListener("playing", watchFrames);
  video.addEventListener("pause", () => {
    cancelAnimationFrame(timing);
    timing = 0;
  });
  video.addEventListener("ended", sourceBoundary);
  video.addEventListener("timeupdate", updateClock);
  video.addEventListener("error", () => {
    if (video.currentSrc && video.error && !disposed)
      setError("预览暂时无法播放，请刷新媒体或选择其他候选。");
  });
  function payload() {
    return draft.map((c) => ({
      clip_id: c.clip_id,
      media_id: c.media_id,
      audio_id: c.audio_id,
      in_s: c.in_s,
      out_s: c.out_s,
    }));
  }
  async function refresh() {
    if (disposed || loadingStatus) return;
    loadingStatus = true;
    try {
      const next = await api(prefix);
      if (disposed) return;
      const previous = state;
      // A status request can finish after a concurrent explicit save has published the next revision.
      if ((previous.draft?.revision || 0) > (next.draft?.revision || 0))
        next.draft = previous.draft;
      state = next;
      if (
        current !== state.current &&
        (previous.current !== state.current || !conflict)
      ) {
        const done = state.jobs.find(
          (j) => j.version === state.current && j.status === "completed",
        );
        const own = done?.id === ownJob;
        // Edits made while rendering survive publication of their predecessor.
        if ((own && eq(draft, submittedDraft)) || !dirty) {
          dirty = false;
          draft = baseline();
          undo = [];
          redo = [];
          current = state.current;
          conflict = false;
        } else {
          conflict = true;
        }
        persist();
        paintTimeline();
        renderInspector();
        paintBin();
        if (own) {
          toast("剪辑版本已导出");
          ownJob = null;
          railTab = "versions";
          paintBin();
        }
      } else if (
        railTab === "versions" &&
        (!eq(previous.versions, state.versions) ||
          !eq(previous.archived, state.archived))
      )
        paintBin();
      if (current === state.current) conflict = false;
      if (previous.draft?.revision !== state.draft?.revision)
        paintDraftHistory();
      paintJob();
    } catch (e) {
      if (!disposed) setError(e);
    } finally {
      loadingStatus = false;
    }
  }
  let loadingStatus = false,
    ownJob = null,
    submittedDraft = null;
  async function doAction(action) {
    const c = draft[cursor];
    if (action === "savedraft") {
      if (savingDraft) return;
      editTitle = editTitle.trim() || "粗剪";
      $(".ed-name").value = editTitle;
      const snapshot = draftSnapshot(),
        body = {
          base: current,
          revision: knownRevision,
          clips: payload(),
          cursor,
          title: editTitle,
          style: editStyle,
        };
      savingDraft = true;
      paintJob();
      try {
        const record = await api(prefix + "/draft", body);
        if (disposed) return;
        knownRevision = record.revision;
        state.draft = record;
        sharedSnapshot = snapshot;
        persist();
        paintTimeline();
        paintDraftHistory();
        toast("草稿 " + record.revision + " 已保存到服务器");
      } catch (e) {
        await refresh();
        throw e;
      } finally {
        savingDraft = false;
        if (!disposed) paintJob();
      }
      return;
    }
    if (action === "drafthistory") {
      showDraftHistory = !showDraftHistory;
      paintDraftHistory();
      return;
    }
    if (action === "loadcloud" || action === "openhistory") {
      const selected =
        action === "loadcloud"
          ? state.draft?.revision
          : Number($(".ed-drafts input")?.value);
      if (
        !Number.isInteger(selected) ||
        selected < 1 ||
        selected > (state.draft?.revision || 0)
      )
        throw Error("请选择已有的草稿版本");
      if (
        dirty &&
        draftSnapshot() !== sharedSnapshot &&
        !window.confirm("载入这份草稿会替换本机未保存的剪点，继续吗？")
      )
        return;
      const record = await api(prefix + "/draft/" + selected);
      if (disposed) return;
      applyCloud(record);
      restoreForm();
      persist();
      renderWorkspace();
      toast("已载入草稿 " + selected);
      return;
    }
    if (action === "keepdraft") {
      knownRevision = state.draft?.revision || 0;
      sharedSnapshot = null;
      dirty = true;
      persist();
      paintTimeline();
      paintJob();
      toast("已保留本机时间线，点击保存草稿可生成下一版");
      return;
    }
    if (action === "rebase" || action === "acceptcurrent") {
      if (action === "acceptcurrent") {
        if (!window.confirm("载入服务器版本，将替换当前未导出的时间线草稿。"))
          return;
        draft = baseline();
        undo = [];
        redo = [];
        dirty = false;
        cursor = 0;
      }
      current = state.current;
      conflict = false;
      savedRequest = null;
      persist();
      renderWorkspace();
      return;
    }
    if (action === "refreshsources" || action === "autocut") {
      const refreshButton = $('[data-act="' + action + '"]');
      refreshButton.disabled = true;
      try {
        const film = await api("projects/" + encodeURIComponent(id));
        if (disposed) return;
        readSources(film);
        if (action === "autocut") {
          if (!selectedSequence.length) throw Error("尚无已选素材可组接");
          const arranged = copy(selectedSequence);
          if (!eq(draft, arranged)) commit(arranged, 0);
          else {
            paintBin();
            renderInspector();
          }
          toast(
            film.shots?.some((s) => s.selected && s.video)
              ? "已按选片顺序组接 " + arranged.length + " 段"
              : "已把现有影片载入时间线，可按播放头分割",
          );
          return;
        }
        paintBin();
        renderInspector();
        toast("已同步当前可用素材");
      } finally {
        if (!disposed) refreshButton.disabled = false;
      }
      return;
    }
    if (action === "undo" || action === "redo") return history(action);
    if (action === "prev" || action === "next")
      return pick(cursor + (action === "next" ? 1 : -1));
    if (action === "earlier" || action === "later")
      return move(cursor, cursor + (action === "later" ? 1 : -1));
    if (action === "remove")
      return commit(draft.filter((_, i) => i !== cursor));
    if (action === "sequence") {
      if (playback && !video.paused) {
        playback = false;
        video.pause();
        syncTransport();
      } else if (c) {
        playback = true;
        syncTransport();
        displayClip(true, true);
      }
      return;
    }
    if (["setin", "setout", "extend"].includes(action) && c) {
      if (activeCompare || previewToken !== c.media_id || video.readyState < 1)
        throw Error("请先选择已就绪的时间线素材");
      const full = frames(sourceLength(c));
      const head = clamp(frames(video.currentTime), 0, full);
      const first = action === "setin" ? head : frames(c.in_s);
      const last =
        action === "setout"
          ? head
          : frames(endAt(c)) + (action === "extend" ? 12 : 0);
      if (last <= first) throw Error("出点须晚于入点至少一帧");
      if (last > full) throw Error("这段素材的尾部余量不足半秒");
      const next = copy(draft);
      next[cursor].in_s = at(first);
      next[cursor].out_s = last === full ? null : at(last);
      return commit(next);
    }
    if (action === "applytrim" && c) {
      const a = Number($(".ed-in").value),
        b = Number($(".ed-out").value);
      if (
        !Number.isFinite(a) ||
        !Number.isFinite(b) ||
        frames(a) < 0 ||
        frames(a) >= frames(b) ||
        frames(b) > frames(sourceLength(c))
      )
        throw Error("请在片段范围内设置入点和出点");
      const next = copy(draft);
      next[cursor].in_s = at(frames(a));
      next[cursor].out_s =
        frames(b) === frames(sourceLength(c)) ? null : at(frames(b));
      return commit(next);
    }
    if (action === "split" && c) {
      if (activeCompare) throw Error("先选择时间线片段，再按播放头分割");
      const f = frames(video.currentTime);
      if (f <= frames(c.in_s) || f >= frames(endAt(c)))
        throw Error("请先将播放头移到片段内部");
      const next = copy(draft);
      next.splice(cursor, 1, { ...c, out_s: at(f) }, { ...c, in_s: at(f) });
      return commit(next, cursor + 1);
    }
    if (action === "export") {
      if (inFlight) return;
      inFlight = true;
      paintJob();
      setError("");
      const clips = payload(),
        title = $(".ed-name").value.trim() || "自动剪辑",
        style = $(".ed-style").value;
      const signature = JSON.stringify([clips, title, style, current]);
      if (signature !== savedSignature || !savedRequest) {
        savedSignature = signature;
        savedRequest = uid();
      }
      try {
        const j = await api(prefix + "/submit", {
          clips,
          base: current,
          title,
          style,
          request_id: savedRequest,
        });
        if (disposed) return;
        ownJob = j.id;
        submittedDraft = copy(clips);
        await refresh();
      } finally {
        inFlight = false;
        if (!disposed) paintJob();
      }
    }
  }
  const onClick = async (event) => {
    const b = event.target.closest("button");
    if (!b || !root.contains(b) || b.disabled) return;
    try {
      setError("");
      if (b.dataset.tab) {
        railTab = b.dataset.tab;
        paintBin();
      } else if (b.dataset.index !== undefined) pick(Number(b.dataset.index));
      else if (b.dataset.add) {
        const src = byToken.get(b.dataset.add);
        if (!src) return;
        const next = draft.slice();
        next.splice(cursor + 1, 0, newClip(src));
        commit(next, Math.min(cursor + 1, next.length - 1));
      } else if (b.hasAttribute("data-archive-list")) {
        showArchived = !showArchived;
        paintBin();
      } else if (b.dataset.archive || b.dataset.restore) {
        const id = b.dataset.archive || b.dataset.restore;
        const next = await api(prefix + "/archive", {
          version: id,
          archived: !!b.dataset.archive,
        });
        if (disposed) return;
        state = next;
        paintBin();
        toast(
          b.dataset.archive ? "已归档，可在归档列表恢复" : "已恢复到版本列表",
        );
      } else if (b.dataset.compare) {
        compareVersion(b.dataset.compare);
      } else if (b.dataset.versionPreview) {
        stopComparison?.();
        detachAudio();
        detachAudio = () => {};
        playback = false;
        syncTransport();
        activeCompare = b.dataset.versionPreview;
        previewToken = null;
        video.hidden = false;
        $(".ed-screen-empty").hidden = true;
        $(".ed-monitor-mode").textContent = "导出版本";
        video.src =
          "./api/" +
          prefix +
          "/" +
          playbackRoute() +
          "/" +
          encodeURIComponent(activeCompare);
        video.load();
        video.play().catch(() => {});
      } else if (b.dataset.versionUse) {
        if (
          dirty &&
          !window.confirm("切换到这个版本，将替换当前未导出的时间线草稿。")
        )
          return;
        const next = await api(prefix + "/checkout", {
          version: b.dataset.versionUse,
          base: current,
        });
        if (disposed) return;
        state = next;
        current = next.current;
        draft = baseline();
        undo = [];
        redo = [];
        dirty = false;
        conflict = false;
        cursor = 0;
        persist();
        renderWorkspace();
      } else if (b.dataset.cancel) {
        await api(prefix + "/cancel", { job_id: b.dataset.cancel });
        await refresh();
      } else if (b.dataset.act) await doAction(b.dataset.act);
    } catch (e) {
      if (!disposed) setError(e);
    }
  };
  const onChange = (event) => {
    if (event.target.matches(".ed-name,.ed-style")) {
      editTitle = $(".ed-name").value;
      editStyle = $(".ed-style").value;
      dirty = true;
      persist();
      paintTimeline();
      return;
    }
    if (!event.target.matches(".ed-take")) return;
    const src = byToken.get(event.target.value);
    if (!src) return;
    const next = copy(draft);
    next[cursor] = newClip(src);
    commit(next);
  };
  const onDrag = (event) => {
    const target = event.target.closest(".ed-piece");
    if (!target) return;
    if (event.type === "dragstart") {
      dragged = Number(target.dataset.index);
      event.dataTransfer.effectAllowed = "move";
      event.dataTransfer.setData("text/plain", String(dragged));
    }
    if (event.type === "dragover" && dragged !== null) event.preventDefault();
    if (event.type === "drop" && dragged !== null) {
      event.preventDefault();
      move(dragged, Number(target.dataset.index));
      dragged = null;
    }
    if (event.type === "dragend") dragged = null;
  };
  const onTimelineKey = (event) => {
    if (!event.target.closest(".ed-piece") || event.altKey || event.ctrlKey || event.metaKey)
      return;
    const target = {
      ArrowLeft: cursor - 1, ArrowRight: cursor + 1, Home: 0, End: draft.length - 1,
    }[event.key];
    if (target === undefined) return;
    event.preventDefault();
    if (target >= 0 && target < draft.length && target !== cursor) pick(target);
  };
  root.addEventListener("click", onClick);
  root.addEventListener("keydown", onTimelineKey);
  root.addEventListener("change", onChange);
  root.addEventListener("input", onFormInput);
  function onFormInput(e) {
    if (e.target.matches(".ed-name")) onChange(e);
  }
  ["dragstart", "dragover", "drop", "dragend"].forEach((type) =>
    root.addEventListener(type, onDrag),
  );
  renderWorkspace();
  interval = setInterval(refresh, 3000);
  return () => {
    disposed = true;
    wave.close();
    stopComparison?.();
    detachAudio();
    clearInterval(interval);
    cancelAnimationFrame(timing);
    video.pause();
    video.removeAttribute("src");
    video.load();
    root.removeEventListener("click", onClick);
    root.removeEventListener("keydown", onTimelineKey);
    root.removeEventListener("change", onChange);
    root.removeEventListener("input", onFormInput);
    ["dragstart", "dragover", "drop", "dragend"].forEach((type) =>
      root.removeEventListener(type, onDrag),
    );
  };
}
