/** Customer ChatPanel organism: Customer payments overview + AI Support Chat frame. */

import { createBadge } from '../atoms/badge.js';
import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { attachValidationListeners, validateFormFields } from '../atoms/input.js';
import { createChatMessage } from '../molecules/chatMessage.js';
import { createFormField } from '../molecules/formField.js';

export function createChatPanel({ apiFetch, setStatus }) {
  const root = el('div', 'grid-2');
  const leftCol = el('div', '');
  const rightCol = el('div', '');

  // Left: Customer Payments List (created by Admin)
  const paymentsCard = el('div', 'card');
  paymentsCard.appendChild(el('h2', '', 'Your Payments'));
  paymentsCard.appendChild(
    el('p', 'hint', 'Payments managed by your tenant admin. Click a payment ID to inquire in chat.')
  );
  const paymentsList = el('div', '');
  paymentsCard.appendChild(paymentsList);
  leftCol.appendChild(paymentsCard);

  // Right: Chat Frame
  const chatCard = el('div', 'card');
  const headerRow = el('div', 'row');
  headerRow.style.justifyContent = 'space-between';
  headerRow.appendChild(el('h2', '', 'Support Chat with AI Agent'));
  const refreshBtn = createButton('Refresh Chat');
  headerRow.appendChild(refreshBtn);
  chatCard.appendChild(headerRow);

  const feed = el('div', 'chat-feed');
  feed.setAttribute('aria-live', 'polite');
  chatCard.appendChild(feed);

  const form = document.createElement('form');
  form.noValidate = true;
  const payField = createFormField({
    id: 'chat-payment-id',
    name: 'payment_id',
    label: 'Payment ID (optional)',
    hint: 'Select or enter a payment ID, or leave blank for general policy questions.',
    pattern: '[A-Za-z0-9_-]{1,64}',
    identifier: true,
    errorText: 'Payment ID must be 1-64 ASCII characters.',
  });
  const msgField = createFormField({
    id: 'chat-message',
    name: 'message',
    label: 'Message to Agent',
    textarea: true,
    required: true,
    maxLength: 12000,
    errorText: 'Please enter a message.',
  });
  const sendBtn = createButton('Send Message', { type: 'submit', variant: 'primary' });

  // IME-safe Enter to send (Shift+Enter for newline)
  msgField.control.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  form.appendChild(payField.wrap);
  form.appendChild(msgField.wrap);
  form.appendChild(sendBtn);
  attachValidationListeners(form);
  chatCard.appendChild(form);
  rightCol.appendChild(chatCard);

  root.appendChild(leftCol);
  root.appendChild(rightCol);

  let pollTimer = null;

  async function loadPayments() {
    const { status, data } = await apiFetch('/v1/payments');
    clearChildren(paymentsList);
    if (status !== 200 || !data?.payments?.length) {
      paymentsList.appendChild(el('p', 'hint', 'No payment records assigned to your account yet.'));
      return;
    }
    for (const p of data.payments) {
      const box = el('div', 'quote-box');
      const row = el('div', 'row');
      row.appendChild(el('strong', 'mono', p.payment_id));
      row.appendChild(createBadge(p.status, p.status));
      box.appendChild(row);
      box.appendChild(el('div', 'hint', `Purpose: ${p.purpose} | For: ${p.for_who_name}`));
      if (p.description) box.appendChild(el('div', '', p.description));
      const useBtn = createButton('Ask Agent About This Payment', {
        onClick: () => {
          payField.control.value = p.payment_id;
          if (!msgField.control.value.trim()) {
            msgField.control.value = `Please check the status of payment ${p.payment_id} and advise next steps.`;
          }
          msgField.control.focus();
        },
      });
      useBtn.style.marginTop = '0.4rem';
      box.appendChild(useBtn);
      paymentsList.appendChild(box);
    }
  }

  async function loadHistory() {
    const { status, data } = await apiFetch('/v1/chat/history');
    if (status !== 200 || !data) return;
    clearChildren(feed);
    if (!data.messages.length) {
      feed.appendChild(el('p', 'hint', 'Start a conversation below to check a payment or ask a company policy question.'));
      return;
    }
    let hasPendingRun = false;
    for (const m of data.messages) {
      feed.appendChild(createChatMessage(m));
      if (m.run && (m.run.status === 'queued' || m.run.status === 'running')) {
        hasPendingRun = true;
      }
      if (m.run?.action && ['approved', 'executing'].includes(m.run.action.status)) {
        hasPendingRun = true;
      }
    }
    feed.scrollTop = feed.scrollHeight;
    clearTimeout(pollTimer);
    if (hasPendingRun) {
      pollTimer = setTimeout(loadHistory, 700);
    }
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!validateFormFields(form)) return;
    const payload = { message: msgField.control.value.trim() };
    const pid = payField.control.value.trim();
    if (pid) payload.payment_id = pid;

    sendBtn.disabled = true;
    try {
      const { status, data } = await apiFetch('/v1/chat/messages', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      if (status === 200 || status === 202) {
        msgField.control.value = '';
        setStatus(`Message sent (run ${data.run_id}: ${data.status}). Agent is processing...`);
        await loadHistory();
      } else {
        setStatus(data?.error?.message || `Failed to send message (HTTP ${status}).`);
      }
    } finally {
      sendBtn.disabled = false;
    }
  });

  refreshBtn.addEventListener('click', () => {
    loadPayments();
    loadHistory();
  });

  async function refresh() {
    await Promise.all([loadPayments(), loadHistory()]);
  }

  function destroy() {
    clearTimeout(pollTimer);
  }

  return { element: root, refresh, destroy };
}
