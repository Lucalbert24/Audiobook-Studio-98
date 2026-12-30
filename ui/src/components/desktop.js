/**
 * Windows 98 Virtual Desktop Icons, Pixel-Art Iconography, and Wallpapers.
 * Keeps the main Audiobook Studio 98 window as the clear central focus.
 */

import { GENERATED_ASSETS } from '../assets/artwork.js';

export const DESKTOP_WALLPAPERS = [
  { id: 'grid', name: 'Vaporwave Grid (Default)', description: 'Theme-matched pastel gradient with subtle perspective grid' },
  { id: 'wp-retro-cgi', name: 'Retro CGI Horizon (1998)', description: '1990s raytraced architectural vista & chrome spheres', asset: GENERATED_ASSETS.wp02RetroCgi },
  { id: 'wp-retrocgi-poster', name: 'IMC Retro CGI Poster', description: 'Branded 1998 Imaginary Multimedia raytraced poster wallpaper', asset: GENERATED_ASSETS.wp08RetroCgiPoster },
  { id: 'wp-city-pop', name: 'Tokyo City Pop Twilight', description: 'Pastel twilight skyline & Japanese editorial atmosphere', asset: GENERATED_ASSETS.wp03CityPop },
  { id: 'wp-translucent-y2k', name: 'Translucent Y2K Acrylic', description: 'Frosted pearlescent hardware & translucent polycarbonate aesthetic', asset: GENERATED_ASSETS.wp05TranslucentY2k },
  { id: 'wp-surreal-dream', name: 'Surreal Dreamscape', description: 'Contemplative pastel clouds & impossible classical geometry', asset: GENERATED_ASSETS.wp06SurrealDream },
  { id: 'teal98', name: 'Classic 98 Teal', description: 'Authentic quiet 1998 desktop solid teal' },
];

export const DESKTOP_ICONS = [
  { id: 'studio', label: 'Audiobook Studio.exe', action: 'focus-studio', icon: 'studio' },
  { id: 'audiobooks', label: 'My Audiobooks', action: 'open-audiobooks', icon: 'folder-audio' },
  { id: 'computer', label: 'My Computer', action: 'open-computer', icon: 'computer' },
  { id: 'documents', label: "Luca's Documents", action: 'open-documents', icon: 'folder-docs' },
  { id: 'readme', label: 'Readme.txt', action: 'open-readme', icon: 'notepad' },
  { id: 'media-lab', label: 'Physical Media Lab', action: 'open-media', icon: 'disc-lab' },
  { id: 'archives', label: 'IMC Archives', action: 'open-archives', icon: 'archive' },
  { id: 'dreamscape', label: 'Dreamscape.scr', action: 'open-dreamscape', icon: 'screen' },
  { id: 'browser', label: 'Internet 98', action: 'open-website', icon: 'globe' },
  { id: 'recycle', label: 'Recycle Bin', action: 'open-recycle', icon: 'recycle' },
];

/**
 * Original 32x32 retro pixel-art SVG desktop icons with authentic Win98 proportions.
 */
