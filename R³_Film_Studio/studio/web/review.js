// Evidence is fetched per real candidate, when the director opens the panel.
const kinds = {
  visual: "画面",
  audio: "声音",
  speech: "语音",
  audiovisual: "音画",
};
const checks = {
  repair_verification: "对白修复复核",
  visual_event: "画面动作",
  identity_continuity: "人物一致性",
  scene_continuity: "场景连续性",
  visual_quality: "画面质量",
  speech_completeness: "对白完整度",
  dialogue_naturalness: "对白自然度",
  sentence_ending: "句尾表现",
  source_binding: "声源与人物",
  lip_sync: "口型同步",
  sound_event_alignment: "声画事件同步",
  audio_quality: "声音质量",
  unexpected_music: "意外配乐",
  dialogue_fidelity: "台词还原",
  spoken_language: "对白语言",
  unexpected_speech: "意外人声",
};
const states = {
  clear: "清楚",
  observed: "已观察",
  unknown: "无法判定",
  issue: "有问题",
  uncertain: "不确定",
  unverified: "待核实",
  supported: "有依据",
  unsupported: "证据不足",
  not_applicable: "不适用",
  pass: "通过",
  fail: "未通过",
  clean: "无异常",
  concern: "存疑",
};

function note(tag, text, className) {
  const e = document.createElement(tag);
  e.textContent = String(text);
  if (className) e.className = className;
  return e;
}
function group(parent, label, value) {
  const row = document.createElement("div");
  row.className = "ev-row";
  row.append(note("strong", label), note("span", value));
  parent.append(row);
}

function display(target, d) {
  const manifest = document.createElement("div");
  manifest.className = "ev-lines";
  group(
    manifest,
    "生成请求",
    d.route ? d.route.toUpperCase() + " · 已提交" : "没有可核对的模式记录",
  );
  if (d.planned_angles.length) {
    group(
      manifest,
      d.angle_basis === "submitted" ? "已提交的机位安排" : "分镜机位安排",
      d.planned_angles
        .map((x, i) => {
          const frames = Number.isInteger(x.start_frame) && Number.isInteger(x.end_frame)
            ? `（第 ${x.start_frame + 1} 至 ${x.end_frame} 帧）`
            : "";
          return `${i + 1}. ${x.camera || x.action || "机位"}${frames}`;
        })
        .join("  /  "),
    );
  }
  const cuts = d.cut_observation;
  if (cuts) {
    group(
      manifest,
      "成片切换观察",
      cuts.summary || states[cuts.status] || cuts.status || "已有观察",
    );
    cuts.cuts.forEach((cut, index) => {
      const range = cut.time_range;
      let actual = "";
      if (Array.isArray(range) && range.length === 2) {
        actual = `${range[0].toFixed(2)}–${range[1].toFixed(2)} s`;
      } else if (typeof cut.time === "number") {
        actual = `约 ${cut.time.toFixed(2)} s`;
      }
      const planned = typeof cut.planned_time === "number" ? `计划 ${cut.planned_time.toFixed(2)} s` : "";
      const detail = [actual, planned, cut.observation].filter(Boolean).join(" · ");
      if (detail) group(manifest, `切点 ${index + 1}`, detail);
    });
  } else {
    group(manifest, "成片切换观察", "此候选没有单独的切点观察记录");
  }
  if (d.speech) {
    const label = d.speech.source === "separate_audio_verification" ? "原声音轨复检" : "原声盲转写";
    group(manifest, label, d.speech.text || "未识别出文字");
  }
  if (d.selection?.reason) group(manifest, "选片记录", d.selection.reason);
  target.replaceChildren(manifest);
  if (d.review_binding === "mismatch") {
    target.append(note("p", "该评审与当前候选的媒体摘要不符。", "minor"));
    return;
  }
  if (d.checks.length) {
    const h = note(
      "p",
      d.review_binding === "matched"
        ? "评审记录 · 音画摘要已核对"
        : "历史候选评审记录",
      "minor",
    );
    target.append(h);
    d.checks.forEach((c) => {
      const item = document.createElement("details");
      item.className = "script ev-check";
      item.append(
        note(
          "summary",
          (kinds[c.kind] || c.kind) +
            " · " +
            (checks[c.name] || c.name) +
            "　" +
            (states[c.status] || c.status),
        ),
      );
      if (c.time !== null && c.time !== undefined)
        item.append(
          note(
            "p",
            String(c.time) + (typeof c.time === "number" ? " s" : ""),
            "minor",
          ),
        );
      if (c.observation) item.append(note("p", c.observation, "text"));
      target.append(item);
    });
  }
}

export function attachReview(container, projectId, clip, takeNumber, ui) {
  if (!container || !clip || !Number.isInteger(takeNumber) || takeNumber < 1)
    return;
  const details = document.createElement("details");
  details.className = "script evidence-box";
  details.append(
    note("summary", "查看第 " + takeNumber + " 个候选的拍摄与评审记录"),
  );
  const body = document.createElement("div");
  details.append(body);
  container.append(details);
  let loading = false,
    loaded = false;
  details.ontoggle = async () => {
    if (!details.open || loading || loaded) return;
    loading = true;
    body.replaceChildren(note("p", "正在读取候选记录…", "minor"));
    try {
      const parts = [projectId, clip.id, takeNumber].map(encodeURIComponent);
      const result = await ui.api("evidence/" + parts.join("/"));
      if (container.contains(details)) {
        display(body, result);
        loaded = true;
      }
    } catch (e) {
      if (container.contains(details))
        body.replaceChildren(
          note("p", e.message || "读取失败，收起后可重试。", "minor"),
        );
    } finally {
      loading = false;
    }
  };
}
