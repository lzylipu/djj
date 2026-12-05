import { LiquidGlass } from "./liquidglass.js";

// ─────────────────────────────────────────────────────────────────────────────
// DJJ 液态玻璃外壳
//
// 与 btv / tv-apk-sync / sms_forwarding 同一套库（web/js/liquidglass.js）。
// 底是「壁纸 + 视频」两层：
//   · 桌面：视频只在左侧，右侧 248px 悬浮玻璃面板压在壁纸上，
//     所以播放器让出 280px，否则面板采到纯黑 → 灰板。
//   · 手机：视频铺满，只有 PASS / 循环 / 全部 三颗按钮各一颗透镜（没有底板）。
// 壁纸必须是 root 里的真 <img>，CSS 渐变采样出来是透明灰。
// 形态跟 index.html 一致：按窗口宽高判断（不看 UA）。
// ─────────────────────────────────────────────────────────────────────────────

(function () {
  const root = document.getElementById("lgRoot");
  if (!root) return;

  const E = (id) => document.getElementById(id);
  const isMobile = document.body.classList.contains("mobile-mode") ||
    (function () { const w = innerWidth, h = innerHeight; return w <= 820 || (h > w && w < 1000); })();

  // ── 材质参数 ────────────────────────────────────────────────────────────────
  const CFG = {
    // 桌面侧栏：底是亮壁纸（Sequoia 那张 mean 115），压暗要够，白字才立得住
    panel: {
      cornerRadius: 22, blurAmount: 0.10, zRadius: 46, refraction: 4.2, tintStrength: 0.0,
      saturation: 0.06, chromAberration: 0.20, edgeHighlight: 0.46, specular: 0.46,
      brightness: 0.06, shadowOpacity: 0, shadowSpread: 0,
    },
    fav: {
      cornerRadius: 22, blurAmount: 0.20, zRadius: 40, refraction: 3.6, tintStrength: 0.30,
      saturation: 0.02, chromAberration: 0.14, edgeHighlight: 0.44, specular: 0.42,
      brightness: 0.14, shadowOpacity: 0, shadowSpread: 0,
    },
    // 桌面主按钮：叠在玻璃侧栏里，比侧栏亮一档 = 浮起来的一层玻璃芯片
    pbtn: {
      cornerRadius: 14, blurAmount: 0.04, zRadius: 16, refraction: 2.4, tintStrength: 0.0,
      saturation: 0.10, chromAberration: 0.22, edgeHighlight: 0.66, specular: 0.55,
      brightness: 0.16, shadowOpacity: 0, shadowSpread: 0,
    },
    // 手机三颗按钮：压在全屏视频上，模糊重一点才压得住画面
    mbtn: {
      cornerRadius: 10, blurAmount: 0.30, zRadius: 12, refraction: 1.5, tintStrength: 0.10,
      saturation: -0.10, chromAberration: 0.12, edgeHighlight: 0.50, specular: 0.32,
      brightness: -0.32, shadowOpacity: 0, shadowSpread: 0,
    },
  };

  // ── 透镜清单：只给当前形态建，省掉无意义的 GL 画布 ──────────────────────────
  const btnIds = isMobile
    ? ["btnPassM", "btnModeM", "btnSourceM"]
    : ["btnPassPC", "btnModePC", "btnSourcePC"];
  const btnKey = isMobile ? "mbtn" : "pbtn";

  const lenses = [];
  function addLens(key, el) {
    if (!el) return;
    let layer;
    if (key === "panel" || key === "fav") {
      layer = E(key === "panel" ? "lgPanel" : "lgFav");
    } else {
      layer = document.createElement("div");
      layer.className = "lg-layer";
      layer.dataset.lg = key;
      root.appendChild(layer);
    }
    if (!layer) return;
    layer.dataset.config = JSON.stringify(CFG[key]);
    lenses.push({ key, el: layer, target: () => el });
  }

  if (isMobile) {
    addLens("fav", E("favPanel"));
    btnIds.forEach((id) => addLens(btnKey, E(id)));
  } else {
    addLens("panel", document.querySelector(".pc-right-panel"));
    addLens("fav", E("favPanel"));
    btnIds.forEach((id) => addLens(btnKey, E(id)));
  }

  // 抽屉只在打开时显示；面板及其按钮在抽屉打开时会淡出，透镜必须一起撤掉，
  // 否则抽屉里会浮出三颗空玻璃框。
  const panelDim = () => {
    const pn = document.querySelector(".pc-right-panel");
    return !!pn && pn.classList.contains("dim");
  };
  lenses.forEach((L) => {
    if (L.key === "fav") L.when = () => E("favPanel").classList.contains("open");
    else if (L.key === "panel" || L.key === "pbtn") L.when = () => !panelDim();
  });
  if (!lenses.length) return;

  // ── 定位 ────────────────────────────────────────────────────────────────────
  const rectOf = (el, pad) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) return null;
    const p = pad || 0;
    return { x: r.left - p, y: r.top - p, w: r.width + p * 2, h: r.height + p * 2 };
  };

  function place(el, r) {
    if (!el) return;
    if (!r) {
      el.style.opacity = "0";
      return;
    }
    el.style.opacity = "";
    el.style.left = r.x + "px";
    el.style.top = r.y + "px";
    el.style.width = r.w + "px";
    el.style.height = r.h + "px";
  }

  function sync(only) {
    for (const L of lenses) {
      if (only && L !== only) continue;
      if (L.when && !L.when()) {
        place(L.el, null);
        continue;
      }
      place(L.el, rectOf(L.target()));
    }
  }

  const mark = (L) => window.__lg && window.__lg.markChanged(L ? L.el : undefined);

  // 抽屉滑动期间（.32s）每帧跟一次矩形，否则玻璃停在起点
  let trackUntil = 0;
  function track(ms) {
    trackUntil = Math.max(trackUntil, performance.now() + (ms || 400));
    if (!tracking) {
      tracking = true;
      requestAnimationFrame(step);
    }
  }
  let tracking = false;
  function step(ts) {
    sync();
    mark();
    if (ts < trackUntil) requestAnimationFrame(step);
    else tracking = false;
  }

  // ── 压在视频上的那几块：播放时按 20fps 重绘 ────────────────────────────────
  const video = isMobile ? E("playerM") : E("playerPC");
  const overVideo = lenses.filter((L) => L.key === "mbtn");
  let raf = 0, last = 0;
  const FPS = 20;
  function tick(ts) {
    raf = requestAnimationFrame(tick);
    if (!overVideo.length || !video || video.paused || video.readyState < 2) return;
    if (ts - last < 1000 / FPS) return;
    last = ts;
    sync();
    for (const L of overVideo) mark(L);
  }

  async function init() {
    if (!LiquidGlass) return;
    sync(); // 必须先定位再 init，否则库按 0 尺寸建画布
    window.__lg = new LiquidGlass({ root, glassElements: lenses.map((L) => L.el) });
    await window.__lg._start();
    sync();
    mark();
    requestAnimationFrame(() => { sync(); mark(); });
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(tick);
    window.__ltReady = true;
  }

  window.addEventListener("resize", () => { sync(); mark(); });
  window.addEventListener("orientationchange", () => setTimeout(() => { sync(); mark(); }, 180));
  window.addEventListener("load", () => { sync(); mark(); });

  const fav = E("favPanel");
  if (fav) {
    const obs = new MutationObserver(() => track(420));
    obs.observe(fav, { attributes: true, attributeFilter: ["class"] });
  }
  video && video.addEventListener("play", () => { sync(); mark(); });

  if (document.readyState === "complete") init();
  else window.addEventListener("load", init);
})();
