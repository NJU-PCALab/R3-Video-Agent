const types = {
  character: "角色",
  scene: "场景",
  prop: "道具",
  audio: "音色与音频",
  reference: "镜头参考",
  video: "视频",
  other: "其他",
};
const angles = {
  front: "正面",
  profile: "侧面",
  back: "背面",
  face: "面部特写",
  wide: "全景",
  reverse: "反打",
  side: "侧面",
  detail: "细节",
};
const derived = new Set(["角色图集", "分视角", "镜头参考图"]);
function baseType(a) {
  if (a.kind === "audio") return "audio";
  if (a.kind === "video") return "video";
  if (a.role === "character" || a.role?.includes("角色")) return "character";
  if (a.role === "scene" || a.role?.includes("场景")) return "scene";
  if (a.role === "prop" || a.role?.includes("道具")) return "prop";
  return "other";
}

export function assetModel(assets) {
  const rows = (assets || []).filter(
    (a) => a && a.media && ["image", "audio", "video"].includes(a.kind),
  );
  const bases = new Map(),
    groups = new Map();
  for (const a of rows) {
    if (a.id && !derived.has(a.role) && !bases.has(a.id)) bases.set(a.id, a);
  }
  const items = rows.map((a) => {
    const group = a.id || a.media,
      base = bases.get(group);
    const sheet = a.role === "角色图集",
      panel = a.role === "分视角";
    const groupTitle = base?.name || a.id || a.name || "素材";
    const type =
      a.role === "镜头参考图"
        ? "reference"
        : panel || sheet
          ? base
            ? baseType(base)
            : "other"
          : baseType(a);
    const rawAngle = panel ? (a.name || "").split("·").at(-1).trim() : "";
    const angle = angles[rawAngle] || rawAngle;
    const role = sheet
      ? "设定图集"
      : panel
        ? "分视角"
        : a.role === "镜头参考图"
          ? a.role
          : types[type];
    const title = sheet
      ? groupTitle + " · 图集"
      : panel
        ? groupTitle + " · " + (angle || "分视角")
        : a.role === "镜头参考图" && base
          ? groupTitle + " · 镜头参考"
          : a.name || a.id || role;
    const recorded = a.accepted === true || a.accepted === false;
    const status = recorded
      ? panel
        ? a.accepted
          ? "已列为可用"
          : "未列为可用"
        : a.accepted
          ? "已通过"
          : "未获通过"
      : "无评审记录";
    const item = {
      ...a,
      group,
      groupTitle,
      type,
      roleLabel: role,
      angle,
      title,
      status,
      query: [title, a.name, a.id, a.role, types[type], angle, status]
        .filter(Boolean)
        .join(" ")
        .toLowerCase(),
    };
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(item);
    return item;
  });
  for (const group of groups.values()) {
    const duplicates = new Map();
    for (const a of group) {
      if (!duplicates.has(a.title)) duplicates.set(a.title, []);
      duplicates.get(a.title).push(a);
    }
    for (const same of duplicates.values()) {
      if (same.length > 1)
        same.forEach((a, i) => {
          a.variant = i + 1 + "/" + same.length;
        });
    }
  }
  return { items, groups };
}

export function filterAssets(model, term, type, group) {
  const words = term.toLowerCase().trim().split(/\s+/).filter(Boolean);
  return model.items.filter(
    (a) =>
      (!type || a.type === type) &&
      (!group || a.group === group) &&
      words.every((w) => a.query.includes(w)),
  );
}

const node = (tag, cls, text) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
};