export function renderDesktopPixelIcon(kind) {
  if (kind === 'studio') {
    return `<img src="${GENERATED_ASSETS.appIcon}" width="32" height="32" alt="" style="width:32px;height:32px;object-fit:cover;border:1px solid #1b1a26;box-shadow:1px 1px 0 rgba(255,255,255,0.55);display:block;" />`;
  }
  const svgs = {
    'folder-audio': `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="2" y="6" width="11" height="4" fill="#d9c6e8" stroke="#1b1a26" stroke-width="1"/>
      <rect x="2" y="9" width="27" height="19" fill="#c7b0dc" stroke="#1b1a26" stroke-width="1"/>
      <rect x="3" y="10" width="25" height="2" fill="#f3ebf9"/>
      <circle cx="19" cy="19" r="6" fill="#9be7f2" stroke="#1b1a26" stroke-width="1"/>
      <circle cx="19" cy="19" r="2" fill="#eceaf3" stroke="#1b1a26" stroke-width="1"/>
    </svg>`,
    computer: `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="4" y="3" width="24" height="18" fill="#e6e3ed" stroke="#1b1a26" stroke-width="1"/>
      <rect x="7" y="6" width="18" height="12" fill="#46728c" stroke="#1b1a26" stroke-width="1"/>
      <rect x="8" y="7" width="16" height="4" fill="#7ec4cf"/>
      <rect x="11" y="21" width="10" height="3" fill="#b9b6c7" stroke="#1b1a26" stroke-width="1"/>
      <rect x="5" y="24" width="22" height="5" fill="#d6d4e0" stroke="#1b1a26" stroke-width="1"/>
      <rect x="20" y="26" width="4" height="1.5" fill="#2d7a64"/>
    </svg>`,
    'folder-docs': `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="2" y="6" width="11" height="4" fill="#f2d6b3" stroke="#1b1a26" stroke-width="1"/>
      <rect x="2" y="9" width="27" height="19" fill="#e6c39c" stroke="#1b1a26" stroke-width="1"/>
      <rect x="3" y="10" width="25" height="2" fill="#fdf1e2"/>
      <rect x="11" y="13" width="12" height="12" fill="#ffffff" stroke="#1b1a26" stroke-width="1"/>
      <rect x="13" y="16" width="8" height="1.2" fill="#52658f"/>
      <rect x="13" y="19" width="6" height="1.2" fill="#b88cc9"/>
      <rect x="13" y="22" width="8" height="1.2" fill="#5a9aa8"/>
    </svg>`,
    notepad: `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="6" y="4" width="20" height="25" fill="#ffffff" stroke="#1b1a26" stroke-width="1"/>
      <rect x="6" y="4" width="20" height="5" fill="#5a9aa8" stroke="#1b1a26" stroke-width="1"/>
      <rect x="9" y="12" width="14" height="1.5" fill="#4c4960"/>
      <rect x="9" y="16" width="11" height="1.5" fill="#4c4960"/>
      <rect x="9" y="20" width="14" height="1.5" fill="#4c4960"/>
      <rect x="9" y="24" width="9" height="1.5" fill="#b88cc9"/>
    </svg>`,
    'disc-lab': `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="3" y="4" width="26" height="24" fill="#d8e7ed" stroke="#1b1a26" stroke-width="1"/>
      <rect x="4" y="5" width="4" height="22" fill="#2b2838"/>
      <circle cx="18" cy="16" r="8.5" fill="#d5b8f5" stroke="#1b1a26" stroke-width="1"/>
      <path d="M18 16 L24 10 A8.5 8.5 0 0 1 26.5 16 Z" fill="#9be7f2"/>
      <circle cx="18" cy="16" r="2.6" fill="#ffffff" stroke="#1b1a26" stroke-width="1"/>
    </svg>`,
    archive: `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="5" y="4" width="22" height="24" fill="#dfd8cc" stroke="#1b1a26" stroke-width="1"/>
      <rect x="7" y="7" width="18" height="8" fill="#efeae1" stroke="#1b1a26" stroke-width="1"/>
      <rect x="13" y="10" width="6" height="2" fill="#52658f"/>
      <rect x="7" y="17" width="18" height="8" fill="#efeae1" stroke="#1b1a26" stroke-width="1"/>
      <rect x="13" y="20" width="6" height="2" fill="#b88cc9"/>
    </svg>`,
    screen: `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="3" y="4" width="26" height="19" fill="#d6d4e0" stroke="#1b1a26" stroke-width="1"/>
      <rect x="6" y="7" width="20" height="13" fill="#4a1c6e" stroke="#1b1a26" stroke-width="1"/>
      <circle cx="16" cy="13" r="4" fill="#ff9cc6"/>
      <rect x="6" y="15" width="20" height="5" fill="#3a5d82"/>
      <rect x="11" y="23" width="10" height="3" fill="#b9b6c7" stroke="#1b1a26" stroke-width="1"/>
      <rect x="8" y="26" width="16" height="2" fill="#eceaf3" stroke="#1b1a26" stroke-width="1"/>
    </svg>`,
    globe: `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <circle cx="16" cy="16" r="11" fill="#5a9aa8" stroke="#1b1a26" stroke-width="1.2"/>
      <ellipse cx="16" cy="16" rx="5.5" ry="11" fill="none" stroke="#d8f5f7" stroke-width="1"/>
      <line x1="5" y1="16" x2="27" y2="16" stroke="#d8f5f7" stroke-width="1"/>
      <line x1="7" y1="11" x2="25" y2="11" stroke="#d8f5f7" stroke-width="0.9"/>
      <line x1="7" y1="21" x2="25" y2="21" stroke="#d8f5f7" stroke-width="0.9"/>
      <path d="M5 24 Q16 14 28 8" fill="none" stroke="#ffd4ea" stroke-width="2"/>
    </svg>`,
    recycle: `<svg width="32" height="32" viewBox="0 0 32 32" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <polygon points="8,8 24,8 22,28 10,28" fill="#dfe4ea" stroke="#1b1a26" stroke-width="1"/>
      <rect x="6" y="5" width="20" height="3" fill="#b9b6c7" stroke="#1b1a26" stroke-width="1"/>
      <rect x="12" y="12" width="8" height="11" fill="#b9d9cf" stroke="#2d7a64" stroke-width="1"/>
      <line x1="12" y1="10" x2="12" y2="26" stroke="#9ea6b3" stroke-width="1"/>
      <line x1="20" y1="10" x2="20" y2="26" stroke="#9ea6b3" stroke-width="1"/>
    </svg>`,
  };
  return svgs[kind] || svgs.notepad;
}

export function loadSavedWallpaper() {
  try {
    const saved = localStorage.getItem('as98_wallpaper');
    if (saved && DESKTOP_WALLPAPERS.some((w) => w.id === saved)) return saved;
  } catch {
    // ignore
  }
  return 'grid';
}

export function applyWallpaper(wallpaperId) {
  const wp = DESKTOP_WALLPAPERS.find((w) => w.id === wallpaperId) || DESKTOP_WALLPAPERS[0];
  document.body.dataset.wallpaper = wp.id;
  if (wp.asset) {
    const resolved = new URL(wp.asset, window.location.href).href;
    document.body.style.setProperty('--wallpaper-image', `url("${resolved}")`);
  } else {
    document.body.style.removeProperty('--wallpaper-image');
  }
  try {
    localStorage.setItem('as98_wallpaper', wp.id);
  } catch {
    // ignore
  }
  return wp;
}
