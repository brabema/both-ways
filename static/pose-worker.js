// Classic worker so the bundled WASM loader can use importScripts.
(async () => {
  const { PoseLandmarker } = await import("./vision/vision_bundle.mjs");
  const pose = await PoseLandmarker.createFromOptions({
    wasmLoaderPath: "/vision/vision_wasm_internal.js",
    wasmBinaryPath: "/vision/vision_wasm_internal.wasm"
  }, {
    baseOptions: { modelAssetPath: "/vision/pose_landmarker_lite.task", delegate: "CPU" },
    runningMode: "VIDEO"
  });
  onmessage = ({ data: { image, time } }) => {
    try {
      const start = performance.now();
      const result = pose.detectForVideo(image, time);
      postMessage({ points: result.landmarks[0] || [], time, cost: performance.now() - start });
    } finally { image.close(); }
  };
  postMessage("ready");
})().catch(error => { console.warn(error.message); postMessage("failed"); });
