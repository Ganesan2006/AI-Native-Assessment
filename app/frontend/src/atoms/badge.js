/** Status badge atom (text + semantic border/color class). */

export function badgeClassForStatus(status) {
  if (['succeeded', 'completed', 'active', 'result', 'paid'].includes(status)) {
    return 'badge badge-ok';
  }
  if (['failed', 'rejected', 'superseded'].includes(status)) {
    return 'badge badge-err';
  }
  return 'badge badge-warn';
}

export function createBadge(text, status = '') {
  const span = document.createElement('span');
  span.className = status ? badgeClassForStatus(status) : 'badge';
  span.textContent = text;
  return span;
}
