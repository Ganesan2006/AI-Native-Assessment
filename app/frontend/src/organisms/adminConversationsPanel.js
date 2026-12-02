/** AdminConversationsPanel organism: Read-only customer dropdown & chat transcript viewer. */

import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { createChatMessage } from '../molecules/chatMessage.js';
import { createFormField } from '../molecules/formField.js';

export function createAdminConversationsPanel({ apiFetch }) {
  const card = el('div', 'card');
  const topRow = el('div', 'row');
  topRow.style.justifyContent = 'space-between';
  topRow.appendChild(el('h2', '', 'Customer Conversations (Read-Only)'));
  const refreshBtn = createButton('Refresh');
  topRow.appendChild(refreshBtn);
  card.appendChild(topRow);

  card.appendChild(
    el('div', 'status-banner', 'Read-Only Inspection Mode: Admins can view customer-agent chats to prevent misinterpretation; replies cannot be spoofed here.')
  );

  const custSelect = createFormField({
    id: 'admin-conv-customer',
    name: 'user_id',
    label: 'Select Customer',
    options: [{ value: '', label: '-- Select a customer --' }],
  });
  card.appendChild(custSelect.wrap);

  const feed = el('div', 'chat-feed');
  card.appendChild(feed);

  async function loadConversation(userId) {
    clearChildren(feed);
    if (!userId) {
      feed.appendChild(el('p', 'hint', 'Choose a customer from the dropdown above to inspect their conversation with the agent.'));
      return;
    }
    const { status, data } = await apiFetch(`/v1/chat/history?user_id=${encodeURIComponent(userId)}`);
    if (status !== 200 || !data) {
      feed.appendChild(el('p', 'hint', `Unable to load conversation (HTTP ${status}).`));
      return;
    }
    if (!data.messages.length) {
      feed.appendChild(el('p', 'hint', 'This customer has not started any chat messages yet.'));
      return;
    }
    for (const m of data.messages) {
      feed.appendChild(createChatMessage(m));
    }
  }

  custSelect.control.addEventListener('change', () => {
    loadConversation(custSelect.control.value);
  });

  async function refresh() {
    const prev = custSelect.control.value;
    const { status, data } = await apiFetch('/v1/chat/customers');
    clearChildren(custSelect.control);
    const placeholder = document.createElement('option');
    placeholder.value = '';
    placeholder.textContent = '-- Select a customer --';
    custSelect.control.appendChild(placeholder);

    if (status === 200 && data?.customers) {
      for (const c of data.customers) {
        const opt = document.createElement('option');
        opt.value = c.user_id;
        opt.textContent = `${c.display_name} (${c.email})`;
        custSelect.control.appendChild(opt);
      }
      if (prev && data.customers.some((c) => c.user_id === prev)) {
        custSelect.control.value = prev;
      }
    }
    await loadConversation(custSelect.control.value);
  }

  refreshBtn.addEventListener('click', refresh);

  return { element: card, refresh };
}
