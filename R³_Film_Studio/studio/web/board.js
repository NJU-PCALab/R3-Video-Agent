export async function mountBoard(root, id, ui) {
  const { api, esc, fmt, icon } = ui;
  const key = encodeURIComponent(id);
  const detail = await api("projects/" + key);
  const shots = detail.shots || [];
  const groups = [...new Set(shots.map((s) => s.scene).filter(Boolean))];
  root.innerHTML =
    '<a class="back" href="#project/' +
    key +
    '">' +
    icon("chevron") +
    "放映室</a>" +
    '<div class="section-head"><div><p class="minor">' +
    esc(detail.title) +
    '</p><h1>分镜故事板</h1></div><a class="secondary" href="#edit/' +
    key +
    '">' +
    icon("cut") +
    "进入剪辑台</a></div>" +
    '<div class="toolbar"><div class="tabs"><button class="current" data-filter="all">全部分镜</button><button data-filter="selected">已选片</button><button data-filter="pending">待选片</button></div>' +
    '<div class="row"><label class="search">' +
    icon("search") +
    '<input type="search" placeholder="搜索动作、人物、对白" aria-label="搜索分镜"></label><select aria-label="场景"><option value="">所有场景</option>' +
    groups
      .map((s, i) => '<option value="' + i + '">' + esc(s) + "</option>")
      .join("") +
    '</select></div></div><div class="boardgrid"></div>';
  let filter = "all";
  function render() {
    const term = root.querySelector("input").value.trim().toLowerCase();
    const index = root.querySelector("select").value;
    const scene = index === "" ? "" : groups[Number(index)];
    const cards = shots
      .map((shot, i) => ({ shot, i }))
      .filter(
        ({ shot }) =>
          (!scene || shot.scene === scene) &&
          (filter === "all" ||
            (filter === "selected") === Boolean(shot.selected)) &&
          (!term ||
            [
              shot.title,
              shot.action,
              shot.scene,
              ...(shot.dialogue || []).flatMap((d) => [d.speaker, d.text]),
            ]
              .join(" ")
              .toLowerCase()
              .includes(term)),
      );
    const box = root.querySelector(".boardgrid");
    box.innerHTML =
      cards
        .map(({ shot: s, i }) => {
          const file = s.video || s.takes?.find((t) => t.video)?.video;
          const line = (s.dialogue || [])
            .map((d) => [d.speaker, d.text].filter(Boolean).join(" · "))
            .join("　");
          return (
            '<a class="boardcard" href="#project/' +
            key +
            "/" +
            encodeURIComponent(s.id) +
            '">' +
            '<div class="thumb"><span class="postername">' +
            (file ? "" : "待制作") +
            "</span>" +
            (file
              ? '<img loading="lazy" src="api/still/' +
                key +
                "/" +
                encodeURIComponent(file) +
                '" alt="">'
              : "") +
            '<span class="badge">' +
            (s.selected ? "已选片" : file ? "待选片" : "已规划") +
            "</span></div>" +
            '<div class="boardcopy"><div class="row between"><b>第 ' +
            (i + 1) +
            ' 段</b><span class="mono">' +
            esc(fmt(s.seconds)) +
            "</span></div>" +
            '<p class="boardaction">' +
            esc(s.action || s.title || s.id) +
            "</p>" +
            (line ? '<p class="boardline">' + esc(line) + "</p>" : "") +
            "<small>" +
            esc(
              [s.scene, s.takes?.length ? s.takes.length + " 个候选" : ""]
                .filter(Boolean)
                .join(" · "),
            ) +
            "</small></div></a>"
          );
        })
        .join("") || '<div class="empty">没有符合条件的分镜</div>';
  }
  root.querySelector("input").addEventListener("input", render);
  root.querySelector("select").addEventListener("change", render);
  root.querySelectorAll("[data-filter]").forEach((button) =>
    button.addEventListener("click", () => {
      filter = button.dataset.filter;
      root
        .querySelectorAll("[data-filter]")
        .forEach((b) => b.classList.toggle("current", b === button));
      render();
    }),
  );
  render();
}
