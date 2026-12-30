// Classic worker so the bundled WASM loader can use importScripts.
(async () => {
  const face = location.search === "?face";
  const { PoseLandmarker, FaceLandmarker } = await import("./vision/vision_bundle.mjs");
  const detector = await (face ? FaceLandmarker : PoseLandmarker).createFromOptions({
    wasmLoaderPath: "/vision/vision_wasm_internal.js",
    wasmBinaryPath: "/vision/vision_wasm_internal.wasm"
  }, {
    baseOptions: { modelAssetPath: face ? "/vision/face_landmarker.task" : "/vision/pose_landmarker_lite.task", delegate: "CPU" },
    runningMode: "VIDEO", ...(face && { numFaces: 3 })
  });
  onmessage = ({ data: { image, time } }) => {
    try {
      const start = performance.now();
      const result = detector.detectForVideo(image, time);
      postMessage({ points: face ? result.faceLandmarks : result.landmarks[0] || [], time, cost: performance.now() - start });
    } finally { image.close(); }
  };
  postMessage("ready");
})().catch(error => { console.warn(error.message); postMessage("failed"); });
