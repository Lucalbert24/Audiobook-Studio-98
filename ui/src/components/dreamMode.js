/**
 * Secret 6 — Dream Mode (Layered Nano Banana 3 Raster Scenes)
 * Optional contemplative visualization during long conversions.
 * - Renders locally bundled Nano Banana 3 panoramic raster scenes with subtle parallax
 *   and progress-driven atmospheric horizon light evolution (strictly from backend progress).
 * - Suspends animation immediately when hidden or when decorative animations are disabled.
 * - Runs 100% locally on the Mac; zero remote GPU usage.
 */

import { GENERATED_ASSETS } from '../assets/artwork.js';

export const DREAM_SCENES = [
  { id: 'ocean', name: 'Digital Ocean at Sunset', asset: GENERATED_ASSETS.dreamOcean },
  { id: 'disc-grid', name: 'Floating Iridescent Compact Disc', asset: GENERATED_ASSETS.dreamDisc },
  { id: 'mall', name: 'Abandoned Luxury Shopping Mall', asset: GENERATED_ASSETS.dreamMall },
  { id: 'coastline', name: 'Artificial Tropical Coastline', asset: GENERATED_ASSETS.dreamCoastline },
  { id: 'statue', name: 'Classical Marble Sculpture Among Clouds', asset: GENERATED_ASSETS.dreamStatue },
];

const imageCache = new Map();

function getSceneImage(sceneId, onLoad) {
  const entry = DREAM_SCENES.find((s) => s.id === sceneId) || DREAM_SCENES[0];
  let img = imageCache.get(entry.id);
  if (!img) {
    img = new Image();
    img.src = entry.asset;
    imageCache.set(entry.id, img);
  }
  if (!img.complete) {
    img.addEventListener('load', onLoad, { once: true });
  }
  return img;
}

export class DreamModeRenderer {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.scene = 'ocean';
    this.progress = 0;
    this.running = false;
    this.reduceMotion = false;
    this.rafId = null;
    this.t = 0;
  }

  setScene(sceneId) {
    this.scene = sceneId;
    this.drawFrame();
  }

  setProgress(pct) {
    this.progress = Math.max(0, Math.min(100, Number(pct) || 0));
    if (!this.running || this.reduceMotion) this.drawFrame();
  }

  setReduceMotion(flag) {
    this.reduceMotion = Boolean(flag);
    if (this.reduceMotion) {
      this.stopLoop();
      this.drawFrame();
    } else if (this.running) {
      this.startLoop();
    }
  }

  start() {
    this.running = true;
    this.drawFrame();
    if (!this.reduceMotion) this.startLoop();
  }

  stop() {
    this.running = false;
    this.stopLoop();
  }

  startLoop() {
    if (this.rafId) return;
    const tick = () => {
      if (!this.running || document.hidden || this.reduceMotion) {
        this.rafId = null;
        return;
      }
      this.t += 0.012;
      this.drawFrame();
      this.rafId = requestAnimationFrame(tick);
    };
    this.rafId = requestAnimationFrame(tick);
  }

  stopLoop() {
    if (this.rafId) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  drawFrame() {
    const ctx = this.ctx;
    const w = this.canvas.width;
    const h = this.canvas.height;
    const p = this.progress / 100;

    ctx.clearRect(0, 0, w, h);

    // Subtle twilight fallback gradient while image decodes
    const fallback = ctx.createLinearGradient(0, 0, 0, h);
    fallback.addColorStop(0, '#36295c');
    fallback.addColorStop(0.6, '#b88cc9');
    fallback.addColorStop(1, '#26384c');
    ctx.fillStyle = fallback;
    ctx.fillRect(0, 0, w, h);

    // Draw layered Nano Banana 3 raster background with gentle breathing parallax
    const img = getSceneImage(this.scene, () => this.drawFrame());
    if (img && img.complete && img.naturalWidth > 0) {
      const overshoot = 18;
      const driftX = this.reduceMotion ? 0 : Math.sin(this.t * 0.65) * 8;
      const driftY = this.reduceMotion ? 0 : Math.cos(this.t * 0.45) * 3;
      const scale = Math.max((w + overshoot * 2) / img.naturalWidth, (h + overshoot * 2) / img.naturalHeight);
      const dw = img.naturalWidth * scale;
      const dh = img.naturalHeight * scale;
      const dx = (w - dw) / 2 + driftX;
      const dy = (h - dh) / 2 + driftY;
      ctx.drawImage(img, dx, dy, dw, dh);
    }

    // Progress-driven atmospheric twilight glow wash (strictly tied to backend progress)
    const wash = ctx.createRadialGradient(
      w * (0.25 + p * 0.5),
      h * 0.42,
      10,
      w * (0.25 + p * 0.5),
      h * 0.42,
      w * 0.48
    );
    wash.addColorStop(0, `rgba(255, 232, 244, ${0.06 + p * 0.14})`);
    wash.addColorStop(1, 'rgba(20, 16, 40, 0.12)');
    ctx.fillStyle = wash;
    ctx.fillRect(0, 0, w, h);

    // Minimalist HUD bar + crisp backend progress hairline
    ctx.fillStyle = 'rgba(18, 14, 34, 0.56)';
    ctx.fillRect(0, h - 26, w, 26);

    ctx.fillStyle = 'rgba(255, 255, 255, 0.22)';
    ctx.fillRect(0, h - 26, w, 2);
    const barGrad = ctx.createLinearGradient(0, 0, w, 0);
    barGrad.addColorStop(0, '#f7c8e0');
    barGrad.addColorStop(0.5, '#9ad7d9');
    barGrad.addColorStop(1, '#d5b8f5');
    ctx.fillStyle = barGrad;
    ctx.fillRect(0, h - 26, w * p, 2);

    ctx.fillStyle = 'rgba(255,255,255,0.92)';
    ctx.font = '10.5px Courier New, monospace';
    ctx.fillText(`DREAM MODE • ${Math.round(this.progress)}% BACKEND PROGRESS`, 12, h - 9);
    ctx.textAlign = 'right';
    ctx.fillText('LOCAL RENDER • ZERO REMOTE GPU', w - 12, h - 9);
    ctx.textAlign = 'left';
  }
}
