// Safari and embedded macOS WebKit open concurrent speculative ranges on long films.
export function playbackRoute(agent = navigator.userAgent) {
  const apple =
    /AppleWebKit\//.test(agent) && /Macintosh|iPhone|iPad|iPod/.test(agent);
  const other =
    /Chrome\/|Chromium\/|CriOS\/|Edg(?:e|A|iOS)?\/|OPR\/|Firefox\/|FxiOS\/|Android/.test(
      agent,
    );
  return apple && !other ? "play" : "media";
}

export function videoURL(token, agent = navigator.userAgent) {
  return token
    ? "api/" + playbackRoute(agent) + "/" + encodeURIComponent(token)
    : "";
}

// Optional PCM companion for catalog video files whose selected viewing proxy has no audio.
// This controller leaves source URLs and transport controls with the caller.
function browserAudio(video) {
  if (video.readyState < 2) return null;
  if (typeof video.audioTracks?.length === "number")
    return video.audioTracks.length > 0;
  if (typeof video.mozHasAudio === "boolean") return video.mozHasAudio;
  if (video.webkitAudioDecodedByteCount > 0) return true;
  const capture = video.captureStream || video.mozCaptureStream;
  if (capture) {
    try {
      const stream = capture.call(video);
      const answer = stream.getVideoTracks().length
        ? stream.getAudioTracks().length > 0
        : null;
      stream.getTracks().forEach((t) => t.stop());
      return answer;
    } catch {}
  }
  return null;
}

export function bindPlayer(video, audioUrl, options = {}) {
  if (!video || !audioUrl || options.hasAudio === true) return () => {};
  let audio = null,
    disposed = false,
    waiting = false,
    callback = 0,
    pendingSeek = false;
  const handlers = [];
  function listen(node, event, fn) {
    node.addEventListener(event, fn);
    handlers.push([node, event, fn]);
  }
  function align(force = false) {
    if (!audio || !Number.isFinite(video.currentTime)) return;
    const t = video.currentTime;
    if (audio.readyState < 1) {
      pendingSeek = true;
      return;
    }
    const target = Number.isFinite(audio.duration)
      ? Math.min(audio.duration, t)
      : t;
    if (Math.abs(audio.currentTime - target) > (force ? 0.012 : 1 / 24)) {
      try {
        audio.currentTime = target;
        pendingSeek = false;
      } catch {
        pendingSeek = true;
      }
    }
  }
  function volume() {
    if (audio) {
      audio.muted = video.muted;
      audio.volume = video.volume;
    }
  }
  function speed() {
    if (audio) {
      audio.playbackRate = video.playbackRate;
      audio.defaultPlaybackRate = video.defaultPlaybackRate;
    }
  }
  function tick() {
    callback = 0;
    if (
      disposed ||
      !audio ||
      video.paused ||
      video.ended ||
      waiting ||
      video.seeking
    )
      return;
    align();
    if (video.requestVideoFrameCallback)
      callback = video.requestVideoFrameCallback(tick);
  }
  function startFrames() {
    if (!callback && video.requestVideoFrameCallback)
      callback = video.requestVideoFrameCallback(tick);
  }
  function stop() {
    waiting = true;
    if (callback && video.cancelVideoFrameCallback)
      video.cancelVideoFrameCallback(callback);
    callback = 0;
    audio?.pause();
  }
  function start() {
    if (
      disposed ||
      !audio ||
      video.paused ||
      video.ended ||
      video.seeking ||
      waiting
    )
      return;
    align(true);
    volume();
    speed();
    if (audio.paused) {
      Promise.resolve(audio.play()).catch((err) => {
        if (
          !disposed &&
          !video.paused &&
          !waiting &&
          err?.name !== "AbortError"
        ) {
          video.pause();
          options.onError?.("独立音轨暂时无法播放，请再点一次播放。");
        }
      });
    }
    startFrames();
  }
  function check() {
    if (disposed || audio) return;
    if (options.hasAudio !== false && browserAudio(video) !== false) return;
    audio = new Audio();
    audio.preload = "metadata";
    audio.muted = video.muted;
    audio.volume = video.volume;
    listen(audio, "loadedmetadata", () => {
      if (pendingSeek) align(true);
      start();
    });
    listen(audio, "canplay", start);
    listen(audio, "error", () => {
      if (!disposed) {
        video.pause();
        options.onError?.("这段素材的独立音轨无法读取。");
      }
    });
    audio.src = audioUrl;
    audio.load();
    if (!video.paused) {
      waiting = false;
      start();
    }
  }
  listen(video, "loadeddata", check);
  listen(video, "playing", () => {
    check();
    waiting = false;
    start();
  });
  listen(video, "play", () => {
    check();
    waiting = false;
    start();
  });
  listen(video, "waiting", stop);
  listen(video, "pause", stop);
  listen(video, "ended", stop);
  listen(video, "seeking", () => {
    stop();
    align(true);
  });
  listen(video, "seeked", () => {
    waiting = video.readyState < 3;
    align(true);
    start();
  });
  listen(video, "timeupdate", () => {
    if (!video.seeking && !waiting) align();
  });
  listen(video, "volumechange", volume);
  listen(video, "ratechange", speed);
  check();
  return () => {
    disposed = true;
    stop();
    handlers.forEach(([node, event, fn]) =>
      node.removeEventListener(event, fn),
    );
    if (audio) {
      audio.removeAttribute("src");
      audio.load();
      audio = null;
    }
  };
}
