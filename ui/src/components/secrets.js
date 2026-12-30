/**
 * Curated, atmospheric Easter eggs for Audiobook Studio 98 (Generative Artwork Overhaul).
 * Integrates locally bundled Nano Banana 3 architectural & studio raster photography.
 * All content is 100% offline and clearly fictional decorative material.
 */

import { formatDuration } from '../api/backendAdapter.js';
import { GENERATED_ASSETS } from '../assets/artwork.js';
export { ORACLE_MESSAGES } from '../data/oracleLines.js';

/** Secret 5 — Imaginary Multimedia Corporation Archives */
export const ARCHIVE_DOCUMENTS = [
  {
    id: 'memo-98-04',
    category: 'Internal Memorandum',
    date: 'April 14, 1998',
    code: 'IMC-MEMO-98-0414',
    title: 'RE: Acoustic Humidity in the Tokyo Listening Atrium',
    body: `TO: All Digital Narration Division Personnel
FROM: K. Watanabe, Vice President of Theoretical Acoustics
SUBJECT: Potted Palms & Reverberation Targets

Following last week's installation of four artificial palm trees near the CD-ROM mastering bay, several engineers reported that Italian literary chapters now sound "approximately 6% more nostalgic."

Please do not relocate the palms. Marketing has already printed the Q3 brochure.`,
  },
  {
    id: 'history-studio',
    category: 'Corporate History',
    date: 'September 1, 1998',
    code: 'IMC-HIST-01',
    title: 'A Brief History of Audiobook Studio (1994–1998)',
    body: `Founded in a quiet corridor between Yokohama and Palo Alto, Imaginary Multimedia Corporation began with a single question: what if a desktop utility felt like an empty hotel lobby at sunset?

Audiobook Studio 95 required four floppy disks and a calm disposition. Audiobook Studio 98 introduces lossless chapter verification, dual-language narration, and an optional Dream Mode designed for employees waiting for long novels to finish compiling.`,
  },
  {
    id: 'predictions-2005',
    category: 'Technology Forecast',
    date: 'June 22, 1998',
    code: 'IMC-R&D-2005',
    title: 'Internal Forecast: Consumer Media in the Year 2005',
    body: `1. Every household will own at least twelve MiniDisc players, including one waterproof unit for the conservatory.
2. Books will no longer end; they will gently fade into ambient synthesizer chords.
3. The 56K modem will reach its final, philosophical form: 57K.
4. Personal computers will remain beige forever, though a tasteful lavender accent may be permitted on Fridays.`,
  },
  {
    id: 'support-log-77',
    category: 'Technical Support Transcript',
    date: 'November 3, 1998',
    code: 'IMC-SUP-0077',
    title: 'Case #0077: "The Narrator Paused to Admire the Sunset"',
    body: `CALLER: My audiobook paused for 420 milliseconds after a semicolon.
AGENT: That is within the linguistic pause specification, sir.
CALLER: Yes, but it felt very pensive.
AGENT: Have you enabled Mallsoft 1997 mode?
CALLER: I have.
AGENT: Then the software is operating exactly as intended. Please enjoy your evening.`,
  },
  {
    id: 'orientation-98',
    category: 'Employee Orientation',
    date: 'January 9, 1998',
    code: 'IMC-HR-1998',
    title: 'Welcome to Imaginary Multimedia Corporation',
    body: `Welcome to Floor 14. Your desk includes one CRT monitor, one ergonomic beige keyboard, and a complimentary copy of Digital Silence on Compact Disc.

Core Principle #1: Never simulate progress. If a chapter is 42% complete, display 42%.
Core Principle #2: Always leave room in the interface for quiet contemplation.`,
  },
];

