/**
 * Secret 3 — Physical Media Generator (Refined Art-Directed Pass)
 * Locally renders collectible 1998 physical media artwork for completed audiobooks:
 * - CD-ROM Jewel Case (with acrylic glare, hinged clips, horizon grid, barcode & LA edition stamp)
 * - Compact Disc (with concentric micro-grooves, inner clamp ring, radial prism bands)
 * - Cassette Tape (Type II CrO2 with graduated tape window, spool thickness, screws & side A badge)
 * - MiniDisc (74 Min MD with brushed-aluminum shutter texture & insertion indicator)
 * Exports high-resolution PNG locally. Never modifies audio files.
 */

import { formatDuration } from '../api/backendAdapter.js';
import { GENERATED_ASSETS } from '../assets/artwork.js';

export const MEDIA_FORMATS = [
  { id: 'jewel-case', name: 'CD-ROM Jewel Case' },
  { id: 'compact-disc', name: 'Compact Disc' },
  { id: 'cassette', name: 'Cassette Tape (Type II CrO2)' },
  { id: 'minidisc', name: 'MiniDisc (74 Min MD)' },
];

export const MEDIA_EDITIONS = {
  'jewel-case': [
    { id: 'jewel-01-retro-cgi-v2', name: 'Edition I — Retro CGI (1998)', asset: GENERATED_ASSETS.mediaJewel01 },
    { id: 'jewel-02-city-pop-v2', name: 'Edition II — Tokyo City Pop', asset: GENERATED_ASSETS.mediaJewel02 },
    { id: 'jewel-03-hifi-studio-v2', name: 'Edition III — Japanese Hi-Fi Studio', asset: GENERATED_ASSETS.mediaJewel03 },
    { id: 'classic-procedural', name: 'Classic Procedural Studio Render', asset: null },
  ],
  'compact-disc': [
    { id: 'cd-01-translucent-v2', name: 'Edition I — Translucent Y2K Acrylic', asset: GENERATED_ASSETS.mediaCd01 },
    { id: 'cd-03-retro-cgi-v2', name: 'Edition II — Retro CGI Chrome', asset: GENERATED_ASSETS.mediaCd03 },
    { id: 'classic-procedural', name: 'Classic Procedural Studio Render', asset: null },
  ],
  cassette: [
    { id: 'cassette-01-hifi-studio-v2', name: 'Edition I — Hi-Fi Studio Type II', asset: GENERATED_ASSETS.mediaCassette01 },
    { id: 'cassette-02-translucent-v2', name: 'Edition II — Translucent Shell', asset: GENERATED_ASSETS.mediaCassette02 },
    { id: 'cassette-03-analog-v2', name: 'Edition III — Analog 35mm', asset: GENERATED_ASSETS.mediaCassette03 },
    { id: 'classic-procedural', name: 'Classic Procedural Studio Render', asset: null },
  ],
  minidisc: [
    { id: 'md-01-translucent-v2', name: 'Edition I — Translucent 74 Min MD', asset: GENERATED_ASSETS.mediaMd01 },
    { id: 'md-02-hifi-studio-v2', name: 'Edition II — Hi-Fi Studio MD', asset: GENERATED_ASSETS.mediaMd02 },
    { id: 'classic-procedural', name: 'Classic Procedural Studio Render', asset: null },
  ],
};

export const MEDIA_FORMAT_LAYOUTS = {
  'jewel-case': { width: 680, height: 420, orientation: 'square', artBox: { x: 24, y: 20, w: 356, h: 356 } },
  'compact-disc': { width: 680, height: 420, orientation: 'square', artBox: { x: 24, y: 20, w: 356, h: 356 } },
  minidisc: { width: 680, height: 420, orientation: 'square', artBox: { x: 24, y: 20, w: 356, h: 356 } },
  cassette: { width: 680, height: 476, orientation: 'horizontal', artBox: { x: 60, y: 18, w: 560, h: 315 } },
};

export function getMediaCanvasDimensions(formatId) {
  return MEDIA_FORMAT_LAYOUTS[formatId] || MEDIA_FORMAT_LAYOUTS['jewel-case'];
}

export function getMediaEditions(formatId) {
  return MEDIA_EDITIONS[formatId] || MEDIA_EDITIONS['jewel-case'];
}

// Lightweight in-memory decoded image cache (populated only when Physical Media is used)
const decodedArtworkCache = new Map();

