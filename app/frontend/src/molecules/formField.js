/** FormField molecule: label -> hint -> control -> validation error. */

import { el } from '../atoms/dom.js';

export function createFormField({
  id,
  name,
  label,
  type = 'text',
  hint = '',
  errorText = '',
  required = false,
  pattern = '',
  maxLength = null,
  autocomplete = '',
  identifier = false,
  options = null, // for select: [{value, label}]
  textarea = false,
}) {
  const wrap = el('div', 'field');
  const lbl = el('label', '', label);
  lbl.setAttribute('for', id);
  if (required) {
    const star = el('span', '', ' *');
    star.setAttribute('aria-hidden', 'true');
    lbl.appendChild(star);
  }
  wrap.appendChild(lbl);

  let hintId = '';
  if (hint) {
    hintId = `${id}-hint`;
    const hintEl = el('span', 'hint', hint);
    hintEl.id = hintId;
    wrap.appendChild(hintEl);
  }

  let control;
  if (options !== null) {
    control = document.createElement('select');
    for (const opt of options) {
      const o = document.createElement('option');
      o.value = opt.value;
      o.textContent = opt.label;
      control.appendChild(o);
    }
  } else if (textarea) {
    control = document.createElement('textarea');
  } else {
    control = document.createElement('input');
    control.type = type;
  }

  control.id = id;
  control.name = name || id;
  if (required) control.required = true;
  if (pattern && control.tagName === 'INPUT') control.pattern = pattern;
  if (maxLength) control.maxLength = maxLength;
  if (autocomplete && control.tagName === 'INPUT') control.setAttribute('autocomplete', autocomplete);
  if (identifier && control.tagName === 'INPUT') {
    control.setAttribute('autocorrect', 'off');
    control.setAttribute('autocapitalize', 'none');
    control.spellcheck = false;
  }
  if (hintId) control.setAttribute('aria-describedby', hintId);

  const errId = `${id}-error`;
  if (errorText) {
    control.dataset.error = errId;
  }
  wrap.appendChild(control);

  if (errorText) {
    const errEl = el('div', 'error-msg', errorText);
    errEl.id = errId;
    wrap.appendChild(errEl);
  }

  return { wrap, control };
}
