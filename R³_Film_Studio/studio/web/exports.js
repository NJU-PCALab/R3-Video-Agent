import { playbackRoute } from "./player.js";
export async function mountExports(root, ui) {
  const editions = (await ui.api("exports")).items;
  if (!root.isConnected) return;
  if (!editions.length) {
    root.innerHTML = '<div class="empty">导出的剪辑版本会显示在这里。</div>';
    return;
  }
  const { esc, fmt, icon } = ui;
  root.innerHTML =
    '<div class="section-head"><h2>剪辑成片<span class="count">' +
    editions.length +
    '</span></h2></div><div class="exportshelf"></div>';
  const shelf = root.querySelector(".exportshelf");
  editions.forEach((row) => {
    const card = document.createElement("article");
    card.className = "exportcard";
    const key = encodeURIComponent(row.project);
    card.innerHTML =
      '<button class="exportplay" aria-label="播放 ' +
      esc(row.version_title) +
      '"><img loading="lazy" src="api/poster/' +
      key +
      '/640" alt="">' +
      "<span>" +
      icon("play") +
      "</span></button><div><strong>" +
      esc(row.version_title) +
      '</strong><p class="minor">' +
      esc(row.title) +
      " · " +
      esc(fmt(row.seconds)) +
      " · V" +
      Number(row.revision) +
      "</p>" +
      '<a class="quiet" href="#edit/' +
      key +
      '">进入剪辑台 ' +
      icon("arrow") +
      "</a></div>";
    card.querySelector("button").onclick = () =>
      ui.modal(
        row.version_title,
        '<video controls autoplay playsinline preload="metadata" src="api/edits/' +
          key +
          "/" +
          playbackRoute() +
          "/" +
          encodeURIComponent(row.id) +
          '"></video>',
      );
    shelf.append(card);
  });
}