export function preloadMediaArtwork(assetUrl) {
  if (!assetUrl) return Promise.resolve(null);
  const existing = decodedArtworkCache.get(assetUrl);
  if (existing) {
    return existing.ready ? Promise.resolve(existing.img) : existing.promise;
  }
  if (typeof Image === 'undefined') {
    return Promise.resolve(null);
  }
  const img = new Image();
  img.decoding = 'async';
  const entry = { img, ready: false, promise: null };
  entry.promise = new Promise((resolve) => {
    const finish = () => {
      entry.ready = img.complete && img.naturalWidth > 0;
      resolve(entry.ready ? img : null);
    };
    img.addEventListener(
      'load',
      () => {
        if (typeof img.decode === 'function') {
          img.decode().then(finish, finish);
        } else {
          finish();
        }
      },
      { once: true }
    );
    img.addEventListener(
      'error',
      () => {
        entry.ready = false;
        resolve(null);
      },
      { once: true }
    );
    img.src = assetUrl;
    if (img.complete && img.naturalWidth > 0) {
      if (typeof img.decode === 'function') {
        img.decode().then(finish, finish);
      } else {
        finish();
      }
    }
  });
  decodedArtworkCache.set(assetUrl, entry);
  return entry.promise;
}

export function preloadFormatEditions(formatId) {
  const editions = getMediaEditions(formatId);
  return Promise.all(editions.filter((e) => e.asset).map((e) => preloadMediaArtwork(e.asset)));
}

export function getDecodedMediaImage(assetUrl) {
  if (!assetUrl) return null;
  const entry = decodedArtworkCache.get(assetUrl);
  return entry && entry.ready ? entry.img : null;
}

function wrapCanvasText(ctx, text, maxWidth, maxLines) {
  const words = String(text || 'Untitled').trim().split(/\s+/);
  const lines = [];
  let cur = '';
  for (const word of words) {
    const test = cur ? `${cur} ${word}` : word;
    if (ctx.measureText(test).width > maxWidth && cur) {
      lines.push(cur);
      cur = word;
      if (lines.length === maxLines) break;
    } else {
      cur = test;
    }
  }
  if (cur && lines.length < maxLines) lines.push(cur);
  // Ellipsize final line if text overflowed maxLines or single long token exceeds maxWidth
  const overflowed = words.join(' ').length > lines.join(' ').length;
  if (lines.length > 0) {
    let last = lines[lines.length - 1];
    if (overflowed || ctx.measureText(last).width > maxWidth) {
      while (last.length > 1 && ctx.measureText(`${last}…`).width > maxWidth) {
        last = last.slice(0, -1);
      }
      lines[lines.length - 1] = `${last.trimEnd()}…`;
    }
  }
  return lines;
}

function drawStudioBackdrop(ctx, w, h) {
  const bg = ctx.createLinearGradient(0, 0, w, h);
  bg.addColorStop(0, '#201b30');
  bg.addColorStop(0.5, '#3b3157');
  bg.addColorStop(1, '#223e4a');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  ctx.strokeStyle = 'rgba(154, 215, 217, 0.12)';
  ctx.lineWidth = 1;
  for (let x = 0; x < w; x += 28) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }
  for (let y = 0; y < h; y += 28) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
    ctx.stroke();
  }

  const spot = ctx.createRadialGradient(w * 0.5, h * 0.45, 20, w * 0.5, h * 0.45, w * 0.48);
  spot.addColorStop(0, 'rgba(255, 232, 246, 0.14)');
  spot.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = spot;
  ctx.fillRect(0, 0, w, h);
}

function drawFooterStamp(ctx, w, h, durationLabel) {
  ctx.fillStyle = 'rgba(255,255,255,0.72)';
  ctx.font = '10px Courier New, monospace';
  ctx.textAlign = 'left';
  ctx.fillText(
    `AUDIOBOOK STUDIO 98 • LUCA ALBERTI EDITION • VERIFIED ${durationLabel}`,
    20,
    h - 14
  );
  ctx.textAlign = 'right';
  ctx.fillText('IMC-98-LA', w - 20, h - 14);
  ctx.textAlign = 'left';
}

