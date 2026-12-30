/**
 * Original bundled artwork for Audiobook Studio 98.
 * - Primary branding, banner, emblem, and scene visuals use locally bundled
 *   Nano Banana 3 raster artwork (WebP/PNG, Retina-sized, zero external requests).
 * - Compact 16x16 functional UI controls retain crisp Win98 SVG icons.
 */

export const SLOGANS = [
  'Literature for a future that never happened.',
  'Your books, preserved in sound.',
  'Somewhere, it is still 1998.',
  "Yesterday's dreams. Tomorrow's literature.",
  'The book ends. The voice remains.',
];

export const GENERATED_ASSETS = {
  heroBanner: './src/assets/generated/hero-banner.webp',
  appIcon: './src/assets/generated/app-icon.png',
  appIconBook: './src/assets/generated/app-icon-book.webp',
  laEmblem: './src/assets/generated/la-emblem.png',
  splashBg: './src/assets/generated/splash-bg.webp',
  aboutStudio: './src/assets/generated/about-studio.webp',
  oracleBust: './src/assets/generated/oracle-bust.webp',
  mallAtrium: './src/assets/generated/mall-atrium.webp',
  mallAtriumB: './src/assets/generated/mall-atrium-b.webp',
  archivesStudio: './src/assets/generated/archives-studio.webp',
  websiteBanner: './src/assets/generated/website-banner.webp',

  // Product Catalog 1998 (V2 approved)
  catalogHeader: './src/assets/generated/catalog-header.webp',
  catalogMr2000: './src/assets/generated/catalog-mr2000.webp',
  catalogDf98: './src/assets/generated/catalog-df98.webp',
  catalogOm56: './src/assets/generated/catalog-om56.webp',
  catalogPnp1: './src/assets/generated/catalog-pnp1.webp',
  catalogDscd: './src/assets/generated/catalog-dscd.webp',
  catalogAs98p: './src/assets/generated/catalog-as98p.webp',

  // Legacy Dreamscape aliases (preserved for backwards compatibility)
  dreamOcean: './src/assets/generated/dream-ocean.webp',
  dreamDisc: './src/assets/generated/dream-disc.webp',
  dreamMall: './src/assets/generated/dream-mall.webp',
  dreamCoastline: './src/assets/generated/dream-coastline.webp',
  dreamStatue: './src/assets/generated/dream-statue.webp',

  // Dreamscape Mode — 16 approved scenes
  dream02FloatingSculptures: './src/assets/generated/dreamscape/dream-02-floating-sculptures.webp',
  dream03AudioShowroom: './src/assets/generated/dreamscape/dream-03-audio-showroom.webp',
  dream04ImpossibleMarble: './src/assets/generated/dreamscape/dream-04-impossible-marble.webp',
  dream06DigitalAquarium: './src/assets/generated/dreamscape/dream-06-digital-aquarium.webp',
  dream07PastelDesert: './src/assets/generated/dreamscape/dream-07-pastel-desert.webp',
  dream09CgParadise: './src/assets/generated/dreamscape/dream-09-cg-paradise.webp',
  dream10SculptureGarden: './src/assets/generated/dreamscape/dream-10-sculpture-garden.webp',
  dream11CrystallineIslands: './src/assets/generated/dreamscape/dream-11-crystalline-islands.webp',
  dream12CgMountains: './src/assets/generated/dreamscape/dream-12-cg-mountains.webp',
  dream13AbandonedExhibition: './src/assets/generated/dreamscape/dream-13-abandoned-exhibition.webp',
  dream15Vintage3dWorld: './src/assets/generated/dreamscape/dream-15-vintage-3d-world.webp',
  dream16ExperimentalAudiovisual: './src/assets/generated/dreamscape/dream-16-experimental-audiovisual.webp',
  dream21JapaneseCoastMist: './src/assets/generated/dreamscape/dream-21-japanese-coast-mist.webp',
  dream28CrystallineAtoll: './src/assets/generated/dreamscape/dream-28-crystalline-atoll.webp',
  dream29BonusSoundChamber: './src/assets/generated/dreamscape/dream-29-bonus-sound-chamber.webp',
  dream31BonusSgiObservatory: './src/assets/generated/dreamscape/dream-31-bonus-sgi-observatory.webp',

  // Virtual Desktop Wallpapers — 5 approved artworks
  wp02RetroCgi: './src/assets/generated/wallpapers/wp-02-retro-cgi.webp',
  wp08RetroCgiPoster: './src/assets/generated/wallpapers/wp-08-v2-retrocgi-poster.webp',
  wp03CityPop: './src/assets/generated/wallpapers/wp-03-city-pop.webp',
  wp05TranslucentY2k: './src/assets/generated/wallpapers/wp-05-translucent-y2k.webp',
  wp06SurrealDream: './src/assets/generated/wallpapers/wp-06-surreal-dream.webp',

  // Physical Media Editions — 10 approved artworks
  mediaJewel01: './src/assets/generated/physical-media/jewel-01-retro-cgi-v2.webp',
  mediaJewel02: './src/assets/generated/physical-media/jewel-02-city-pop-v2.webp',
  mediaJewel03: './src/assets/generated/physical-media/jewel-03-hifi-studio-v2.webp',
  mediaCd01: './src/assets/generated/physical-media/cd-01-translucent-v2.webp',
  mediaCd03: './src/assets/generated/physical-media/cd-03-retro-cgi-v2.webp',
  mediaCassette01: './src/assets/generated/physical-media/cassette-01-hifi-studio-v2.webp',
  mediaCassette02: './src/assets/generated/physical-media/cassette-02-translucent-v2.webp',
  mediaCassette03: './src/assets/generated/physical-media/cassette-03-analog-v2.webp',
  mediaMd01: './src/assets/generated/physical-media/md-01-translucent-v2.webp',
  mediaMd02: './src/assets/generated/physical-media/md-02-hifi-studio-v2.webp',
};