/** Secret 7 — Product Catalog 1998 */
export const CATALOG_PRODUCTS = [
  {
    sku: 'IMC-MR2000',
    name: 'Memory Recorder 2000',
    jp: 'メモリーレコーダー2000',
    price: '$1,299 / ¥168,000',
    tagline: 'Archive unrepeatable afternoons onto gold-plated optical media.',
    specs: 'Capacity: 74 minutes of nostalgia • Interface: SCSI-2 • Weight: 4.2 kg',
    color: '#7ec4cf',
    asset: GENERATED_ASSETS.catalogMr2000,
  },
  {
    sku: 'IMC-DF98',
    name: 'DreamFax Personal',
    jp: 'ドリームファックス',
    price: '$449 / ¥58,000',
    tagline: 'Transmit thermal-paper correspondence to offices that closed in 1996.',
    specs: 'Resolution: 200 dpi pastel thermal • Paper: Lavender Roll (included)',
    color: '#b88cc9',
    asset: GENERATED_ASSETS.catalogDf98,
  },
  {
    sku: 'IMC-OM56',
    name: 'Ocean Modem 56K',
    jp: 'オーシャンモデム56K',
    price: '$189 / ¥24,800',
    tagline: 'V.90 handshake tuned to resemble distant Pacific tidewater.',
    specs: 'Baud: 56,000 bps (theoretical) • Acoustic Coupler: Pearlescent ABS',
    color: '#4bb3c9',
    asset: GENERATED_ASSETS.catalogOm56,
  },
  {
    sku: 'IMC-PNP1',
    name: 'Personal Nostalgia Processor',
    jp: 'ノスタルジア処理装置',
    price: '$899 / ¥115,000',
    tagline: 'Dedicated co-processor for softening harsh fluorescent lighting.',
    specs: 'Clock: 199.8 MHz • Cooling: Whisper-quiet atrium fan',
    color: '#e062a8',
    asset: GENERATED_ASSETS.catalogPnp1,
  },
  {
    sku: 'IMC-DSCD',
    name: 'Digital Silence Compact Disc',
    jp: 'デジタル沈黙CD',
    price: '$29 / ¥3,800',
    tagline: 'Sixty-two minutes of precision-mastered 16-bit quiet.',
    specs: 'Sample Rate: 44.1 kHz • Tracks: 12 distinct varieties of calm',
    color: '#9ad7d9',
    asset: GENERATED_ASSETS.catalogDscd,
  },
  {
    sku: 'IMC-AS98P',
    name: 'Audiobook Studio 98 Professional',
    jp: 'オーディオブックスタジオ98',
    price: 'Signature Edition',
    tagline: 'Lossless digital narration for a future that never happened.',
    specs: 'Languages: IT / EN • Output: Verified M4B • Zero Cloud Dependency',
    color: '#66877c',
    asset: GENERATED_ASSETS.catalogAs98p,
  },
];

export const MALL_WINGS = [
  {
    id: 'wing-a',
    label: 'Level B2 — Main Atrium',
    caption: 'CRYSTAL PLAZA • LEVEL B2 (AFTER HOURS)',
    subcaption: 'Fountain acoustics active • Locally completed audiobooks displayed in quiet storefronts',
    asset: GENERATED_ASSETS.mallAtrium,
  },
  {
    id: 'wing-b',
    label: 'Level B2 — East Promenade',
    caption: 'CRYSTAL PLAZA • EAST PROMENADE GALLERY',
    subcaption: 'Late-night skylight reflection • Quiet listening corridor & archival bookstore windows',
    asset: GENERATED_ASSETS.mallAtriumB,
  },
];

export function renderArchivesHtml(selectedId) {
  const active = ARCHIVE_DOCUMENTS.find((d) => d.id === selectedId) || ARCHIVE_DOCUMENTS[0];
  const listHtml = ARCHIVE_DOCUMENTS.map(
    (doc) => `
    <button type="button" class="win98-btn archive-item-btn ${doc.id === active.id ? 'primary' : ''}" data-doc-id="${doc.id}" style="width:100%;justify-content:flex-start;text-align:left;margin-bottom:4px;flex-direction:column;align-items:flex-start;gap:1px;">
      <div style="font-size:10px;opacity:0.78;">${doc.date} • ${doc.category}</div>
      <div>${doc.title}</div>
    </button>`
  ).join('');

  return `
    <div class="photo-header-strip win98-inset" style="margin-bottom:9px;">
      <img src="${GENERATED_ASSETS.archivesStudio}" alt="Tokyo Listening Atrium reference hardware, 1998" style="width:100%;height:112px;object-fit:cover;display:block;" />
      <div class="photo-header-caption">
        <div>
          <strong>IMAGINARY MULTIMEDIA CORPORATION — ARCHIVAL REPOSITORY (1994–1998)</strong>
          <div style="font-size:10px;opacity:0.9;">Yokohama / Palo Alto Listening Division • Fictional Offline Collection</div>
        </div>
        <span style="font-size:10px;opacity:0.9;">Curated by Luca Alberti</span>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:236px 1fr;gap:10px;">
      <div>${listHtml}</div>
      <div class="win98-inset" style="padding:13px;min-height:230px;">
        <div style="font-family:var(--font-mono);font-size:10.5px;color:var(--text-muted);margin-bottom:5px;border-bottom:1px dashed var(--bevel-mid);padding-bottom:4px;">
          DOC ID: ${active.code}  |  DATE: ${active.date}  |  CLASSIFICATION: NOSTALGIC
        </div>
        <h3 style="margin:6px 0 9px;font-size:14px;">${active.title}</h3>
        <pre style="margin:0;white-space:pre-wrap;font-family:var(--font-mono);font-size:11.5px;line-height:1.58;">${active.body}</pre>
      </div>
    </div>
  `;
}

