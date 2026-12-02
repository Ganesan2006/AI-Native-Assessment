/** CitationCard molecule rendering document_id, version, and verbatim quote. */

import { el } from '../atoms/dom.js';

export function createCitationCard(citation) {
  const box = el('div', 'quote-box');
  box.appendChild(el('div', 'mono', `${citation.document_id} (v${citation.version})`));
  box.appendChild(el('div', '', `"${citation.quote}"`));
  return box;
}