function drawApprovedEditionFrame(ctx, layout, img, book, formatId, edition, durationLabel, langLabel) {
  const { width: w, height: h, orientation, artBox } = layout;
  const fmtName = (MEDIA_FORMATS.find((f) => f.id === formatId) || MEDIA_FORMATS[0]).name.toUpperCase();

  // Elevation shadow & crisp frame around the uncropped natural-aspect-ratio artwork
  ctx.fillStyle = 'rgba(8, 6, 18, 0.58)';
  ctx.fillRect(artBox.x + 8, artBox.y + 8, artBox.w, artBox.h);

  // Contain-fit inside exact matching aspect box so ZERO pixels are stretched or cropped
  ctx.fillStyle = '#120f1e';
  ctx.fillRect(artBox.x, artBox.y, artBox.w, artBox.h);
  const scale = Math.min(artBox.w / img.naturalWidth, artBox.h / img.naturalHeight);
  const dw = img.naturalWidth * scale;
  const dh = img.naturalHeight * scale;
  const dx = artBox.x + (artBox.w - dw) / 2;
  const dy = artBox.y + (artBox.h - dh) / 2;
  ctx.drawImage(img, dx, dy, dw, dh);

  ctx.strokeStyle = 'rgba(255,255,255,0.78)';
  ctx.lineWidth = 1.5;
  ctx.strokeRect(artBox.x, artBox.y, artBox.w, artBox.h);

  if (orientation === 'horizontal') {
    // Horizontal Collector Metadata Strip cleanly positioned below the 16:9 cassette
    const px = artBox.x;
    const py = artBox.y + artBox.h + 14;
    const pw = artBox.w;
    const ph = 98;

    ctx.fillStyle = 'rgba(20, 17, 34, 0.9)';
    ctx.fillRect(px, py, pw, ph);
    ctx.strokeStyle = 'rgba(154, 215, 217, 0.55)';
    ctx.lineWidth = 1;
    ctx.strokeRect(px, py, pw, ph);

    // Left column: Title & Author
    const leftMaxW = 316;
    ctx.fillStyle = '#9ad7d9';
    ctx.font = 'bold 9.5px Courier New, monospace';
    ctx.fillText(`COLLECTOR EDITION • ${fmtName}`, px + 14, py + 19);

    ctx.fillStyle = '#ffffff';
    ctx.font = 'bold 16px Georgia, serif';
    const titleLines = wrapCanvasText(ctx, book.title || 'Untitled', leftMaxW, 2);
    titleLines.forEach((line, idx) => {
      ctx.fillText(line, px + 14, py + 41 + idx * 19);
    });

    ctx.fillStyle = '#d5c9eb';
    ctx.font = '12px Tahoma, sans-serif';
    const authorLine = wrapCanvasText(ctx, book.author || 'Unknown Author', leftMaxW, 1)[0] || '';
    ctx.fillText(authorLine, px + 14, py + 85);

    // Vertical divider
    const divX = px + 344;
    ctx.strokeStyle = 'rgba(255,255,255,0.18)';
    ctx.beginPath();
    ctx.moveTo(divX, py + 10);
    ctx.lineTo(divX, py + ph - 10);
    ctx.stroke();

    // Right column: Specs + Barcode
    const rx = divX + 14;
    const rw = pw - (rx - px) - 14;
    ctx.fillStyle = 'rgba(255,255,255,0.78)';
    ctx.font = '10px Courier New, monospace';
    ctx.fillText(`LANG : ${langLabel}`, rx, py + 21);
    ctx.fillText(`TIME : ${durationLabel}`, rx, py + 36);
    const styleShort = edition.name.replace(/^Edition [IVX]+ — /, '');
    ctx.fillText(`STYLE: ${wrapCanvasText(ctx, styleShort, rw - 42, 1)[0]}`, rx, py + 51);

    const bx = rx;
    const by = py + 60;
    ctx.fillStyle = '#f4f2fa';
    ctx.fillRect(bx, by, rw, 28);
    ctx.fillStyle = '#1b1a26';
    const bars = Math.min(30, Math.floor((rw - 16) / 5.2));
    for (let i = 0; i < bars; i++) {
      const bw = i % 4 === 0 ? 2.6 : i % 2 === 0 ? 1.4 : 1;
      ctx.fillRect(bx + 8 + i * 5.2, by + 4, bw, 13);
    }
    ctx.font = '8px Courier New, monospace';
    ctx.fillText(`IMC-98-LA • ${edition.id.toUpperCase().slice(0, 20)}`, bx + 8, by + 25);
  } else {
    // Square medium (Jewel Case / Compact Disc / MiniDisc): Metadata plaque on right
    const px = artBox.x + artBox.w + 18;
    const pw = w - px - 24;
    const py = artBox.y;
    const ph = artBox.h;

    ctx.fillStyle = 'rgba(20, 17, 34, 0.88)';
    ctx.fillRect(px, py, pw, ph);
    ctx.strokeStyle = 'rgba(154, 215, 217, 0.55)';
    ctx.lineWidth = 1;
    ctx.strokeRect(px, py, pw, ph);

    ctx.fillStyle = '#9ad7d9';
    ctx.font = 'bold 9.5px Courier New, monospace';
    ctx.fillText('COLLECTOR EDITION ARCHIVE', px + 14, py + 24);
    ctx.fillStyle = 'rgba(247, 200, 224, 0.92)';
    ctx.fillText(fmtName, px + 14, py + 39);

    ctx.strokeStyle = 'rgba(255,255,255,0.18)';
    ctx.beginPath();
    ctx.moveTo(px + 14, py + 49);
    ctx.lineTo(px + pw - 14, py + 49);
    ctx.stroke();

    ctx.fillStyle = '#ffffff';
    ctx.font = 'bold 17px Georgia, serif';
    const lines = wrapCanvasText(ctx, book.title || 'Untitled', pw - 28, 3);
    lines.forEach((line, i) => {
      ctx.fillText(line, px + 14, py + 78 + i * 22);
    });

    ctx.fillStyle = '#d5c9eb';
    ctx.font = '12.5px Tahoma, sans-serif';
    const authorLine = wrapCanvasText(ctx, book.author || 'Unknown Author', pw - 28, 1)[0] || '';
    ctx.fillText(authorLine, px + 14, py + 154);

    ctx.fillStyle = 'rgba(255,255,255,0.74)';
    ctx.font = '10.5px Courier New, monospace';
    ctx.fillText(`LANGUAGE : ${langLabel}`, px + 14, py + 196);
    ctx.fillText(`DURATION : ${durationLabel}`, px + 14, py + 214);
    const styleShort = edition.name.replace(/^Edition [IVX]+ — /, '');
    ctx.fillText(`STYLE    : ${wrapCanvasText(ctx, styleShort, pw - 96, 1)[0]}`, px + 14, py + 232);
    ctx.fillText('MASTERING: 24 kHz M4B VERIFIED', px + 14, py + 250);

    const bx = px + 14;
    const by = py + ph - 58;
    ctx.fillStyle = '#f4f2fa';
    ctx.fillRect(bx, by, pw - 28, 36);
    ctx.fillStyle = '#1b1a26';
    const bars = Math.min(34, Math.floor((pw - 44) / 5.2));
    for (let i = 0; i < bars; i++) {
      const bw = i % 4 === 0 ? 3 : i % 2 === 0 ? 1.5 : 1;
      ctx.fillRect(bx + 8 + i * 5.2, by + 5, bw, 20);
    }
    ctx.font = '8.5px Courier New, monospace';
    ctx.fillText(`IMC-98-LA • ${edition.id.toUpperCase().slice(0, 22)}`, bx + 8, by + 33);
  }
}

