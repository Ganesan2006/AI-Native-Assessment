/** Button atom with explicit type="button" default to avoid accidental form submission. */

export function createButton(label, { type = 'button', variant = '', onClick = null, disabled = false } = {}) {
  const btn = document.createElement('button');
  btn.type = type;
  if (variant) btn.className = variant;
  btn.textContent = label;
  btn.disabled = Boolean(disabled);
  if (onClick) btn.addEventListener('click', onClick);
  return btn;
}
