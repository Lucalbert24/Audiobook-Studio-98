/**
 * Surgical DOM patching & region-level diffing utilities for Audiobook Studio 98.
 *
 * Updates persistent mounted regions in-place so ordinary UI interactions,
 * overlay toggles (Oracle toast, context menu), language switches, and
 * background polling never destroy unrelated scroll containers or close
 * active native <select> dropdowns.
 */

const PRESERVED_SUBTREE_TAGS = new Set(['CANVAS', 'AUDIO', 'VIDEO']);

function isActiveFormInput(el) {
  if (typeof document === 'undefined' || document.activeElement !== el) return false;
  const tag = el.tagName;
  if (tag === 'TEXTAREA') return true;
  if (tag === 'INPUT') {
    const type = (el.type || 'text').toLowerCase();
    return type !== 'checkbox' && type !== 'radio' && type !== 'button' && type !== 'submit' && type !== 'reset';
  }
  return false;
}

function isSelectInteractive(el) {
  if (!el || el.tagName !== 'SELECT') return false;
  if (typeof document !== 'undefined' && document.activeElement === el) return true;
  return el.dataset?.selectOpen === '1';
}

function getOptionSignature(selectEl) {
  const opts = selectEl.querySelectorAll('option');
  let sig = '';
  for (let i = 0; i < opts.length; i += 1) {
    const o = opts[i];
    sig += `${o.value}\u0000${o.textContent}\u0000${o.disabled ? '1' : '0'}\u0001`;
  }
  return sig;
}

function syncAttributes(cur, next) {
  // Remove attributes that no longer exist on next
  const curAttrs = cur.attributes;
  for (let i = curAttrs.length - 1; i >= 0; i -= 1) {
    const name = curAttrs[i].name;
    if (name === 'data-select-open') continue;
    if (!next.hasAttribute(name)) {
      cur.removeAttribute(name);
    }
  }
  // Add or update attributes from next
  const nextAttrs = next.attributes;
  for (let i = 0; i < nextAttrs.length; i += 1) {
    const { name, value } = nextAttrs[i];
    if (cur.getAttribute(name) !== value) {
      cur.setAttribute(name, value);
    }
  }
}

function syncFormProperties(cur, next) {
  const tag = cur.tagName;
  if (tag === 'INPUT') {
    const type = (cur.type || 'text').toLowerCase();
    if (type === 'checkbox' || type === 'radio') {
      const nextChecked = next.hasAttribute('checked');
      if (cur.checked !== nextChecked) cur.checked = nextChecked;
    } else if (!isActiveFormInput(cur)) {
      const nextVal = next.getAttribute('value') ?? '';
      if (cur.value !== nextVal) cur.value = nextVal;
    }
  } else if (tag === 'TEXTAREA') {
    if (!isActiveFormInput(cur)) {
      const nextVal = next.textContent ?? '';
      if (cur.value !== nextVal) cur.value = nextVal;
    }
  } else if (tag === 'OPTION') {
    const nextSelected = next.hasAttribute('selected');
    if (cur.selected !== nextSelected) cur.selected = nextSelected;
  } else if (tag === 'SELECT') {
    const selectedOpt = next.querySelector('option[selected]');
    const nextVal = selectedOpt ? selectedOpt.getAttribute('value') : (next.options?.[0]?.value ?? '');
    if (nextVal !== null && nextVal !== undefined && cur.value !== nextVal) {
      cur.value = nextVal;
    }
  }
  if ('disabled' in cur) {
    const nextDisabled = next.hasAttribute('disabled');
    if (cur.disabled !== nextDisabled) cur.disabled = nextDisabled;
  }
}

function canMorphElement(cur, next) {
  if (cur.nodeType !== 1 || next.nodeType !== 1) return false;
  if (cur.tagName !== next.tagName) return false;
  if (cur.namespaceURI !== next.namespaceURI) return false;
  const curId = cur.getAttribute('id') || '';
  const nextId = next.getAttribute('id') || '';
  if (curId !== nextId) return false;
  return true;
}

function morphNodeList(curParent, nextParent, options) {
  const curNodes = curParent.childNodes;
  const nextNodes = nextParent.childNodes;
  const nextCount = nextNodes.length;

  for (let i = 0; i < nextCount; i += 1) {
    const next = nextNodes[i];
    const cur = curNodes[i];

    if (!cur) {
      curParent.appendChild(next.cloneNode(true));
      continue;
    }

    if (cur.nodeType === next.nodeType && (cur.nodeType === 3 || cur.nodeType === 8)) {
      if (cur.nodeValue !== next.nodeValue) {
        cur.nodeValue = next.nodeValue;
      }
      continue;
    }

    if (canMorphElement(cur, next)) {
      if (cur.tagName === 'SELECT' && options.preserveActiveSelect && isSelectInteractive(cur)) {
        // Keep the native <select> popup alive while the user is actively interacting with it.
        syncAttributes(cur, next);
        if (getOptionSignature(cur) !== getOptionSignature(next)) {
          const prevValue = cur.value;
          morphNodeList(cur, next, options);
          if (Array.from(cur.options || []).some((o) => o.value === prevValue)) {
            cur.value = prevValue;
          }
        }
        continue;
      }

      syncAttributes(cur, next);
      if (!PRESERVED_SUBTREE_TAGS.has(cur.tagName)) {
        morphNodeList(cur, next, options);
      }
      syncFormProperties(cur, next);
      continue;
    }

    curParent.replaceChild(next.cloneNode(true), cur);
  }

  while (curNodes.length > nextCount) {
    curParent.removeChild(curNodes[curNodes.length - 1]);
  }
}

/**
 * Morphs `container`'s children in-place to match `html`, preserving existing
 * DOM nodes, scroll positions, focus, and open native <select> popups.
 */
export function morphChildren(container, html, { preserveActiveSelect = true } = {}) {
  if (!container) return;
  const markup = String(html ?? '');
  if (!markup) {
    if (container.childNodes.length > 0) {
      container.replaceChildren();
    }
    return;
  }
  const tpl = container.ownerDocument.createElement('template');
  tpl.innerHTML = markup;
  morphNodeList(container, tpl.content, { preserveActiveSelect });
}

/**
 * Tracks last rendered HTML and viewKey per persistent region.
 * - Unchanged HTML + viewKey => no-op (zero DOM mutations).
 * - Changed viewKey (explicit navigation) => fresh mount + scroll reset.
 * - Same viewKey, changed HTML => in-place DOM morph (scroll & controls preserved).
 */
export function createRegionPatcher() {
  const snapshots = new Map();

  return {
    patch(key, container, html, { viewKey = 'default', resetScrollOnViewChange = false, preserveActiveSelect = true } = {}) {
      if (!container) return { changed: false, viewChanged: false };
      const nextHtml = String(html ?? '');
      const prev = snapshots.get(key);
      const viewChanged = Boolean(prev && prev.viewKey !== viewKey);

      if (prev && prev.html === nextHtml && !viewChanged) {
        return { changed: false, viewChanged: false };
      }

      if (!prev || viewChanged) {
        container.innerHTML = nextHtml;
        if (resetScrollOnViewChange) {
          container.scrollTop = 0;
          container.scrollLeft = 0;
        }
      } else {
        morphChildren(container, nextHtml, { preserveActiveSelect });
      }

      snapshots.set(key, { html: nextHtml, viewKey });
      return { changed: true, viewChanged };
    },
    reset(key) {
      if (key) snapshots.delete(key);
      else snapshots.clear();
    },
  };
}
