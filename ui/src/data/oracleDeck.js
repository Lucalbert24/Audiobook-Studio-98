/**
 * Deterministic seeded PRNG & Fisher-Yates shuffle deck for The Oracle.
 * - Uses Mulberry32 mixed from a 64-bit Unix millisecond timestamp (fully deterministic, unseeded RNG avoided).
 * - Guarantees zero repeated phrases within a full cycle of all 108 Oracle entries.
 * - Session-scoped: reopening the Oracle dialog continues sequentially without resetting;
 *   quitting and relaunching creates a fresh timestamp seed and new sequence.
 */

function normalizeSeed(seed) {
  const num = Number(seed);
  const safe = Number.isFinite(num) ? Math.floor(Math.abs(num)) : 19980901;
  // Mix both high and low bits of a JS millisecond timestamp into a 32-bit integer
  const lo = safe >>> 0;
  const hi = Math.floor(safe / 0x100000000) >>> 0;
  let mixed = (lo ^ Math.imul(hi ^ 0x9e3779b9, 0x85ebca6b)) >>> 0;
  mixed ^= mixed >>> 16;
  mixed = Math.imul(mixed, 0x7feb352d) >>> 0;
  mixed ^= mixed >>> 15;
  mixed = Math.imul(mixed, 0x846ca68b) >>> 0;
  mixed ^= mixed >>> 16;
  return mixed >>> 0;
}

/**
 * Deterministic Mulberry32 PRNG returning floats in [0, 1).
 */
export function createSeededRng(seed) {
  let state = normalizeSeed(seed);
  return function nextFloat() {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Pure Fisher-Yates shuffle using the deterministic seeded PRNG.
 */
export function shuffleWithSeed(items, seed) {
  const copy = Array.from(items);
  const rng = createSeededRng(seed);
  for (let i = copy.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rng() * (i + 1));
    const tmp = copy[i];
    copy[i] = copy[j];
    copy[j] = tmp;
  }
  return copy;
}

/**
 * Creates a session-scoped Oracle phrase deck that traverses all phrases once
 * before deterministically reshuffling for the next cycle.
 */
export function createOracleDeck(messages, sessionSeed = Date.now()) {
  const baseItems = messages.map((message, index) => ({
    message,
    entryNumber: index + 1,
  }));

  let cycle = 0;
  let cursor = 0;
  let order = shuffleWithSeed(baseItems, sessionSeed);

  function next() {
    if (baseItems.length === 0) {
      return { message: '', entryNumber: 0, cycle: 0, position: 0 };
    }
    if (cursor >= order.length) {
      cycle += 1;
      cursor = 0;
      order = shuffleWithSeed(baseItems, Number(sessionSeed) + cycle * 2654435761);
    }
    const item = order[cursor];
    cursor += 1;
    return {
      message: item.message,
      entryNumber: item.entryNumber,
      cycle,
      position: cursor,
    };
  }

  return {
    seed: Number(sessionSeed),
    total: baseItems.length,
    next,
    getState() {
      return { seed: Number(sessionSeed), cycle, cursor, total: baseItems.length };
    },
    getCurrentOrder() {
      return order.map((item) => ({ ...item }));
    },
  };
}
