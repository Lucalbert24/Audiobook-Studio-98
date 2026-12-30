/**
 * Continuous Adaptive Window Layout Engine for Audiobook Studio 98.
 *
 * Computes smooth, clamped Win98 main application window geometry and
 * genuine responsive CSS custom properties from the live WKWebView /
 * browser viewport dimensions — without CSS transform: scale() or zoom.
 */

export const TASKBAR_HEIGHT = 30;
export const ICON_RAIL_BREAKPOINT = 1020;
export const ICON_RAIL_SAFE_LEFT = 214;
export const COMPACT_SAFE_X = 16;
export const SAFE_RIGHT = 24;
export const SAFE_TOP = 10;
export const SAFE_BOTTOM = 12;

export const MIN_WINDOW_WIDTH = 560;
export const MAX_WINDOW_WIDTH = 1240;
export const MIN_WINDOW_HEIGHT = 500;
export const MAX_WINDOW_HEIGHT = 1080;

const WIDTH_ANCHORS = [
  [820, 640],
  [1024, 700],
  [1280, 780],
  [1440, 880],
  [1920, 1050],
  [2560, 1200],
];

const HEIGHT_ANCHORS = [
  [640, 576],
  [768, 680],
  [800, 720],
  [900, 790],
  [1080, 920],
  [1440, 1050],
];

export function clamp(value, min, max) {
  if (max < min) return min;
  return Math.min(Math.max(value, min), max);
}

/**
 * Piecewise-linear interpolation with linear extrapolation clamped by caller.
 */
export function interpolateAnchors(value, anchors) {
  if (value <= anchors[0][0]) {
    const [x0, y0] = anchors[0];
    const [x1, y1] = anchors[1];
    const slope = (y1 - y0) / (x1 - x0);
    return y0 + (value - x0) * slope;
  }
  const last = anchors.length - 1;
  if (value >= anchors[last][0]) {
    const [x0, y0] = anchors[last - 1];
    const [x1, y1] = anchors[last];
    const slope = (y1 - y0) / (x1 - x0);
    return y1 + (value - x1) * slope;
  }
  for (let i = 0; i < last; i += 1) {
    const [x0, y0] = anchors[i];
    const [x1, y1] = anchors[i + 1];
    if (value >= x0 && value <= x1) {
      const t = (value - x0) / (x1 - x0);
      return y0 + (y1 - y0) * t;
    }
  }
  return anchors[last][1];
}

/**
 * Compute adaptive normal/maximized window bounds & responsive density factor.
 *
 * @param {number} viewportWidth
 * @param {number} viewportHeight
 * @param {{ mode?: 'normal'|'maximized'|'minimized', dragOffset?: { dx: number, dy: number } | null }} [opts]
 */