function paintCanvasAtomic(canvas, layout, book, formatId, edition, decodedImg) {
  if (canvas.width !== layout.width || canvas.height !== layout.height) {
    canvas.width = layout.width;
    canvas.height = layout.height;
  }
  const ctx = canvas.getContext('2d');
  const { width: w, height: h } = layout;
  const pal = book.coverPalette || ['#7ec4cf', '#b88cc9', '#f7d6e6'];
  const durationLabel = formatDuration(book.durationSeconds);
  const langLabel = (book.language || 'it').toUpperCase() === 'IT' ? 'ITALIANO / IT' : 'ENGLISH / EN';

  drawStudioBackdrop(ctx, w, h);

  if (decodedImg && edition && edition.asset) {
    drawApprovedEditionFrame(ctx, layout, decodedImg, book, formatId, edition, durationLabel, langLabel);
  } else if (formatId === 'cassette') {
    drawCassette(ctx, w, h, book, pal, durationLabel, langLabel);
  } else if (formatId === 'compact-disc') {
    drawCompactDisc(ctx, w, h, book, pal, durationLabel, langLabel);
  } else if (formatId === 'minidisc') {
    drawMiniDisc(ctx, w, h, book, pal, durationLabel, langLabel);
  } else {
    drawJewelCase(ctx, w, h, book, pal, durationLabel, langLabel);
  }

  drawFooterStamp(ctx, w, h, durationLabel);
  canvas.dataset.renderedFormat = formatId;
  canvas.dataset.renderedEdition = edition ? edition.id : 'classic-procedural';
  canvas.dataset.renderCount = String((Number(canvas.dataset.renderCount) || 0) + 1);
}

/**
 * Atomic, flicker-free Physical Media renderer with race-condition protection.
 * Preserves the currently displayed artwork until the next image is fully decoded.
 */
export function renderPhysicalMediaCanvas(canvas, book, formatId, editionId) {
  const layout = getMediaCanvasDimensions(formatId);
  const editions = getMediaEditions(formatId);
  const chosenEdition = editions.find((e) => e.id === editionId) || editions[0];

  const token = (canvas.__mediaRenderToken || 0) + 1;
  canvas.__mediaRenderToken = token;

  // Background-preload sibling editions for this format for instant subsequent switches
  preloadFormatEditions(formatId);

  if (!chosenEdition || !chosenEdition.asset) {
    paintCanvasAtomic(canvas, layout, book, formatId, chosenEdition, null);
    return Promise.resolve(true);
  }

  const cachedImg = getDecodedMediaImage(chosenEdition.asset);
  if (cachedImg) {
    paintCanvasAtomic(canvas, layout, book, formatId, chosenEdition, cachedImg);
    return Promise.resolve(true);
  }

  // Keep existing canvas pixels intact while decoding the next artwork off-screen (zero flicker)
  return preloadMediaArtwork(chosenEdition.asset).then((decodedImg) => {
    if (token !== canvas.__mediaRenderToken) {
      return false; // Superseded by a newer selection
    }
    paintCanvasAtomic(canvas, layout, book, formatId, chosenEdition, decodedImg);
    return true;
  });
}