function renderProductIllustrationSvg(sku, color) {
  if (sku === 'IMC-MR2000') {
    return `<svg width="66" height="42" viewBox="0 0 66 42" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="6" y="10" width="56" height="24" fill="rgba(20,16,36,0.2)"/>
      <rect x="4" y="8" width="56" height="24" fill="#ece9f2" stroke="#231e33" stroke-width="1.3"/>
      <rect x="9" y="13" width="29" height="9" fill="#201c30"/>
      <rect x="12" y="16" width="17" height="3" fill="${color}"/>
      <circle cx="49" cy="20" r="6.5" fill="${color}" stroke="#231e33" stroke-width="1.2"/>
      <circle cx="49" cy="20" r="2.2" fill="#231e33"/>
      <rect x="10" y="26" width="5" height="2.2" fill="#52658f"/>
      <rect x="17" y="26" width="5" height="2.2" fill="#b88cc9"/>
      <rect x="24" y="26" width="5" height="2.2" fill="#5a9aa8"/>
    </svg>`;
  }
  if (sku === 'IMC-DF98') {
    return `<svg width="66" height="42" viewBox="0 0 66 42" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <polygon points="18,4 46,4 46,16 18,16" fill="#f7e8fc" stroke="#231e33" stroke-width="1.2"/>
      <line x1="22" y1="8.5" x2="42" y2="8.5" stroke="#b88cc9" stroke-width="1.2"/>
      <line x1="22" y1="12" x2="38" y2="12" stroke="#7ec4cf" stroke-width="1.1"/>
      <rect x="8" y="15" width="48" height="21" fill="#e6e2ee" stroke="#231e33" stroke-width="1.3"/>
      <rect x="13" y="20" width="22" height="6" fill="#201c30"/>
      <rect x="15" y="22" width="12" height="2" fill="#8ef0d0"/>
      <rect x="40" y="20" width="11" height="11" fill="${color}" stroke="#231e33" stroke-width="1"/>
    </svg>`;
  }
  if (sku === 'IMC-OM56') {
    return `<svg width="66" height="42" viewBox="0 0 66 42" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <polygon points="8,24 16,13 50,13 58,24 58,33 8,33" fill="#e8f3f7" stroke="#231e33" stroke-width="1.3"/>
      <circle cx="18" cy="28.5" r="2.2" fill="#38d3e3"/>
      <circle cx="25" cy="28.5" r="2.2" fill="#e062a8"/>
      <circle cx="32" cy="28.5" r="2.2" fill="#8ef0d0"/>
      <circle cx="39" cy="28.5" r="2.2" fill="#b88cc9"/>
      <path d="M18 19 Q26 15 34 19 T50 19" fill="none" stroke="${color}" stroke-width="1.8"/>
    </svg>`;
  }
  if (sku === 'IMC-PNP1') {
    return `<svg width="66" height="42" viewBox="0 0 66 42" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="18" y="6" width="32" height="32" fill="rgba(20,16,36,0.18)"/>
      <rect x="16" y="4" width="32" height="32" fill="#efeae1" stroke="#231e33" stroke-width="1.3"/>
      <rect x="21" y="9" width="22" height="4.5" fill="#201c30"/>
      <circle cx="32" cy="24" r="7.5" fill="${color}" stroke="#231e33" stroke-width="1.2"/>
      <line x1="25" y1="24" x2="39" y2="24" stroke="#ffffff" stroke-width="1.2"/>
      <line x1="32" y1="17" x2="32" y2="31" stroke="#ffffff" stroke-width="1.2"/>
    </svg>`;
  }
  if (sku === 'IMC-DSCD') {
    return `<svg width="66" height="42" viewBox="0 0 66 42" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="33" cy="21" r="16.5" fill="${color}" stroke="#231e33" stroke-width="1.3"/>
      <path d="M33 21 L45 10 A16.5 16.5 0 0 1 49.5 21 Z" fill="rgba(255,255,255,0.58)"/>
      <circle cx="33" cy="21" r="11" fill="none" stroke="rgba(255,255,255,0.45)" stroke-width="0.8"/>
      <circle cx="33" cy="21" r="5" fill="#eceaf3" stroke="#231e33" stroke-width="1"/>
      <circle cx="33" cy="21" r="2" fill="#231e33"/>
    </svg>`;
  }
  return `<img src="${GENERATED_ASSETS.appIcon}" width="42" height="42" alt="Audiobook Studio 98 box" style="width:42px;height:42px;object-fit:cover;border:1px solid #231e33;" />`;
}

