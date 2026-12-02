/** ChatMessage molecule displaying customer, agent, or system turns with grounded citations & action status. */

import { createBadge } from '../atoms/badge.js';
import { el } from '../atoms/dom.js';
import { createCitationCard } from './citationCard.js';

export function createChatMessage(msg) {
  const bubble = el('div', `chat-bubble ${msg.sender_role}`);
  const meta = el('div', 'chat-meta');
  const who = msg.sender_role === 'customer' ? 'Customer' : msg.sender_role === 'agent' ? 'Support Agent' : 'System Update';
  meta.appendChild(el('strong', '', who));
  if (msg.payment_id) {
    meta.appendChild(createBadge(`payment: ${msg.payment_id}`));
  }
  if (msg.created_at) {
    meta.appendChild(el('span', '', new Date(msg.created_at).toLocaleString()));
  }
  bubble.appendChild(meta);

  bubble.appendChild(el('div', '', msg.content));

  const run = msg.run;
  if (msg.sender_role === 'agent' && run && run.result) {
    const res = run.result;
    const tags = el('div', 'row');
    tags.style.marginTop = '0.45rem';
    tags.appendChild(createBadge(`route: ${res.route}`));
    if (res.payment_status) {
      tags.appendChild(createBadge(`status: ${res.payment_status}`, res.payment_status));
    }
    if (res.needs_human) {
      tags.appendChild(createBadge('needs human review', 'held'));
    }
    bubble.appendChild(tags);

    if (Array.isArray(res.citations) && res.citations.length > 0) {
      for (const c of res.citations) {
        bubble.appendChild(createCitationCard(c));
      }
    }

    if (run.action) {
      const actRow = el('div', 'row');
      actRow.style.marginTop = '0.5rem';
      actRow.appendChild(
        createBadge(`follow-up: ${run.action.status}`, run.action.status)
      );
      if (run.action.receipt && run.action.receipt.receipt_id) {
        actRow.appendChild(el('span', 'mono', `receipt: ${run.action.receipt.receipt_id}`));
      }
      bubble.appendChild(actRow);
    }
  }

  return bubble;
}
