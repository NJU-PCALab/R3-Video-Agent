export function mountMarkers(root, project, token, video, ui) {
  if (!video || !token) return;
  const { esc, api, toast } = ui,
    url =
      "markers/" +
      encodeURIComponent(project) +
      "/" +
      encodeURIComponent(token);
  const clock = (t) => {
    t = Math.max(0, t || 0);
    return (
      Math.floor(t / 60) +
      ":" +
      Math.floor(t % 60)
        .toString()
        .padStart(2, "0") +
      "." +
      Math.floor((t % 1) * 10)
    );
  };
  let items = [],
    stamp = 0,
    request = null,
    saving = false,
    readSeq = 0;
  root.innerHTML =
    '<details class="markerbox"><summary>时间点批注 <span class="minor" data-n></span></summary><div class="markerwrap"><div data-list></div><form><label class="field">此帧的意见<textarea rows="2" maxlength="2000" placeholder="标记这一帧的对白、表演或剪点"></textarea></label><div class="row between"><button class="secondary" type="button" data-pin>定位当前帧</button><button class="primary">保存批注</button></div></form><p class="pagemsg" role="status"></p></div></details>';
  const el = root.querySelector("details"),
    form = root.querySelector("form"),
    box = form.querySelector("textarea"),
    pin = root.querySelector("[data-pin]"),
    msg = root.querySelector(".pagemsg");
  function capture() {
    stamp = Number(video.currentTime) || 0;
    pin.textContent = "定位当前帧 · " + clock(stamp);
    request = null;
  }
  function render() {
    root.querySelector("[data-n]").textContent = items.length
      ? "（" + items.length + "）"
      : "";
    root.querySelector("[data-list]").innerHTML = items
      .map(
        (x, i) =>
          '<div class="markrow ' +
          (x.resolved ? "done" : "") +
          '"><button class="marktime" type="button" data-goto="' +
          i +
          '">' +
          clock(x.at) +
          "</button><span>" +
          esc(x.body) +
          '</span><button class="quiet" type="button" data-toggle="' +
          i +
          '">' +
          (x.resolved ? "重新打开" : "标为已处理") +
          "</button></div>",
      )
      .join("");
  }
  async function reload() {
    const n = ++readSeq;
    const d = await api(url);
    if (n === readSeq) {
      items = d.items;
      render();
    }
  }
  el.addEventListener("toggle", () => {
    if (el.open) {
      capture();
      reload().catch((e) => (msg.textContent = e.message));
    }
  });
  pin.onclick = () => {
    video.pause();
    capture();
  };
  box.oninput = () => {
    request = null;
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (saving || !box.value.trim()) return;
    if (!request) request = crypto.randomUUID();
    saving = true;
    try {
      const d = await api(url + "/add", {
        body: box.value.trim(),
        at: stamp,
        request_id: request,
      });
      ++readSeq;
      items = d.items;
      render();
      box.value = "";
      request = null;
      msg.textContent = "";
      toast("已保存时间点批注");
    } catch (e) {
      msg.textContent = e.message;
    } finally {
      saving = false;
    }
  };
  root.addEventListener("click", async (e) => {
    const jump = e.target.closest("[data-goto]");
    if (jump) {
      const x = items[+jump.dataset.goto];
      if (!x) return;
      video.pause();
      video.currentTime = x.at;
      video.scrollIntoView({ block: "center" });
      capture();
      return;
    }
    const toggle = e.target.closest("[data-toggle]");
    if (!toggle) return;
    const x = items[+toggle.dataset.toggle];
    if (!x) return;
    toggle.disabled = true;
    try {
      const d = await api(url + "/resolve", {
        id: x.id,
        rev: x.rev,
        resolved: !x.resolved,
      });
      ++readSeq;
      items = d.items;
      render();
      msg.textContent = "";
    } catch (err) {
      msg.textContent = err.message;
      await reload().catch(() => {});
    } finally {
      toggle.disabled = false;
    }
  });
}