export function renderCatalogHtml() {
  const cards = CATALOG_PRODUCTS.map(
    (p) => `
    <div class="win98-inset" style="padding:9px;display:flex;flex-direction:column;gap:6px;">
      <div style="display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--bevel-mid);padding-bottom:4px;">
        <strong style="font-size:12px;">${p.name}</strong>
        <span style="font-family:var(--font-mono);font-size:10px;color:var(--text-muted);">${p.sku}</span>
      </div>
      <div style="position:relative;border:1px solid var(--bevel-dark);background:#1b1a26;overflow:hidden;">
        <img src="${p.asset}" alt="${p.name}" style="width:100%;height:142px;object-fit:cover;display:block;" />
        <div style="position:absolute;left:6px;bottom:6px;background:rgba(20,18,34,0.84);color:#f2eff9;padding:2px 6px;font-size:10px;border:1px solid rgba(255,255,255,0.22);">${p.jp}</div>
        <span style="position:absolute;right:6px;bottom:6px;font-family:var(--font-mono);font-size:10px;background:rgba(255,255,255,0.92);padding:2px 6px;color:#1b1a26;border:1px solid #231e33;white-space:nowrap;">${p.price}</span>
      </div>
      <div style="font-size:11.5px;">${p.tagline}</div>
      <div style="font-family:var(--font-mono);font-size:10px;color:var(--text-muted);">${p.specs}</div>
    </div>`
  ).join('');

  return `
    <div class="photo-header-strip win98-inset" style="margin-bottom:9px;">
      <img src="${GENERATED_ASSETS.catalogHeader}" alt="Imaginary Multimedia Corporation 1998 Autumn Hardware Catalog" style="width:100%;height:132px;object-fit:cover;display:block;" />
      <div class="photo-header-caption">
        <strong>IMAGINARY MULTIMEDIA CORPORATION — AUTUMN 1998 HARDWARE CATALOG</strong>
        <span style="font-size:10px;opacity:0.9;">Curated by Luca Alberti • Fictional / Offline</span>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;">
      ${cards}
    </div>
  `;
}

/** Secret 1 — The Abandoned Mall (35mm Architectural Atrium + Local Book Storefronts) */
export function renderAbandonedMallHtml(library, wingId = 'wing-a') {
  const activeWing = MALL_WINGS.find((w) => w.id === wingId) || MALL_WINGS[0];
  const shops = [
    { name: 'ATRIUM BOOKS & LASERDISC', unit: 'UNIT 204', awning: '#5e8277', note: 'Escalator temporarily paused since 1999.' },
    { name: 'PACIFIC AUDIO GALLERY', unit: 'UNIT 208', awning: '#8d5f82', note: 'Complimentary listening booths inside.' },
    { name: 'SOLARIS PAPER & CD-ROM', unit: 'UNIT 212', awning: '#51748c', note: 'All titles archived in lossless silence.' },
  ];

  const storefronts = library.slice(0, 6).map((book, idx) => {
    const shop = shops[idx % shops.length];
    const pal = book.coverPalette || ['#7ec4cf', '#b88cc9', '#f7d6e6'];
    return `
      <div class="win98-inset" style="padding:0;overflow:hidden;background:var(--bg-inset);">
        <div style="background:${shop.awning};color:#ffffff;padding:5px 9px;font-family:var(--font-mono);font-size:10px;display:flex;justify-content:space-between;border-bottom:3px solid rgba(255,255,255,0.45);">
          <strong>${shop.name}</strong>
          <span>${shop.unit}</span>
        </div>
        <div style="padding:8px;">
          <div style="padding:10px 11px;background:linear-gradient(135deg, ${pal[0]}, ${pal[1]});border:2px inset #d9d5e3;color:#ffffff;">
            <div style="font-size:9.5px;letter-spacing:1px;opacity:0.88;margin-bottom:2px;">WINDOW DISPLAY • VERIFIED EDITION</div>
            <div style="font-weight:bold;font-size:13px;">${book.title}</div>
            <div style="font-size:11px;opacity:0.95;">${book.author || 'Unknown Author'}</div>
            <div style="font-family:var(--font-mono);font-size:10px;margin-top:5px;">${(book.language || 'it').toUpperCase()} • ${formatDuration(book.durationSeconds)}</div>
          </div>
          <div style="font-size:10.5px;font-style:italic;color:var(--text-muted);margin-top:6px;">${shop.note}</div>
        </div>
      </div>`;
  }).join('');

  const wingTabs = MALL_WINGS.map(
    (w) => `<button type="button" class="win98-btn sm mall-wing-btn ${w.id === activeWing.id ? 'primary' : ''}" data-wing-id="${w.id}">${w.label}</button>`
  ).join('');

  return `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:7px;flex-wrap:wrap;">
      <span style="font-family:var(--font-mono);font-size:10.5px;color:var(--text-muted);">CORRIDOR CAMERA:</span>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">${wingTabs}</div>
    </div>
    <div class="photo-header-strip win98-inset" style="margin-bottom:9px;">
      <img src="${activeWing.asset}" alt="${activeWing.caption}" style="width:100%;height:210px;object-fit:cover;display:block;" />
      <div class="photo-header-caption">
        <div>
          <strong style="letter-spacing:1px;">${activeWing.caption}</strong>
          <div style="font-size:10px;opacity:0.92;">${activeWing.subcaption}</div>
        </div>
        <span style="font-family:var(--font-mono);font-size:10px;opacity:0.9;">35MM ARCHIVE • 1998</span>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;">
      ${storefronts}
    </div>
  `;
}

