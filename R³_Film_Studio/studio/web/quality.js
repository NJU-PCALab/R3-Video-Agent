// Keep playback position when switching between an original film and its verified viewing copy.
export function bindQuality(root, project, token, video, ui) {
  root.hidden = true;
  root.replaceChildren();
  if (!token || !video) return () => {};
  const url =
    "screening/" +
    encodeURIComponent(project) +
    "/" +
    encodeURIComponent(token);
  let closed = false,
    selected = "original",
    pending = null,
    endWait = () => {},
    timer;
  const native = ui.videoURL(token),
    proxy = "api/" + url + "/play";
  function stopWait() {
    clearTimeout(timer);
    endWait();
    endWait = () => {};
  }
  function show(state, label) {
    root.querySelectorAll("button").forEach((b) => {
      b.setAttribute("aria-pressed", String(state === b.dataset.q));
    });
    root.querySelector("output").textContent = label;
  }
  function switchTo(target, fallback = false) {
    if (closed || (!fallback && target === selected)) return;
    const snap = pending || {
      at: Number.isFinite(video.currentTime) ? video.currentTime : 0,
      play: !video.paused && !video.ended,
      volume: video.volume,
      muted: video.muted,
      speed: video.playbackRate,
    };
    stopWait();
    pending = snap;
    selected = target;
    const expected = target === "original" ? native : proxy;
    show(target, "切换中…");
    function fail() {
      if (closed || video.getAttribute("src") !== expected) return;
      stopWait();
      if (target !== "original") {
        ui.toast("流畅版暂时无法播放，正在切回原画");
        switchTo("original", true);
      } else {
        pending = null;
        show("original", "请重新播放");
      }
    }
    function ready() {
      if (closed || video.getAttribute("src") !== expected) return;
      stopWait();
      if (Number.isFinite(video.duration))
        video.currentTime = Math.min(snap.at, video.duration);
      else video.currentTime = snap.at;
      video.volume = snap.volume;
      video.muted = snap.muted;
      video.playbackRate = snap.speed;
      pending = null;
      show(target, "");
      if (snap.play)
        video.play().catch(() => {
          if (!closed) ui.toast("已定位，点击播放即可继续");
        });
    }
    video.pause();
    video.addEventListener("loadedmetadata", ready);
    video.addEventListener("error", fail);
    endWait = () => {
      video.removeEventListener("loadedmetadata", ready);
      video.removeEventListener("error", fail);
    };
    timer = setTimeout(fail, 30000);
    video.src = expected;
    video.load();
  }
  ui.api(url)
    .then((d) => {
      if (closed || !root.isConnected || !d.available) return;
      root.innerHTML =
        '<div role="group" aria-label="播放清晰度"><button type="button" data-q="original">原画</button><button type="button" data-q="smooth">流畅</button></div><output aria-live="polite"></output>';
      const proxyButton = root.querySelector('[data-q="smooth"]');
      if (d.width > 0 && d.height > 0)
        proxyButton.title = d.width + " × " + d.height + " · 原音轨";
      root.querySelectorAll("button").forEach((b) => {
        b.onclick = () => switchTo(b.dataset.q);
      });
      root.hidden = false;
      show(selected, "");
    })
    .catch(() => {
      /* Original film playback works independently of this optional viewing copy. */
    });
  return () => {
    closed = true;
    stopWait();
    root.hidden = true;
    root.replaceChildren();
  };
}
