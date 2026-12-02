/** ApprovalCard molecule displaying frozen proposal, Approve/Reject actions, receipt, and redacted trace. */

import { createBadge } from '../atoms/badge.js';
import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { createCitationCard } from './citationCard.js';

export function createApprovalCard({
  run,
  canDecide,
  onApprove,
  onReject,
  onLoadTrace,
}) {
  const card = el('div', 'card');
  const top = el('div', 'row');
  top.appendChild(el('span', 'mono', `Run: ${run.run_id}`));
  top.appendChild(createBadge(`run: ${run.status}`, run.status));
  if (run.payment_id) top.appendChild(createBadge(`payment: ${run.payment_id}`));
  if (run.action) top.appendChild(createBadge(`action: ${run.action.status}`, run.action.status));
  card.appendChild(top);

  if (run.user_message) {
    card.appendChild(el('p', 'hint', `Query: ${run.user_message}`));
  }

  if (run.result) {
    card.appendChild(el('p', '', run.result.answer));
    for (const c of run.result.citations || []) {
      card.appendChild(createCitationCard(c));
    }
  } else if (run.error) {
    card.appendChild(el('p', 'hint', `Error [${run.error.code}]: ${run.error.message}`));
  }

  if (run.action) {
    const act = run.action;
    const actMeta = el('div', 'quote-box');
    actMeta.appendChild(el('div', 'mono', `Action ID: ${act.action_id} | Type: ${act.type}`));
    actMeta.appendChild(el('div', '', `Reason: ${act.reason}`));
    actMeta.appendChild(el('div', 'mono', `SHA-256 Hash: ${act.payload_hash}`));
    card.appendChild(actMeta);

    if (canDecide && act.status === 'pending_approval') {
      const btnRow = el('div', 'row');
      btnRow.style.marginTop = '0.6rem';
      btnRow.appendChild(
        createButton('Approve Follow-up', {
          variant: 'primary',
          onClick: () => onApprove(run.run_id, act),
        })
      );
      btnRow.appendChild(
        createButton('Reject Proposal', {
          variant: 'danger',
          onClick: () => onReject(run.run_id, act),
        })
      );
      card.appendChild(btnRow);
    }

    if (act.receipt) {
      card.appendChild(el('pre', 'mono', `Receipt: ${JSON.stringify(act.receipt, null, 2)}`));
    }
    if (act.error) {
      card.appendChild(el('p', 'hint', `Action Error [${act.error.code}]: ${act.error.message}`));
    }
  }

  const traceWrap = el('div', '');
  traceWrap.style.marginTop = '0.6rem';
  const traceContainer = el('div', '');
  const toggleBtn = createButton('Inspect Redacted Trace & Guardrails', {
    onClick: async () => {
      if (traceContainer.childElementCount > 0) {
        clearChildren(traceContainer);
        return;
      }
      const events = await onLoadTrace(run.run_id);
      const ul = el('ul', 'trace-list');
      for (const ev of events) {
        const li = el('li', 'trace-entry');
        li.appendChild(el('div', 'mono', `#${ev.sequence} ${ev.type} @ ${ev.at}`));
        li.appendChild(el('div', 'mono', JSON.stringify(ev.data)));
        ul.appendChild(li);
      }
      traceContainer.appendChild(ul);
    },
  });
  traceWrap.appendChild(toggleBtn);
  traceWrap.appendChild(traceContainer);
  card.appendChild(traceWrap);

  return card;
}