/** Secret 2 — The Last Website on Earth (100% offline 1998 GeoCities mirror with sub-pages) */
export function renderLastWebsiteHtml(visitorCount, guestbookEntries, subpage = 'home') {
  const entriesHtml = guestbookEntries
    .map(
      (g) => `<div style="border-bottom:1px dashed #999;padding:4px 0;font-size:11px;">
        <strong>${g.name}</strong> <span style="color:#666;">(${g.date})</span>: ${g.message}
      </div>`
    )
    .join('');

  let mainBody = '';
  if (subpage === 'specs') {
    mainBody = `
      <div style="background:#ffffff;border:1px solid #999;padding:10px;margin-bottom:10px;">
        <strong style="color:#2e7d99;">Audiobook Studio 98 — Official System Specifications (1998 Mirror)</strong>
        <ul style="margin:6px 0 0 18px;padding:0;font-size:11.5px;line-height:1.6;">
          <li><strong>Minimum Display:</strong> 800×600 SVGA (256 pastel colors recommended)</li>
          <li><strong>Audio Output:</strong> Verified 24 kHz M4B with chapter navigation &amp; embedded cover artwork</li>
          <li><strong>Network Policy:</strong> 100% offline local UI; remote synthesis runs strictly over local LAN</li>
          <li><strong>Special Build:</strong> Luca Alberti Edition (Build 98.4.LA)</li>
        </ul>
      </div>`;
  } else if (subpage === 'webring') {
    mainBody = `
      <div style="background:#ffffff;border:1px solid #999;padding:10px;margin-bottom:10px;text-align:center;">
        <strong style="color:#4a1c6e;">~* THE 1998 QUIET SOFTWARE WEBRING (OFFLINE NODE #04) *~</strong>
        <p style="font-size:11.5px;margin:8px 0;">
          All external nodes are currently resting in 1998. You may still visit our local archived corridors below:
        </p>
        <div style="display:flex;justify-content:center;gap:8px;flex-wrap:wrap;">
          <button type="button" class="win98-btn sm web-nav-link" data-target="catalog">Hardware Catalog '98</button>
          <button type="button" class="win98-btn sm web-nav-link" data-target="archives">Corporate Memos</button>
          <button type="button" class="win98-btn sm web-nav-link" data-target="mall">Crystal Plaza Atrium</button>
        </div>
      </div>`;
  } else {
    mainBody = `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px;">
        <div style="background:#ffffff;border:1px solid #999;padding:8px;">
          <strong style="color:#2e7d99;">Corporate News &amp; Product Notices (1998)</strong>
          <ul style="margin:6px 0 0 16px;padding:0;font-size:11.5px;line-height:1.5;">
            <li>Audiobook Studio 98 ships on iridescent CD-ROM!</li>
            <li>Tokyo Atrium fountain upgraded to 16-bit stereo.</li>
            <li>New Ocean Modem 56K achieves record calm.</li>
            <li>Digital Silence CD enters 4th pressing in Yokohama.</li>
          </ul>
        </div>
        <div style="background:#ffffff;border:1px solid #999;padding:8px;">
          <strong style="color:#9e3e72;">Guestbook (Local Only)</strong>
          <div style="max-height:92px;overflow-y:auto;margin-top:4px;">${entriesHtml}</div>
          <form id="guestbook-form" style="display:flex;gap:4px;margin-top:6px;">
            <input id="guestbook-input" class="win98-input" type="text" placeholder="Sign the 1998 guestbook..." style="flex:1;font-size:11px;"/>
            <button type="submit" class="win98-btn sm">Sign</button>
          </form>
        </div>
      </div>`;
  }

  return `
    <div style="background:#f5f2fa;color:#1b1a26;border:2px ridge #8e86b0;padding:10px;font-family:'Times New Roman', serif;">
      <div class="photo-header-strip" style="margin-bottom:8px;border:2px inset #8e86b0;">
        <img src="${GENERATED_ASSETS.websiteBanner}" alt="Imaginary Multimedia Corporation 1998 web banner" style="width:100%;height:108px;object-fit:cover;display:block;" />
        <div class="photo-header-caption" style="justify-content:center;align-items:center;text-align:center;flex-direction:column;gap:2px;">
          <div style="font-size:9.5px;font-family:Courier New,monospace;opacity:0.9;">OFFLINE ARCHIVE MIRROR • LAST UPDATED: OCTOBER 29, 1998</div>
          <div style="font-size:16px;font-weight:bold;letter-spacing:1.2px;">~* IMAGINARY MULTIMEDIA CORP. HOMEPAGE *~</div>
        </div>
      </div>

      <div style="text-align:center;padding-bottom:6px;margin-bottom:8px;">
        <div style="display:inline-flex;align-items:center;gap:6px;font-size:11px;background:#fff3c4;border:1px solid #9e6b2b;padding:2px 8px;">
          <svg width="16" height="14" viewBox="0 0 16 14" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
            <polygon points="8,1 15,13 1,13" fill="#ffd447" stroke="#2b2838" stroke-width="1.2"/>
            <rect x="7.3" y="5" width="1.4" height="4" fill="#2b2838"/>
            <rect x="7.3" y="10.2" width="1.4" height="1.4" fill="#2b2838"/>
          </svg>
          <span>UNDER CONSTRUCTION — PLEASE PARDON OUR PIXELS</span>
        </div>
        <div style="margin-top:6px;font-family:Tahoma,sans-serif;font-size:11px;">
          [ <button type="button" class="win98-menu-btn web-nav-link" data-target="home" style="color:#2b3a99;text-decoration:underline;padding:0 2px;">Home</button> ] |
          [ <button type="button" class="win98-menu-btn web-nav-link" data-target="specs" style="color:#2b3a99;text-decoration:underline;padding:0 2px;">System Specs</button> ] |
          [ <button type="button" class="win98-menu-btn web-nav-link" data-target="webring" style="color:#2b3a99;text-decoration:underline;padding:0 2px;">Webring</button> ] |
          [ <button type="button" class="win98-menu-btn web-nav-link" data-target="catalog" style="color:#2b3a99;text-decoration:underline;padding:0 2px;">Catalog '98</button> ] |
          [ <button type="button" class="win98-menu-btn web-nav-link" data-target="archives" style="color:#2b3a99;text-decoration:underline;padding:0 2px;">Memos</button> ]
        </div>
      </div>

      <div style="height:4px;margin-bottom:8px;background:repeating-linear-gradient(90deg, #7ec4cf 0 24px, #b88cc9 24px 48px, #f7c8e0 48px 72px);"></div>

      ${mainBody}

      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;font-family:Courier New,monospace;font-size:10.5px;border-top:1px solid #aaa;padding-top:6px;">
        <span>You are visitor #<span style="background:#000;color:#8ef0d0;padding:1px 6px;">${String(visitorCount).padStart(6, '0')}</span> since 1998 • © 1998 Imaginary Multimedia Corp.</span>
        <span style="display:inline-block;background:#2b2838;color:#9cf2d4;border:1px outset #b88cc9;padding:1px 6px;font-size:9.5px;">AUDIOBOOK STUDIO 98 • LA</span>
      </div>
    </div>
  `;
}
