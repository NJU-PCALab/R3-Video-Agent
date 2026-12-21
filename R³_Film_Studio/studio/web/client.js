// Retry only safe reads when a tunnel reconnects or a serving process rolls over.
export async function studioRequest(path, body, connected) {
  const reading = body === undefined,
    controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 35000);
  const delays = [300, 900];
  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  try {
    for (let attempt = 0; ; attempt++) {
      let response;
      try {
        response = await fetch("api/" + path, {
          method: reading ? "GET" : "POST",
          cache: "no-store",
          signal: controller.signal,
          headers: reading
            ? {}
            : { "Content-Type": "application/json", "X-Studio-Request": "1" },
          body: reading ? null : JSON.stringify(body),
        });
      } catch (error) {
        if (
          reading &&
          attempt < delays.length &&
          error instanceof TypeError &&
          !controller.signal.aborted &&
          globalThis.navigator?.onLine !== false
        ) {
          await pause(delays[attempt]);
          continue;
        }
        throw error;
      }
      if (
        reading &&
        attempt < delays.length &&
        [502, 503, 504].includes(response.status)
      ) {
        await response.body?.cancel();
        await pause(delays[attempt]);
        continue;
      }
      connected(true);
      let json;
      try {
        json = await response.json();
      } catch (error) {
        // A connection can close after the response headers and before the JSON body finishes.
        if (
          reading &&
          attempt < delays.length &&
          error instanceof TypeError &&
          !controller.signal.aborted
        ) {
          await pause(delays[attempt]);
          continue;
        }
        if (!response.ok) {
          const fail = new Error(
            "服务暂时无法完成请求 (" + response.status + ")",
          );
          fail.status = response.status;
          throw fail;
        }
        throw error;
      }
      if (!response.ok) {
        const error = new Error(json.error || "服务暂不可用");
        error.status = response.status;
        throw error;
      }
      return json;
    }
  } catch (error) {
    if (error instanceof TypeError || error.name === "AbortError")
      connected(false);
    throw error;
  } finally {
    clearTimeout(timer);
  }
}