export function mountAssets(root, project, assets, ui) {
  let model = assetModel(assets),
    active = null,
    activeMedia = null,
    shown = 24,
    stamp = "";
  const wrap = node("section", "as-view");
  wrap.setAttribute("aria-label", "项目素材");
  wrap.innerHTML =
    '<div class="as-tools"><label class="as-search">' +
    ui.icon("search") +
    '<input type="search" aria-label="搜索素材" placeholder="搜索名称、编号或视角"></label>' +
    '<div class="as-filters"><select aria-label="素材种类"></select><select aria-label="角色或素材组"></select></div></div>' +
    '<p class="as-count minor" aria-live="polite"></p><div class="as-grid"></div>' +
    '<button class="secondary as-more" type="button" hidden>显示更多</button>';
  root.replaceChildren(wrap);
  const search = wrap.querySelector("input"),
    [type, group] = wrap.querySelectorAll("select");
  const grid = wrap.querySelector(".as-grid"),
    count = wrap.querySelector(".as-count"),
    more = wrap.querySelector(".as-more");
  const dialog = node("dialog", "as-dialog");
  dialog.setAttribute("aria-label", "素材查看器");
  dialog.innerHTML =
    '<header><div><p class="as-kicker"></p><h2></h2></div><button type="button" class="icon as-close" aria-label="关闭素材">' +
    ui.icon("x") +
    "</button></header>" +
    '<div class="as-stage"></div><div class="as-record"></div><nav aria-label="同组素材"></nav>';
  wrap.append(dialog);
  const stage = dialog.querySelector(".as-stage"),
    record = dialog.querySelector(".as-record"),
    strip = dialog.querySelector("nav");
  const tokenUrl = (a) => ui.media(a.media);
  const thumbUrl = (a) =>
    "api/still/" +
    encodeURIComponent(project) +
    "/" +
    encodeURIComponent(a.media);

  function options(el, values, all) {
    const prev = el.value;
    el.replaceChildren(new Option(all, ""));
    for (const [key, title] of values) el.add(new Option(title, key));
    if ([...el.options].some((o) => o.value === prev)) el.value = prev;
  }
  function filters() {
    const available = new Set(model.items.map((a) => a.type));
    options(
      type,
      Object.entries(types).filter(([k]) => available.has(k)),
      "所有种类",
    );
    const groups = [...model.groups.entries()].filter(
      ([, x]) =>
        (x.length > 1 || ["character", "scene"].includes(x[0].type)) &&
        (!type.value || x.some((a) => a.type === type.value)),
    );
    options(
      group,
      groups.map(([k, x]) => [k, x[0].groupTitle + " · " + x.length + " 份"]),
      "所有角色和素材组",
    );
    group.disabled = !groups.length;
  }
  function badge(a) {
    return node(
      "span",
      "as-status " +
        (a.accepted === true
          ? "as-ok"
          : a.accepted === false
            ? "as-review"
            : ""),
      a.status,
    );
  }
  function thumb(a) {
    const frame = node("span", "as-thumb as-" + a.kind);
    if (a.kind === "audio") {
      frame.innerHTML = ui.icon("pulse");
    } else {
      const img = node("img");
      img.loading = "lazy";
      img.decoding = "async";
      img.alt = "";
      img.addEventListener(
        "error",
        () => {
          frame.replaceChildren(node("small", "", "预览暂不可用"));
        },
        { once: true },
      );
      img.src = thumbUrl(a);
      frame.append(img);
      if (a.kind === "video") {
        const play = node("i");
        play.innerHTML = ui.icon("play");
        frame.append(play);
      }
    }
    return frame;
  }
  function tile(a) {
    const b = node("button", "as-card");
    b.type = "button";
    b.dataset.asset = a.media;
    b.setAttribute(
      "aria-label",
      "查看" +
        a.title +
        (a.variant ? "，同名素材 " + a.variant : "") +
        "，" +
        a.status,
    );
    const caption = node("span", "as-caption");
    caption.append(
      node("strong", "", a.title + (a.variant ? " · " + a.variant : "")),
      node("small", "", a.roleLabel),
      badge(a),
    );
    b.append(thumb(a), caption);
    return b;
  }
  function render() {
    const match = filterAssets(model, search.value, type.value, group.value);
    const filtered = !!(search.value.trim() || type.value || group.value);
    count.textContent = filtered
      ? "匹配 " + match.length + " / " + model.items.length + " 份素材"
      : model.items.length + " 份素材";
    grid.replaceChildren(...match.slice(0, shown).map(tile));
    more.hidden = match.length <= shown;
    if (!match.length)
      grid.append(
        node(
          "p",
          "as-empty",
          model.items.length ? "没有匹配的素材" : "此项目尚无可浏览素材",
        ),
      );
  }
  function reset() {
    stopMedia();
    active = null;
    stage.replaceChildren();
    strip.replaceChildren();
    record.replaceChildren();
  }
  function stopMedia() {
    if (!activeMedia) return;
    activeMedia.pause();
    activeMedia.removeAttribute("src");
    activeMedia.load();
    activeMedia = null;
  }
  function view(a) {
    stopMedia();
    active = a;
    stage.replaceChildren();
    const el = node(a.kind === "image" ? "img" : a.kind);
    if (a.kind === "image") {
      el.alt = a.title;
    } else {
      el.controls = true;
      el.preload = "metadata";
      activeMedia = el;
      if (a.kind === "video") el.playsInline = true;
      el.addEventListener("play", () => {
        const v = root.closest(".desk")?.querySelector("#viewer video");
        v?.pause();
      });
    }
    el.addEventListener("error", () => {
      if (active?.media === a.media && el.getAttribute("src"))
        stage.replaceChildren(node("p", "", "素材暂时无法播放或显示"));
    });
    el.src = tokenUrl(a);
    stage.className = "as-stage as-" + a.kind;
    stage.append(el);
    details(a);
    if (!dialog.open) dialog.showModal();
  }
  function details(a) {
    dialog.querySelector("h2").textContent =
      a.title + (a.variant ? " · " + a.variant : "");
    dialog.querySelector(".as-kicker").textContent =
      a.roleLabel + (a.id ? "　" + a.id : "");
    record.replaceChildren(
      badge(a),
      node("span", "", a.name || a.id || a.roleLabel),
    );
    if (a.role && a.role !== a.roleLabel && !derived.has(a.role))
      record.append(node("span", "", a.role));
    const peers = model.groups.get(a.group) || [a];
    strip.replaceChildren();
    if (peers.length > 1) {
      strip.append(node("p", "minor", "同组素材 · " + peers.length));
      const buttons = node("div", "as-peers");
      for (const item of peers) {
        const label = item.angle || item.roleLabel;
        const b = node(
          "button",
          "secondary",
          label + (item.variant ? " " + item.variant : ""),
        );
        b.type = "button";
        b.dataset.peer = item.media;
        b.setAttribute("aria-pressed", String(item.media === a.media));
        buttons.append(b);
      }
      strip.append(buttons);
    }
  }
  function close() {
    reset();
    dialog.close();
  }
  dialog.querySelector(".as-close").addEventListener("click", close);
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog) close();
  });
  dialog.addEventListener("close", () => {
    if (!dialog.open) reset();
  });
  for (const el of [search, type, group]) {
    el.addEventListener(el === search ? "input" : "change", () => {
      shown = 24;
      if (el === type) filters();
      render();
    });
  }
  more.addEventListener("click", () => {
    shown += 24;
    render();
  });
  wrap.addEventListener("click", (e) => {
    const b = e.target.closest("[data-asset],[data-peer]");
    if (b) {
      const hit = model.items.find(
        (a) => a.media === (b.dataset.asset || b.dataset.peer),
      );
      if (hit) view(hit);
    }
  });
  function update(next) {
    const signature = JSON.stringify(
      (next || []).map((a) => [
        a.id,
        a.name,
        a.role,
        a.kind,
        a.media,
        a.accepted,
      ]),
    );
    if (signature === stamp) return;
    stamp = signature;
    model = assetModel(next);
    filters();
    render();
    if (active) {
      const latest = model.items.find((a) => a.media === active.media);
      if (latest) {
        active = latest;
        details(latest);
      } else {
        dialog.close();
      }
    }
  }
  update(assets);
  return {
    update,
    unmount() {
      if (dialog.open) dialog.close();
      reset();
      wrap.remove();
    },
  };
}