/**
 * Luca Alberti Edition personal collector plaque ("LA" brushed satin-silver & mother-of-pearl).
 */
export function renderMonogramSvg(size = 22) {
  return `<img class="la-emblem-img" src="${GENERATED_ASSETS.laEmblem}" width="${size}" height="${size}" alt="Luca Alberti Edition emblem" style="width:${size}px;height:${size}px;object-fit:cover;display:block;flex-shrink:0;" />`;
}

/**
 * Crisp 16x16 Windows 98–inspired functional inline SVG icon set.
 */
export function renderIcon(name, size = 16) {
  const icons = {
    book: `<svg width="${size}" height="${size}" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <polygon points="1,3 8,2 8,14 1,15" fill="#fdfcff" stroke="#2b2838" stroke-width="1"/>
      <polygon points="15,3 8,2 8,14 15,15" fill="#ece8f6" stroke="#2b2838" stroke-width="1"/>
      <rect x="3" y="5" width="3.5" height="1" fill="#5a9aa8"/>
      <rect x="3" y="7.5" width="3.5" height="1" fill="#b88cc9"/>
      <rect x="9.5" y="5" width="3.5" height="1" fill="#b88cc9"/>
      <rect x="9.5" y="7.5" width="3.5" height="1" fill="#5a9aa8"/>
    </svg>`,
    disc: `<svg width="${size}" height="${size}" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="8" cy="8" r="6.5" fill="#b8e4ef" stroke="#2b2838" stroke-width="1"/>
      <path d="M8 8 L13 3.5 A6.5 6.5 0 0 1 14.5 8 Z" fill="#f7c8e0"/>
      <path d="M8 8 L3 12.5 A6.5 6.5 0 0 1 1.5 8 Z" fill="#d5b8f5"/>
      <circle cx="8" cy="8" r="2.2" fill="#eceaf3" stroke="#2b2838" stroke-width="0.9"/>
    </svg>`,
    palette: `<svg width="${size}" height="${size}" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <rect x="1.5" y="2.5" width="13" height="11" fill="#eceaf3" stroke="#2b2838" stroke-width="1"/>
      <rect x="3" y="4" width="3" height="3.5" fill="#e062a8"/>
      <rect x="6.5" y="4" width="3" height="3.5" fill="#5a9aa8"/>
      <rect x="10" y="4" width="3" height="3.5" fill="#b88cc9"/>
      <rect x="3" y="8.5" width="10" height="3.5" fill="#9ad7d9"/>
    </svg>`,
    chapters: `<svg width="${size}" height="${size}" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="2" y="2" width="12" height="12" fill="#ffffff" stroke="#2b2838" stroke-width="1"/>
      <rect x="4" y="4.5" width="2" height="1.5" fill="#b88cc9"/>
      <rect x="7" y="4.5" width="5" height="1.5" fill="#2b2838"/>
      <rect x="4" y="7.5" width="2" height="1.5" fill="#5a9aa8"/>
      <rect x="7" y="7.5" width="5" height="1.5" fill="#2b2838"/>
      <rect x="4" y="10.5" width="2" height="1.5" fill="#e062a8"/>
      <rect x="7" y="10.5" width="4" height="1.5" fill="#2b2838"/>
    </svg>`,
    check: `<svg width="${size}" height="${size}" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
      <circle cx="8" cy="8" r="6.5" fill="#2d7a64" stroke="#1b1a26" stroke-width="1"/>
      <path d="M4.5 8.2 L7 10.7 L11.5 5.4" fill="none" stroke="#ffffff" stroke-width="1.8" stroke-linecap="square"/>
    </svg>`,
    host: `<svg width="${size}" height="${size}" viewBox="0 0 16 16" xmlns="http://www.w3.org/2000/svg" shape-rendering="crispEdges" aria-hidden="true">
      <rect x="2" y="2" width="12" height="8" fill="#d8e9f0" stroke="#2b2838" stroke-width="1"/>
      <rect x="3.5" y="3.5" width="9" height="5" fill="#52658f"/>
      <rect x="5" y="10" width="6" height="2" fill="#b9b6c7" stroke="#2b2838" stroke-width="0.8"/>
      <rect x="3" y="12" width="10" height="2" fill="#eceaf3" stroke="#2b2838" stroke-width="1"/>
    </svg>`,
  };
  return icons[name] || '';
}

