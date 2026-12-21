// Use only registered, selected media. Preserve repeated source clips and per-occurrence trims.
export function sourceCut(shot, rate = 24) {
  const { source_seconds, in_s, out_s } = shot;
  if (
    !Number.isFinite(source_seconds) ||
    !Number.isFinite(in_s) ||
    !Number.isFinite(out_s) ||
    in_s < 0 ||
    out_s <= in_s ||
    out_s > source_seconds + 1 / rate
  )
    return { in_s: 0, out_s: null };
  const first = Math.max(0, Math.round(in_s * rate));
  const last = Math.min(
    Math.round(source_seconds * rate),
    Math.round(out_s * rate),
  );
  return last > first
    ? { in_s: first / rate, out_s: last / rate }
    : { in_s: 0, out_s: null };
}
export function roughCut(film, rate = 24) {
  const clips = [];
  for (const shot of film.shots || []) {
    if (!shot.selected || !shot.video) continue;
    clips.push({
      clip_id: shot.id,
      media_id: shot.video,
      audio_id: shot.audio || null,
      ...sourceCut(shot, rate),
    });
  }
  if (clips.length) return clips;
  const whole =
    film.final ||
    film.preview ||
    (film.versions || []).find((v) => v.default)?.video;
  if (!whole) return [];
  return [
    {
      clip_id: film.final === whole ? "film" : "edition-" + whole,
      media_id: whole,
      audio_id: null,
      in_s: 0,
      out_s: null,
    },
  ];
}
