/** Input validation & ARIA error sync atom (validate on blur/submit, clear on input). */

export function syncFieldError(input) {
  const valid = input.validity.valid;
  input.classList.toggle('user-invalid-fallback', !valid);
  input.setAttribute('aria-invalid', valid ? 'false' : 'true');
  const errorId = input.dataset.error;
  if (errorId) {
    const ids = (input.getAttribute('aria-describedby') || '')
      .split(/\s+/)
      .filter((x) => x && x !== errorId);
    if (!valid) ids.push(errorId);
    if (ids.length) input.setAttribute('aria-describedby', ids.join(' '));
    else input.removeAttribute('aria-describedby');
  }
  return valid;
}

export function attachValidationListeners(form) {
  for (const field of form.querySelectorAll('input, textarea, select')) {
    field.setAttribute('aria-invalid', 'false');
    field.addEventListener('blur', () => {
      if (field.value || field.required) syncFieldError(field);
    });
    field.addEventListener('input', () => {
      if (field.getAttribute('aria-invalid') === 'true') syncFieldError(field);
    });
  }
}

export function validateFormFields(form) {
  let firstInvalid = null;
  for (const field of form.querySelectorAll('input, textarea, select')) {
    if (!syncFieldError(field) && !firstInvalid) {
      firstInvalid = field;
    }
  }
  if (firstInvalid) firstInvalid.focus();
  return !firstInvalid;
}
