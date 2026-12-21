// One decoded source waveform. Scrubbing is frame-aligned and never changes an edit on its own.
export function mountWave(root, video, api, project, seek) {
  root.innerHTML = `<summary>原声波形与逐帧定位</summary>
    <div class="wave-main"><div class="wave-head"><span data-label></span><output data-time></output></div>
    <div class="wave-track" role="slider" tabindex="0" aria-label="素材播放头" aria-valuemin="0" aria-valuemax="0" aria-valuenow="0">
      <canvas aria-hidden="true"></canvas><i aria-hidden="true" class="wave-headline"></i>
    </div><div class="wave-foot"><span data-info role="status"></span><button type="button" class="quiet" data-retry hidden>重试</button></div></div>`;
  const track = root.querySelector(".wave-track"),
    canvas = root.querySelector("canvas"),
    line = root.querySelector(".wave-headline"),
    title = root.querySelector("[data-label]"),
    output = root.querySelector("[data-time]"),
    info = root.querySelector("[data-info]"),
    retry = root.querySelector("[data-retry]");
  const cache = new Map(),
    pending = new Map();
  let clip = null,
    wave = null,
    disposed = false,
    serial = 0,
    dragging = null,
    resize = null,
    timer = null;
  const pos = (seconds) =>
    Math.max(0, Math.min(clip?.seconds || 0, seconds || 0));
  function mark(value) {
    if (!clip || !root.open) return;
    const t = pos(value),
      frames = Math.round(t * 24);
    line.style.left = (clip.seconds ? (100 * t) / clip.seconds : 0) + "%";
    output.textContent = [
      Math.floor(frames / 1440),
      Math.floor(frames / 24) % 60,
      frames % 24,
    ]
      .map((n) => String(n).padStart(2, "0"))
      .join(":");
    track.setAttribute("aria-valuenow", t.toFixed(3));
    track.setAttribute("aria-valuetext", output.textContent);
  }
  function draw() {
    if (!root.open || !clip || disposed) return;
    const width = track.clientWidth,
      height = track.clientHeight;
    if (width < 2 || height < 2) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.scale(ratio, ratio);
    ctx.fillStyle = "#101516";
    ctx.fillRect(0, 0, width, height);
    ctx.fillStyle = "#1d2a27";
    const left = (width * clip.in_s) / clip.seconds,
      right = (width * clip.out_s) / clip.seconds;
    ctx.fillRect(left, 0, Math.max(0, right - left), height);
    ctx.fillStyle = "#4c5d58";
    ctx.fillRect(0, Math.floor(height / 2), width, 1);
    if (wave?.available && wave.peaks.length) {
      const points = wave.peaks,
        d = wave.duration || clip.seconds;
      const count = Math.max(1, Math.floor(width / 2));
      for (let i = 0; i < count; ++i) {
        const start = (((i / count) * clip.seconds) / d) * points.length,
          end = ((((i + 1) / count) * clip.seconds) / d) * points.length;
        if (start >= points.length) break;
        let peak = 0;
        for (
          let j = Math.floor(start);
          j < Math.min(points.length, Math.ceil(end));
          ++j
        )
          peak = Math.max(peak, points[j]);
        const x = (i * width) / count,
          h = Math.max(peak > 0 ? 1 : 0, peak * (height - 8));
        ctx.fillStyle = x >= left && x < right ? "#98bdad" : "#53645e";
        ctx.fillRect(x, (height - h) / 2, Math.max(1, width / count - 0.65), h);
      }
    }
    ctx.fillStyle = "#e99a72";
    [left, right].forEach((x) =>
      ctx.fillRect(Math.min(width - 1, x), 0, 1, height),
    );
    mark(dragging?.time ?? video.currentTime);
  }
  async function fetchWave() {
    clearTimeout(timer);
    retry.hidden = true;
    if (!clip || !root.open || disposed) return;
    const seq = ++serial,
      token = clip.token;
    if (cache.has(token)) wave = cache.get(token);
    else {
      wave = null;
      info.textContent = "正在读取原声…";
      draw();
      if (!pending.has(token)) {
        const req = api(
          "waveform/" +
            encodeURIComponent(project) +
            "/" +
            encodeURIComponent(token),
        );
        pending.set(token, req);
        req.then(
          () => pending.delete(token),
          () => pending.delete(token),
        );
      }
      try {
        const data = await pending.get(token);
        if (seq !== serial || disposed || !root.open) return;
        wave = data;
        if (data.available || data.status === "no_audio") {
          if (cache.size >= 50) cache.delete(cache.keys().next().value);
          cache.set(token, data);
        }
      } catch {
        if (seq !== serial || disposed || !root.open) return;
        wave = null;
      }
    }
    if (!wave?.available) {
      info.textContent =
        wave?.status === "no_audio"
          ? "该素材没有音轨"
          : wave?.status === "busy"
            ? "波形正在排队"
            : "原声波形暂时无法读取";
      retry.hidden = wave?.status === "no_audio";
      if (wave?.status === "busy")
        timer = setTimeout(
          fetchWave,
          Math.max(2, wave.retry_after || 4) * 1000,
        );
    } else {
      info.textContent = wave.peaks.some((x) => x > 0)
        ? "点击定位 · 方向键逐帧微调"
        : "已检测到音轨，采样幅度为零";
    }
    draw();
  }
  function update(current) {
    const old = clip?.token;
    clip = current;
    if (!clip || !clip.seconds) {
      root.hidden = true;
      serial++;
      clearTimeout(timer);
      clip = null;
      wave = null;
      return;
    }
    root.hidden = false;
    title.textContent = clip.label;
    track.setAttribute("aria-valuemax", clip.seconds.toFixed(3));
    if (clip.token !== old) {
      wave = null;
      serial++;
      if (root.open) fetchWave();
    } else draw();
  }
  function point(e) {
    const box = track.getBoundingClientRect();
    return pos(
      Math.round(
        Math.max(
          0,
          Math.min(1, (e.clientX - box.left) / Math.max(1, box.width)),
        ) *
          clip.seconds *
          24,
      ) / 24,
    );
  }
  const tick = () => {
    if (!dragging) mark(video.currentTime);
  };
  const toggle = () => {
    if (root.open) fetchWave();
    else {
      ++serial;
      clearTimeout(timer);
    }
  };
  root.addEventListener("toggle", toggle);
  retry.onclick = fetchWave;
  track.onpointerdown = (e) => {
    if (!clip || e.button !== 0) return;
    e.preventDefault();
    track.focus();
    track.setPointerCapture(e.pointerId);
    dragging = { id: e.pointerId, time: point(e) };
    mark(dragging.time);
  };
  track.onpointermove = (e) => {
    if (dragging?.id === e.pointerId) {
      dragging.time = point(e);
      mark(dragging.time);
    }
  };
  track.onpointerup = (e) => {
    if (dragging?.id !== e.pointerId) return;
    const t = point(e);
    dragging = null;
    seek(t);
    mark(t);
  };
  track.onpointercancel = () => {
    dragging = null;
    tick();
  };
  track.onkeydown = (e) => {
    if (!clip || !["Home", "End", "ArrowLeft", "ArrowRight"].includes(e.key))
      return;
    const jump = e.shiftKey ? 24 : 1;
    const t =
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? clip.seconds
          : (Math.round(video.currentTime * 24) +
              (e.key === "ArrowRight" ? jump : -jump)) /
            24;
    e.preventDefault();
    seek(pos(t));
    mark(t);
  };
  video.addEventListener("timeupdate", tick);
  video.addEventListener("seeked", tick);
  if (window.ResizeObserver) {
    resize = new ResizeObserver(draw);
    resize.observe(track);
  }
  return {
    update,
    close() {
      disposed = true;
      serial++;
      clearTimeout(timer);
      resize?.disconnect();
      root.removeEventListener("toggle", toggle);
      video.removeEventListener("timeupdate", tick);
      video.removeEventListener("seeked", tick);
    },
  };
}
