// Keep the native document shape intact. A scene or a shot can be edited without
// losing unshown continuity, routing or asset fields in the same document.
const labels = {
  title: "标题",
  scenes: "场次",
  clips: "分镜",
  dialogue: "对白",
  lines: "对白",
  text: "台词",
  speaker: "说话人",
  delivery: "语气与表演",
  purpose: "场景目的",
  action: "动作",
  change: "转折",
  seconds: "时长（秒）",
  scene_id: "场景 ID",
  opening: "起始画面",
  closing: "结束画面",
  camera: "镜头与机位",
  camera_segments: "机位段落",
  render_spec: "画面与生成描述",
  assets: "资产",
  description: "描述",
  role: "用途",
  on_screen_or_offscreen: "画内／画外",
  name: "名称",
  prompt: "提示词",
  id: "编号",
  location: "地点",
  beat: "情节",
  character: "人物",
  time_of_day: "时间",
  sound: "声音",
  framing: "构图",
  transition: "转场",
  reference_requirements: "所需参考",
  scene: "场景",
  dialogue_bindings: "对白绑定",
  duration_s: "时长（秒）",
};
const pretty = (key) => labels[key] || key;
export function structuredEntries(doc, stage) {
  const listKey = stage === "screenplay" ? "scenes" : "clips";
  const wrapped = doc?.[stage] && !Array.isArray(doc[stage]) ? [stage] : [];
  const body = wrapped.length ? doc[stage] : doc;
  const list = body?.[listKey];
  if (!Array.isArray(list) || !list.length)
    return [{ path: [], title: "完整文稿" }];
  return list.map((row, index) => ({
    path: [...wrapped, listKey, index],
    title:
      (stage === "screenplay"
        ? "第 " + (index + 1) + " 场"
        : "第 " + (index + 1) + " 镜") +
      (row?.title || row?.name ? " · " + (row.title || row.name) : ""),
  }));
}
export function fieldAt(doc, path) {
  return path.reduce((obj, key) => obj?.[key], doc);
}
export function setField(doc, path, value) {
  if (
    !path.length ||
    path.some((k) => ["__proto__", "prototype", "constructor"].includes(k))
  )
    throw Error("字段路径无效。");
  const parent = fieldAt(doc, path.slice(0, -1)),
    key = path.at(-1);
  if (!parent || typeof parent !== "object" || !Object.hasOwn(parent, key))
    throw Error("文稿字段已变更。");
  parent[key] = value;
}
export function readDocument(json) {
  let doc;
  try {
    doc = JSON.parse(json);
  } catch {
    throw Error("完整文档的 JSON 格式有误，请修正后保存。");
  }
  if (!doc || typeof doc !== "object" || Array.isArray(doc))
    throw Error("文稿须为 JSON 对象。");
  return doc;
}
export function renderFields(value, path, esc, depth = 0) {
  const key = path.at(-1),
    name =
      typeof key === "number"
        ? "第 " + (key + 1) + " 项"
        : pretty(key || "文稿");
  if (value && typeof value === "object") {
    const rows = Object.entries(value);
    if (!rows.length) return "";
    const inner = rows
      .map(([k, v]) =>
        renderFields(
          v,
          [...path, Array.isArray(value) ? Number(k) : k],
          esc,
          depth + 1,
        ),
      )
      .join("");
    if (!inner || depth === 0) return inner;
    return (
      '<details class="stage-entry"' +
      (depth === 1 && ["dialogue", "render_spec"].includes(key)
        ? " open"
        : "") +
      "><summary>" +
      esc(name) +
      (Array.isArray(value) ? "（" + rows.length + "）" : "") +
      "</summary>" +
      inner +
      "</details>"
    );
  }
  if (value === null || typeof value === "undefined") return "";
  const attrs =
    ' data-field="' +
    esc(JSON.stringify(path)) +
    '" data-kind="' +
    typeof value +
    '"';
  let input;
  if (typeof value === "boolean")
    input = '<input type="checkbox"' + attrs + (value ? " checked" : "") + ">";
  else if (typeof value === "number")
    input =
      '<input type="number" required step="any"' +
      attrs +
      ' value="' +
      esc(value) +
      '">';
  else if (["id", "scene_id", "speaker", "name", "title"].includes(key))
    input = "<input" + attrs + ' value="' + esc(value) + '">';
  else input = '<textarea rows="2"' + attrs + ">" + esc(value) + "</textarea>";
  return (
    '<label class="field stage-primitive">' + esc(name) + input + "</label>"
  );
}
