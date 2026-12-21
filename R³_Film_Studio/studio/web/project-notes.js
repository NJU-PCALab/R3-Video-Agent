import { tabDrafts } from "./workspace.js";
// Autosave only the local draft. Publishing a note is an explicit revision-checked write.
export function projectNotes(id, ui) {
  const key = "note-draft:" + id;
  const url = "notes/" + encodeURIComponent(id);
  const getDraft = () => {
    const raw = tabDrafts.getItem(key);
    if (raw === null) return null;
    try {
      const d = JSON.parse(raw);
      if (typeof d.body === "string" && Number.isInteger(d.rev)) return d;
    } catch {}
    return { body: raw, rev: -1 };
  };
  let draft = getDraft(),
    server = null,
    attempt = 0;
  function stash() {
    if (draft) tabDrafts.setItem(key, JSON.stringify(draft));
    else tabDrafts.removeItem(key);
  }
  async function mount(panel) {
    const n = ++attempt;
    const fetched = await ui.api(url);
    if (!panel.isConnected || n !== attempt) return;
    server = fetched;
    function paint() {
      const conflict =
        draft && draft.rev !== server.rev && draft.body !== server.body;
      panel.innerHTML =
        '<label class="field">项目笔记<textarea maxlength="20000" placeholder="记录修改意见、候选偏好或剪点"></textarea></label>' +
        (conflict
          ? '<div class="conflict"><strong>服务器笔记有更新</strong><p class="text"></p><div class="row"><button class="secondary" data-use="remote">载入服务器版本</button><button class="secondary" data-use="mine">保留本机草稿编辑</button></div></div>'
          : "") +
        '<div class="row"><button class="secondary" data-save>保存笔记</button><span class="minor" data-state></span></div>';
      const box = panel.querySelector("textarea"),
        save = panel.querySelector("[data-save]"),
        state = panel.querySelector("[data-state]");
      box.value = draft?.body ?? server.body;
      state.textContent = draft ? "本机有草稿" : "已同步";
      save.disabled = Boolean(conflict);
      box.oninput = () => {
        draft = { body: box.value, rev: draft?.rev ?? server.rev };
        stash();
        state.textContent = "本机有草稿";
      };
      if (conflict) {
        panel.querySelector(".conflict p").textContent =
          server.body || "服务器版本为空";
        panel.querySelector('[data-use="remote"]').onclick = () => {
          draft = null;
          stash();
          paint();
        };
        panel.querySelector('[data-use="mine"]').onclick = () => {
          draft = { body: box.value, rev: server.rev };
          stash();
          paint();
        };
      }
      save.onclick = async () => {
        const submitted = { body: box.value, rev: draft?.rev ?? server.rev };
        save.disabled = true;
        try {
          server = await ui.api(url, submitted);
          if (box.value === submitted.body) draft = null;
          else draft = { body: box.value, rev: server.rev };
          stash();
          ui.toast("笔记已保存");
        } catch (err) {
          ui.toast(err.message);
          try {
            server = await ui.api(url);
          } catch {}
        }
        if (panel.isConnected && attempt === n) paint();
      };
    }
    paint();
  }
  return {
    mount,
    unmount() {
      attempt++;
    },
  };
}