function drawJewelCase(ctx, w, h, book, pal, durationLabel, langLabel) {
  const cw = 396;
  const ch = 340;
  const x = Math.round((w - cw) / 2);
  const y = 30;

  // Soft elevation shadow
  ctx.fillStyle = 'rgba(8, 6, 18, 0.5)';
  ctx.fillRect(x + 10, y + 10, cw, ch);

  // Clear acrylic outer casing
  ctx.fillStyle = '#e7e4f2';
  ctx.fillRect(x, y, cw, ch);
  ctx.strokeStyle = 'rgba(255,255,255,0.92)';
  ctx.lineWidth = 2;
  ctx.strokeRect(x, y, cw, ch);

  // Ribbed dark plastic spine on left
  ctx.fillStyle = '#201c30';
  ctx.fillRect(x + 4, y + 4, 34, ch - 8);
  ctx.strokeStyle = 'rgba(255,255,255,0.18)';
  ctx.lineWidth = 1;
  for (let ry = y + 10; ry < y + ch - 10; ry += 5) {
    ctx.beginPath();
    ctx.moveTo(x + 8, ry);
    ctx.lineTo(x + 34, ry);
    ctx.stroke();
  }

  // Booklet artwork inset
  const ax = x + 44;
  const ay = y + 8;
  const aw = cw - 52;
  const ah = ch - 16;
  const covGrad = ctx.createLinearGradient(ax, ay, ax + aw, ay + ah);
  covGrad.addColorStop(0, pal[0]);
  covGrad.addColorStop(0.55, pal[1]);
  covGrad.addColorStop(1, pal[2]);
  ctx.fillStyle = covGrad;
  ctx.fillRect(ax, ay, aw, ah);

  // Vaporwave sun + segmented sunset bands
  const sunX = ax + aw * 0.72;
  const sunY = ay + ah * 0.43;
  ctx.fillStyle = 'rgba(255, 248, 232, 0.9)';
  ctx.beginPath();
  ctx.arc(sunX, sunY, 48, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = pal[1];
  for (let i = 0; i < 4; i++) {
    ctx.fillRect(sunX - 50, sunY + 10 + i * 9, 100, 2.2 + i * 0.7);
  }

  // Horizon floor & subtle perspective lines (strictly clipped to booklet inset)
  ctx.save();
  ctx.beginPath();
  ctx.rect(ax, ay, aw, ah);
  ctx.clip();
  const hy = ay + ah * 0.58;
  ctx.fillStyle = 'rgba(24, 18, 44, 0.3)';
  ctx.fillRect(ax, hy, aw, ah - (hy - ay));
  ctx.strokeStyle = 'rgba(255,255,255,0.28)';
  ctx.beginPath();
  ctx.moveTo(ax, hy);
  ctx.lineTo(ax + aw, hy);
  ctx.stroke();
  for (let i = -3; i <= 3; i++) {
    ctx.beginPath();
    ctx.moveTo(ax + aw * 0.5 + i * 24, hy);
    ctx.lineTo(ax + aw * 0.5 + i * 95, ay + ah);
    ctx.stroke();
  }
  ctx.restore();

  // Top multimedia banner
  ctx.fillStyle = 'rgba(22, 16, 40, 0.86)';
  ctx.fillRect(ax, ay, aw, 32);
  ctx.fillStyle = '#ffffff';
  ctx.font = 'bold 11px Tahoma, sans-serif';
  ctx.fillText('CD-ROM DIGITAL NARRATION EDITION', ax + 12, ay + 20);
  ctx.font = '10px Courier New, monospace';
  ctx.fillStyle = '#9cf2d4';
  ctx.fillText('LA', ax + aw - 24, ay + 20);

  // Title & author
  ctx.fillStyle = '#ffffff';
  ctx.font = 'bold 22px Tahoma, sans-serif';
  wrapText(ctx, book.title, ax + 14, ay + 74, aw - 28, 26);

  ctx.fillStyle = 'rgba(255,255,255,0.95)';
  ctx.font = '13.5px Tahoma, sans-serif';
  ctx.fillText(book.author || 'Unknown Author', ax + 14, ay + ah - 58);

  // Metadata strip & mini barcode
  ctx.fillStyle = 'rgba(255,255,255,0.92)';
  ctx.fillRect(ax + 14, ay + ah - 42, aw - 28, 28);
  ctx.fillStyle = '#1b1a26';
  ctx.font = 'bold 10.5px Courier New, monospace';
  ctx.fillText(`${langLabel} • ${durationLabel} • ${book.chapters || 8} CH`, ax + 22, ay + ah - 24);
  // Mini barcode on right of strip
  for (let b = 0; b < 11; b++) {
    ctx.fillRect(ax + aw - 44 + b * 2.5, ay + ah - 37, b % 3 === 0 ? 1.8 : 0.9, 18);
  }

  // Diagonal acrylic reflection glare across jewel case
  const glare = ctx.createLinearGradient(x, y, x + cw, y + ch);
  glare.addColorStop(0.28, 'rgba(255,255,255,0)');
  glare.addColorStop(0.36, 'rgba(255,255,255,0.16)');
  glare.addColorStop(0.42, 'rgba(255,255,255,0)');
  ctx.fillStyle = glare;
  ctx.fillRect(x, y, cw, ch);

  // Clear plastic booklet tabs
  ctx.fillStyle = 'rgba(255,255,255,0.55)';
  ctx.fillRect(ax + 24, ay + 2, 22, 4);
  ctx.fillRect(ax + aw - 46, ay + 2, 22, 4);
}

function drawCompactDisc(ctx, w, h, book, pal, durationLabel, langLabel) {
  const cx = w * 0.5;
  const cy = h * 0.48;
  const r = 160;

  ctx.fillStyle = 'rgba(8, 6, 18, 0.48)';
  ctx.beginPath();
  ctx.arc(cx + 8, cy + 10, r, 0, Math.PI * 2);
  ctx.fill();

  // Iridescent disc surface
  const discGrad = ctx.createLinearGradient(cx - r, cy - r, cx + r, cy + r);
  discGrad.addColorStop(0, pal[2]);
  discGrad.addColorStop(0.32, pal[0]);
  discGrad.addColorStop(0.68, pal[1]);
  discGrad.addColorStop(1, '#9cf2d4');
  ctx.fillStyle = discGrad;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.fill();

  // Holographic prism wedges
  ctx.fillStyle = 'rgba(255,255,255,0.3)';
  ctx.beginPath();
  ctx.moveTo(cx, cy);
  ctx.arc(cx, cy, r, -0.78, -0.2);
  ctx.closePath();
  ctx.fill();
  ctx.beginPath();
  ctx.moveTo(cx, cy);
  ctx.arc(cx, cy, r, 2.35, 2.95);
  ctx.closePath();
  ctx.fill();

  // Subtle concentric micro-grooves
  ctx.strokeStyle = 'rgba(255,255,255,0.25)';
  ctx.lineWidth = 0.8;
  for (const gr of [148, 134, 118, 72]) {
    ctx.beginPath();
    ctx.arc(cx, cy, gr, 0, Math.PI * 2);
    ctx.stroke();
  }

  ctx.strokeStyle = '#ffffff';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.arc(cx, cy, r, 0, Math.PI * 2);
  ctx.stroke();

  // Printed title band
  ctx.fillStyle = 'rgba(22, 16, 40, 0.82)';
  ctx.fillRect(cx - 124, cy - 90, 248, 38);
  ctx.fillStyle = '#ffffff';
  ctx.textAlign = 'center';
  ctx.font = 'bold 16px Tahoma, sans-serif';
  ctx.fillText(book.title.slice(0, 28), cx, cy - 66);

  ctx.fillStyle = '#1b1a26';
  ctx.font = 'bold 11.5px Courier New, monospace';
  ctx.fillText(`${book.author || 'Unknown'} • ${langLabel}`, cx, cy + 74);
  ctx.fillText(`VERIFIED AUDIOBOOK • ${durationLabel}`, cx, cy + 94);
  ctx.fillText('LUCA ALBERTI EDITION • IMC-98', cx, cy + 114);
  ctx.textAlign = 'left';

  // Inner clear polycarbonate clamping ring & hub
  ctx.fillStyle = 'rgba(255,255,255,0.45)';
  ctx.beginPath();
  ctx.arc(cx, cy, 48, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = '#dcd9e8';
  ctx.beginPath();
  ctx.arc(cx, cy, 38, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = '#201b30';
  ctx.beginPath();
  ctx.arc(cx, cy, 19, 0, Math.PI * 2);
  ctx.fill();
}

function drawCassette(ctx, w, h, book, pal, durationLabel, langLabel) {
  const cw = 446;
  const ch = 266;
  const x = Math.round((w - cw) / 2);
  const y = 72;

  ctx.fillStyle = 'rgba(8, 6, 18, 0.48)';
  ctx.fillRect(x + 9, y + 9, cw, ch);

  // Translucent vaporwave cassette shell
  ctx.fillStyle = '#e1dce9';
  ctx.fillRect(x, y, cw, ch);
  ctx.strokeStyle = '#ffffff';
  ctx.lineWidth = 2;
  ctx.strokeRect(x, y, cw, ch);

  // Corner shell screws
  for (const [sx, sy] of [
    [x + 13, y + 13],
    [x + cw - 13, y + 13],
    [x + 13, y + ch - 13],
    [x + cw - 13, y + ch - 13],
  ]) {
    ctx.fillStyle = '#8b85a1';
    ctx.beginPath();
    ctx.arc(sx, sy, 4.8, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = '#332e46';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(sx - 2.6, sy - 2.6);
    ctx.lineTo(sx + 2.6, sy + 2.6);
    ctx.stroke();
  }

  // Printed label sticker
  const lx = x + 26;
  const ly = y + 22;
  const lw = cw - 52;
  const lh = 152;
  const grad = ctx.createLinearGradient(lx, ly, lx + lw, ly + lh);
  grad.addColorStop(0, pal[0]);
  grad.addColorStop(0.5, pal[1]);
  grad.addColorStop(1, pal[2]);
  ctx.fillStyle = grad;
  ctx.fillRect(lx, ly, lw, lh);

  // White ruled title header
  ctx.fillStyle = 'rgba(255,255,255,0.94)';
  ctx.fillRect(lx + 10, ly + 10, lw - 20, 46);
  ctx.strokeStyle = 'rgba(130, 120, 155, 0.35)';
  ctx.beginPath();
  ctx.moveTo(lx + 16, ly + 36);
  ctx.lineTo(lx + lw - 16, ly + 36);
  ctx.stroke();
  ctx.fillStyle = '#1b1a26';
  ctx.font = 'bold 16.5px Tahoma, sans-serif';
  ctx.fillText(book.title.slice(0, 34), lx + 18, ly + 30);
  ctx.font = '11px Courier New, monospace';
  ctx.fillText(`${book.author || 'Unknown'}  •  ${langLabel}  •  ${durationLabel}`, lx + 18, ly + 49);

  // Side A badge & CrO2 badge
  ctx.fillStyle = '#201c30';
  ctx.fillRect(lx + 12, ly + 74, 26, 26);
  ctx.fillStyle = '#ffffff';
  ctx.font = 'bold 15px Tahoma, sans-serif';
  ctx.fillText('A', lx + 20, ly + 93);

  ctx.fillStyle = 'rgba(255,255,255,0.88)';
  ctx.fillRect(lx + lw - 54, ly + 76, 42, 22);
  ctx.fillStyle = '#201c30';
  ctx.font = 'bold 10px Courier New, monospace';
  ctx.fillText('CrO2', lx + lw - 46, ly + 90);

  // Tape window with magnetic spool & graduated ticks
  const wx = x + 122;
  const wy = y + 96;
  const ww = 202;
  const wh = 56;
  ctx.fillStyle = '#201c30';
  ctx.fillRect(wx, wy, ww, wh);
  // Magnetic tape pack behind left/right reels
  ctx.fillStyle = '#3a2c3e';
  ctx.beginPath();
  ctx.arc(wx + 48, wy + 28, 25, 0, Math.PI * 2);
  ctx.arc(wx + ww - 48, wy + 28, 22, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = '#2e2438';
  ctx.fillRect(wx + 48, wy + 16, ww - 96, 24);

  // Window graduated scale ticks
  ctx.strokeStyle = 'rgba(255,255,255,0.5)';
  ctx.lineWidth = 1;
  for (let i = 0; i <= 8; i++) {
    const tx = wx + 56 + i * 11.2;
    ctx.beginPath();
    ctx.moveTo(tx, wy + 44);
    ctx.lineTo(tx, wy + (i % 4 === 0 ? 52 : 48));
    ctx.stroke();
  }

  for (const rx of [wx + 48, wx + ww - 48]) {
    ctx.fillStyle = '#f2effa';
    ctx.beginPath();
    ctx.arc(rx, wy + 28, 17, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#201c30';
    ctx.beginPath();
    ctx.arc(rx, wy + 28, 8.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#f2effa';
    for (let t = 0; t < 6; t++) {
      const a = (t * Math.PI) / 3;
      ctx.fillRect(rx + Math.cos(a) * 8.5 - 1.5, wy + 28 + Math.sin(a) * 8.5 - 1.5, 3, 3);
    }
  }

  // Bottom magnetic head trapezoid
  ctx.fillStyle = '#beb8cd';
  ctx.beginPath();
  ctx.moveTo(x + 76, y + ch);
  ctx.lineTo(x + 98, y + ch - 48);
  ctx.lineTo(x + cw - 98, y + ch - 48);
  ctx.lineTo(x + cw - 76, y + ch);
  ctx.closePath();
  ctx.fill();
  ctx.fillStyle = '#201c30';
  ctx.font = 'bold 10px Courier New, monospace';
  ctx.textAlign = 'center';
  ctx.fillText('TYPE II HIGH BIAS  •  DIGITAL NARRATION MASTER', x + cw / 2, y + ch - 18);
  ctx.textAlign = 'left';
}

function drawMiniDisc(ctx, w, h, book, pal, durationLabel, langLabel) {
  const size = 324;
  const x = Math.round((w - size) / 2);
  const y = 38;

  ctx.fillStyle = 'rgba(8, 6, 18, 0.48)';
  ctx.fillRect(x + 9, y + 9, size, size);

  // Translucent MD cartridge shell
  ctx.fillStyle = '#d2e0e7';
  ctx.fillRect(x, y, size, size);
  ctx.strokeStyle = '#ffffff';
  ctx.lineWidth = 2;
  ctx.strokeRect(x, y, size, size);

  // Insertion arrow at top
  ctx.fillStyle = '#52658f';
  ctx.beginPath();
  ctx.moveTo(x + 34, y + 7);
  ctx.lineTo(x + 41, y + 16);
  ctx.lineTo(x + 27, y + 16);
  ctx.closePath();
  ctx.fill();

  // Brushed-aluminum shutter on right
  const sx = x + size - 78;
  const shutterGrad = ctx.createLinearGradient(sx, y, sx + 60, y + size);
  shutterGrad.addColorStop(0, '#f3f8fa');
  shutterGrad.addColorStop(0.45, '#9cb0ba');
  shutterGrad.addColorStop(0.7, '#dce7ec');
  shutterGrad.addColorStop(1, '#8ea3ad');
  ctx.fillStyle = shutterGrad;
  ctx.fillRect(sx, y + 14, 60, size - 28);
  ctx.strokeStyle = 'rgba(255,255,255,0.6)';
  ctx.strokeRect(sx, y + 14, 60, size - 28);
  ctx.fillStyle = 'rgba(32, 28, 48, 0.55)';
  ctx.font = 'bold 12px Tahoma, sans-serif';
  ctx.fillText('MD', sx + 20, y + size - 28);

  // Sticker label
  const lx = x + 16;
  const ly = y + 24;
  const lw = size - 108;
  const lh = size - 44;
  const grad = ctx.createLinearGradient(lx, ly, lx + lw, ly + lh);
  grad.addColorStop(0, pal[0]);
  grad.addColorStop(0.55, pal[1]);
  grad.addColorStop(1, pal[2]);
  ctx.fillStyle = grad;
  ctx.fillRect(lx, ly, lw, lh);

  ctx.fillStyle = 'rgba(22, 16, 40, 0.85)';
  ctx.fillRect(lx, ly, lw, 30);
  ctx.fillStyle = '#ffffff';
  ctx.font = 'bold 11.5px Tahoma, sans-serif';
  ctx.fillText('MD 74 • RECORDABLE', lx + 10, ly + 19);

  ctx.fillStyle = '#ffffff';
  ctx.font = 'bold 18px Tahoma, sans-serif';
  wrapText(ctx, book.title, lx + 12, ly + 66, lw - 24, 23);

  ctx.fillStyle = 'rgba(255,255,255,0.94)';
  ctx.font = '12.5px Tahoma, sans-serif';
  ctx.fillText(book.author || 'Unknown Author', lx + 12, ly + lh - 52);
  ctx.fillStyle = 'rgba(255,255,255,0.88)';
  ctx.fillRect(lx + 10, ly + lh - 38, lw - 20, 24);
  ctx.fillStyle = '#1b1a26';
  ctx.font = 'bold 10.5px Courier New, monospace';
  ctx.fillText(`${langLabel} • ${durationLabel}`, lx + 16, ly + lh - 22);
}

function wrapText(ctx, text, x, y, maxWidth, lineHeight) {
  const words = String(text || '').split(/\s+/);
  let line = '';
  let cy = y;
  for (let i = 0; i < words.length; i++) {
    const test = line ? `${line} ${words[i]}` : words[i];
    if (ctx.measureText(test).width > maxWidth && line) {
      ctx.fillText(line, x, cy);
      line = words[i];
      cy += lineHeight;
    } else {
      line = test;
    }
  }
  if (line) ctx.fillText(line, x, cy);
}

export function exportCanvasAsPng(canvas, filename) {
  const dataUrl = canvas.toDataURL('image/png');
  if (typeof window !== 'undefined' && window.__STUDIO98_NATIVE__) {
    window.__STUDIO98_NATIVE__.invoke('exportPng', { dataUrl, filename });
    return;
  }
  const link = document.createElement('a');
  link.download = filename;
  link.href = dataUrl;
  link.click();
}
