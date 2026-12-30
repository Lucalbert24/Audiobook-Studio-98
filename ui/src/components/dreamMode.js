/**
 * Secret 6 — Dream Mode (Layered Nano Banana 3 Raster Scenes)
 * Optional contemplative visualization during long conversions.
 * - Renders locally bundled Nano Banana 3 panoramic raster scenes with subtle parallax
 *   and progress-driven atmospheric horizon light evolution (strictly from backend progress).
 * - Suspends animation immediately when hidden or when decorative animations are disabled.
 * - Runs 100% locally on the MacBook; zero remote GPU usage.
 */

import { GENERATED_ASSETS } from '../assets/artwork.js';

export const DREAM_SCENES = [
  { id: 'dream-02-floating-sculptures', name: 'Floating Sculptures Among Clouds', asset: GENERATED_ASSETS.dream02FloatingSculptures },
  { id: 'dream-03-audio-showroom', name: 'Twilight Audio Showroom', asset: GENERATED_ASSETS.dream03AudioShowroom },
  { id: 'dream-04-impossible-marble', name: 'Impossible Marble Colonnade', asset: GENERATED_ASSETS.dream04ImpossibleMarble },
  { id: 'dream-06-digital-aquarium', name: 'Digital Aquarium (1998)', asset: GENERATED_ASSETS.dream06DigitalAquarium },
  { id: 'dream-07-pastel-desert', name: 'Pastel Desert Horizon', asset: GENERATED_ASSETS.dream07PastelDesert },
  { id: 'dream-09-cg-paradise', name: 'CG Paradise Lagoon', asset: GENERATED_ASSETS.dream09CgParadise },
  { id: 'dream-10-sculpture-garden', name: 'Surreal Sculpture Garden', asset: GENERATED_ASSETS.dream10SculptureGarden },
  { id: 'dream-11-crystalline-islands', name: 'Crystalline Floating Islands', asset: GENERATED_ASSETS.dream11CrystallineIslands },
  { id: 'dream-12-cg-mountains', name: 'Retro CG Pastel Mountains', asset: GENERATED_ASSETS.dream12CgMountains },
  { id: 'dream-13-abandoned-exhibition', name: 'Abandoned Multimedia Exhibition', asset: GENERATED_ASSETS.dream13AbandonedExhibition },
  { id: 'dream-15-vintage-3d-world', name: 'Vintage 3D Raytraced World', asset: GENERATED_ASSETS.dream15Vintage3dWorld },
  { id: 'dream-16-experimental-audiovisual', name: 'Experimental Audiovisual Pavilion', asset: GENERATED_ASSETS.dream16ExperimentalAudiovisual },
  { id: 'dream-21-japanese-coast-mist', name: 'Japanese Coast in Morning Mist', asset: GENERATED_ASSETS.dream21JapaneseCoastMist },
  { id: 'dream-28-crystalline-atoll', name: 'Crystalline Sunset Atoll', asset: GENERATED_ASSETS.dream28CrystallineAtoll },
  { id: 'dream-29-bonus-sound-chamber', name: 'Acoustic Sound Chamber', asset: GENERATED_ASSETS.dream29BonusSoundChamber },
  { id: 'dream-31-bonus-sgi-observatory', name: 'SGI Twilight Observatory', asset: GENERATED_ASSETS.dream31BonusSgiObservatory },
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
    this.scene = DREAM_SCENES[0].id;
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