/**
 * Collectible 1998 Application Icon (sculpted satin-silver frosted book + iridescent CD).
 */
export function renderAppIconSvg(size = 32) {
  return `<img class="app-icon-img" src="${GENERATED_ASSETS.appIcon}" width="${size}" height="${size}" alt="Audiobook Studio 98 icon" style="width:${size}px;height:${size}px;object-fit:cover;display:block;flex-shrink:0;" />`;
}

/**
 * Vintage 1998 Multimedia Software Packaging Banner backed by Nano Banana 3 raster artwork.
 * Typography remains crisp editable HTML overlay; right-edge marble bust is interactive Secret 4 (The Oracle).
 */
export function renderBannerSvg() {
  return `
  <div class="hero-banner-stage" role="img" aria-label="Audiobook Studio 98 — Digital Narration System">
    <img class="hero-banner-img" src="${GENERATED_ASSETS.heroBanner}" alt="" />
    <div class="hero-banner-scrim"></div>
    <div class="hero-banner-copy">
      <div class="hero-banner-kicker">IMAGINARY MULTIMEDIA CORPORATION • 想像マルチメディア</div>
      <div class="hero-banner-title">AUDIOBOOK STUDIO 98</div>
      <div class="hero-banner-sub">Digital Narration System / デジタル朗読システム</div>
      <div class="hero-banner-slogan" id="banner-slogan">${SLOGANS[0]}</div>
    </div>
    <button
      type="button"
      id="oracle-bust-trigger"
      class="oracle-hotspot"
      title="Consult The Oracle"
      aria-label="Consult The Oracle marble bust"
    ></button>
  </div>`;
}

/**
 * Spinning iridescent disc illustration for Conversion Dialog (decorative only, never drives progress).
 */
export function renderDiscSpinnerSvg(size = 56) {
  return `
  <svg class="cd-disc-svg" width="${size}" height="${size}" viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <defs>
      <linearGradient id="spin-cd-grad" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stop-color="#ffd6ec"/>
        <stop offset="28%" stop-color="#9de7f0"/>
        <stop offset="60%" stop-color="#ceb3f7"/>
        <stop offset="100%" stop-color="#9cf2d4"/>
      </linearGradient>
    </defs>
    <circle cx="32" cy="32" r="29" fill="url(#spin-cd-grad)" stroke="#231e33" stroke-width="1.5"/>
    <path d="M32 32 L54 14 A29 29 0 0 1 61 32 Z" fill="rgba(255,255,255,0.52)"/>
    <path d="M32 32 L10 50 A29 29 0 0 1 3 32 Z" fill="rgba(255,255,255,0.34)"/>
    <circle cx="32" cy="32" r="22" fill="none" stroke="rgba(255,255,255,0.48)" stroke-width="0.8"/>
    <circle cx="32" cy="32" r="16" fill="none" stroke="rgba(255,255,255,0.3)" stroke-width="0.6"/>
    <circle cx="32" cy="32" r="10" fill="var(--bg-window)" stroke="#52658f" stroke-width="1.2"/>
    <circle cx="32" cy="32" r="4.5" fill="#231e33"/>
  </svg>`;
}
