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

export const MEDIA_FORMATS = [
  { id: 'jewel-case', name: 'CD-ROM Jewel Case' },
  { id: 'compact-disc', name: 'Compact Disc' },
  { id: 'cassette', name: 'Cassette Tape (Type II CrO2)' },
  { id: 'minidisc', name: 'MiniDisc (74 Min MD)' },
];

export function renderPhysicalMediaCanvas(canvas, book, formatId) {
  const ctx = canvas.getContext('2d');
  const w = canvas.width;
  const h = canvas.height;
  const pal = book.coverPalette || ['#7ec4cf', '#b88cc9', '#f7d6e6'];
  const durationLabel = formatDuration(book.durationSeconds);
  const langLabel = (book.language || 'it').toUpperCase() === 'IT' ? 'ITALIANO / IT' : 'ENGLISH / EN';

  // Studio backdrop
  const bg = ctx.createLinearGradient(0, 0, w, h);
  bg.addColorStop(0, '#201b30');
  bg.addColorStop(0.5, '#3b3157');
  bg.addColorStop(1, '#223e4a');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  // Subtle architectural studio grid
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

  // Soft studio spotlight
  const spot = ctx.createRadialGradient(w * 0.5, h * 0.45, 20, w * 0.5, h * 0.45, w * 0.48);
  spot.addColorStop(0, 'rgba(255, 232, 246, 0.14)');
  spot.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = spot;
  ctx.fillRect(0, 0, w, h);

  if (formatId === 'cassette') {
    drawCassette(ctx, w, h, book, pal, durationLabel, langLabel);
  } else if (formatId === 'compact-disc') {
    drawCompactDisc(ctx, w, h, book, pal, durationLabel, langLabel);
  } else if (formatId === 'minidisc') {
    drawMiniDisc(ctx, w, h, book, pal, durationLabel, langLabel);
  } else {
    drawJewelCase(ctx, w, h, book, pal, durationLabel, langLabel);
  }

  // Archival Luca Alberti Edition footer stamp
  ctx.fillStyle = 'rgba(255,255,255,0.72)';
  ctx.font = '10px Courier New, monospace';
  ctx.fillText(
    `AUDIOBOOK STUDIO 98 • LUCA ALBERTI EDITION • VERIFIED ${durationLabel}`,
    20,
    h - 14
  );
  ctx.textAlign = 'right';
  ctx.fillText('IMC-98-LA', w - 20, h - 14);
  ctx.textAlign = 'left';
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