export function computeAdaptiveWindowLayout(viewportWidth, viewportHeight, opts = {}) {
  const vw = Math.max(320, Math.round(Number(viewportWidth) || 1280));
  const vh = Math.max(320, Math.round(Number(viewportHeight) || 800));
  const mode = opts.mode || 'normal';
  const dragOffset = opts.dragOffset || null;

  const railVisible = vw > ICON_RAIL_BREAKPOINT;
  const leftSafe = railVisible ? ICON_RAIL_SAFE_LEFT : COMPACT_SAFE_X;
  const rightSafe = railVisible ? SAFE_RIGHT : COMPACT_SAFE_X;
  const workHeight = Math.max(240, vh - TASKBAR_HEIGHT);

  const availWidth = Math.max(280, vw - leftSafe - rightSafe);
  const availHeight = Math.max(220, workHeight - SAFE_TOP - SAFE_BOTTOM);

  let width;
  let height;
  let left;
  let top;

  if (mode === 'maximized') {
    const maxPadX = 8;
    const maxPadTop = 6;
    const maxPadBottom = 6;
    width = Math.max(280, vw - maxPadX * 2);
    height = Math.max(220, workHeight - maxPadTop - maxPadBottom);
    left = maxPadX;
    top = maxPadTop;
  } else {
    const rawW = interpolateAnchors(vw, WIDTH_ANCHORS);
    const rawH = interpolateAnchors(vh, HEIGHT_ANCHORS);

    width = Math.round(clamp(rawW, Math.min(MIN_WINDOW_WIDTH, availWidth), Math.min(MAX_WINDOW_WIDTH, availWidth)));
    height = Math.round(clamp(rawH, Math.min(MIN_WINDOW_HEIGHT, availHeight), Math.min(MAX_WINDOW_HEIGHT, availHeight)));

    // Prefer true horizontal centering when clear of the left desktop icon rail;
    // otherwise nestle gracefully inside the safe desktop region.
    const trueCenterLeft = Math.round((vw - width) / 2);
    const slackX = Math.max(0, availWidth - width);
    const minClearLeft = leftSafe + Math.min(20, Math.floor(slackX / 2));
    const maxClearLeft = Math.max(leftSafe, vw - rightSafe - width);
    const baseLeft = Math.round(clamp(trueCenterLeft, minClearLeft, maxClearLeft));

    const trueCenterTop = Math.round((workHeight - height) / 2);
    const maxClearTop = Math.max(SAFE_TOP, workHeight - SAFE_BOTTOM - height);
    const baseTop = Math.round(clamp(trueCenterTop, SAFE_TOP, maxClearTop));

    if (dragOffset && Number.isFinite(dragOffset.dx) && Number.isFinite(dragOffset.dy)) {
      const dragMinX = 8;
      const dragMaxX = Math.max(dragMinX, vw - width - 8);
      const dragMinY = 4;
      const dragMaxY = Math.max(dragMinY, workHeight - height - 4);
      left = Math.round(clamp(baseLeft + dragOffset.dx, dragMinX, dragMaxX));
      top = Math.round(clamp(baseTop + dragOffset.dy, dragMinY, dragMaxY));
    } else {
      left = baseLeft;
      top = baseTop;
    }
  }

  // Smooth continuous density factor in [0, 1] from 700px (compact) to 1200px (large).
  const widthDensity = clamp((width - 700) / 500, 0, 1);
  const heightDensity = clamp((height - 680) / 370, 0, 1);
  const density = Number((widthDensity * 0.65 + heightDensity * 0.35).toFixed(4));

  return {
    viewportWidth: vw,
    viewportHeight: vh,
    workHeight,
    railVisible,
    mode,
    width,
    height,
    left,
    top,
    density,
  };
}

/**
 * Apply computed adaptive window geometry and responsive CSS variables to the DOM.
 */
export function applyAdaptiveWindowLayout(rootEl, mainWindowEl, layout) {
  if (!rootEl || !layout) return;
  const setVar = (el, name, val) => el.style.setProperty(name, String(val));

  setVar(rootEl, '--app-win-width', `${layout.width}px`);
  setVar(rootEl, '--app-win-height', `${layout.height}px`);
  setVar(rootEl, '--app-win-left', `${layout.left}px`);
  setVar(rootEl, '--app-win-top', `${layout.top}px`);
  setVar(rootEl, '--ui-density', layout.density);
  setVar(rootEl, '--app-font-base', `${(12 + layout.density * 1.25).toFixed(2)}px`);
  setVar(rootEl, '--hero-height', `${Math.round(114 + layout.density * 42)}px`);
  setVar(rootEl, '--book-cover-w', `${Math.round(90 + layout.density * 18)}px`);
  setVar(rootEl, '--book-cover-h', `${Math.round(110 + layout.density * 22)}px`);

  if (mainWindowEl) {
    mainWindowEl.classList.toggle('is-maximized', layout.mode === 'maximized');
    mainWindowEl.classList.toggle('is-minimized', layout.mode === 'minimized');
    mainWindowEl.setAttribute('aria-hidden', layout.mode === 'minimized' ? 'true' : 'false');
  }
}
