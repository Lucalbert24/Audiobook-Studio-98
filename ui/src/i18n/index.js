/**
 * Runtime localization helpers for Audiobook Studio 98 (IT / EN).
 */
import { LOCALES, SUPPORTED_LOCALES } from './locales.js';

export const INTERFACE_LOCALE_STORAGE_KEY = 'as98_interface_locale';
export const INTERFACE_LOCALE_CONFIRMED_KEY = 'as98_interface_locale_confirmed';

export function normalizeLocale(value, fallback = 'en') {
  const code = String(value || '').trim().toLowerCase().slice(0, 2);
  return SUPPORTED_LOCALES.includes(code) ? code : fallback;
}

export function detectSystemLocale() {
  try {
    const candidates = [];
    if (typeof navigator !== 'undefined') {
      if (Array.isArray(navigator.languages)) candidates.push(...navigator.languages);
      if (navigator.language) candidates.push(navigator.language);
    }
    for (const entry of candidates) {
      const prefix = String(entry || '').trim().toLowerCase().slice(0, 2);
      if (prefix === 'it') return 'it';
      if (prefix === 'en') return 'en';
    }
  } catch {
    // ignore environments without navigator
  }
  return 'en';
}

export function loadLocalInterfacePreference() {
  try {
    const saved = localStorage.getItem(INTERFACE_LOCALE_STORAGE_KEY);
    const confirmed = localStorage.getItem(INTERFACE_LOCALE_CONFIRMED_KEY) === '1';
    if (saved && SUPPORTED_LOCALES.includes(saved)) {
      return {
        interfaceLocale: saved,
        languageSelected: confirmed || true,
      };
    }
  } catch {
    // ignore storage access issues
  }
  return {
    interfaceLocale: detectSystemLocale(),
    languageSelected: false,
  };
}

export function persistLocalInterfacePreference(locale, confirmed = true) {
  const normalized = normalizeLocale(locale, 'en');
  try {
    localStorage.setItem(INTERFACE_LOCALE_STORAGE_KEY, normalized);
    localStorage.setItem(INTERFACE_LOCALE_CONFIRMED_KEY, confirmed ? '1' : '0');
  } catch {
    // ignore storage quota errors
  }
  if (typeof document !== 'undefined' && document.documentElement) {
    document.documentElement.lang = normalized;
  }
  return normalized;
}

export function translate(locale, key, vars = null) {
  const lang = normalizeLocale(locale, 'en');
  const table = LOCALES[lang] || LOCALES.en;
  let template = table[key] ?? LOCALES.en[key] ?? key;
  if (vars && typeof template === 'string') {
    for (const [k, v] of Object.entries(vars)) {
      template = template.replaceAll(`{${k}}`, String(v ?? ''));
    }
  }
  return template;
}

export function translateHostState(locale, stateKey, fallbackLabel = '') {
  const key = `hostState.${stateKey || 'not_configured'}`;
  const lang = normalizeLocale(locale, 'en');
  if (LOCALES[lang]?.[key]) return LOCALES[lang][key];
  return fallbackLabel || LOCALES.en[key] || String(stateKey || '');
}

export function translateHostLabel(locale, hostObj) {
  if (!hostObj) return translate(locale, 'host.thisMac');
  if (hostObj.id === 'local' || hostObj.label === 'This Mac') {
    return translate(locale, 'host.thisMac');
  }
  return hostObj.label || hostObj.id;
}

export function translateNextActionLabel(locale, nextStep, version = '') {
  if (!nextStep || !nextStep.action || nextStep.action === 'none') return '';
  const act = nextStep.action;
  if (act === 'install_local') return translate(locale, 'host.installOnThisMac');
  if (act === 'qualify_local') return translate(locale, 'host.qualifyMacBtn', { quant: '6-BIT' });
  if (act === 'provision_remote') return translate(locale, 'host.setUpRemoteMac');
  if (act === 'update_remote') return translate(locale, 'host.updateToVersion', { version });
  if (act === 'retry_controller') return translate(locale, 'host.retryConnection');
  return nextStep.label || translate(locale, 'host.setUpHost');
}

export function translateStageLabel(locale, rawLabel) {
  const raw = String(rawLabel || '').trim();
  if (!raw || normalizeLocale(locale) === 'en') return raw;
  const exactMap = {
    'Ready': 'Pronto',
    'Analyzing': 'Analisi in corso',
    'Synthesizing': 'Sintesi vocale in corso',
    'Verifying': 'Verifica ASR in corso',
    'Recovering': 'Recupero automatico frammenti',
    'Assembling': 'Assemblaggio M4B',
    'Resumed active remote job': 'Ripresa conversione attiva sull’host',
    'Manual intervention required': 'Intervento manuale richiesto',
    'Verified M4B audiobook delivered to Desktop': 'Audiolibro M4B verificato consegnato sulla Scrivania',
    'Transfer finished — verification receipt pending': 'Trasferimento completato — ricevuta di verifica in attesa',
    'Optimizing memory before continuing…': 'Ottimizzazione memoria prima di proseguire…',
    'Waiting for macOS memory pressure to stabilize…': 'In attesa della stabilizzazione della memoria macOS…',
    'Restarting synthesis worker from saved checkpoint…': 'Riavvio worker di sintesi dal checkpoint salvato…',
    'Resuming from verified checkpoint…': 'Ripresa dal checkpoint verificato…',
  };
  if (exactMap[raw]) return exactMap[raw];
  if (raw.startsWith('Preparing ') && raw.endsWith(' job...')) {
    return raw.replace('Preparing ', 'Preparazione lavoro ').replace(' job...', '...');
  }
  return raw;
}

export { LOCALES, SUPPORTED_LOCALES };
