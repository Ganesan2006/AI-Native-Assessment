/** Role-aware DashboardLayout template (Admin Dashboard vs Customer Dashboard). */

import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { createAdminApprovalsPanel } from '../organisms/adminApprovalsPanel.js';
import { createAdminConversationsPanel } from '../organisms/adminConversationsPanel.js';
import { createAdminPoliciesPanel } from '../organisms/adminPoliciesPanel.js';
import { createChatPanel } from '../organisms/chatPanel.js';
import { createPaymentCrudPanel } from '../organisms/paymentCrudPanel.js';

export function renderDashboard(container, { user, apiFetch, setStatus, openDecisionModal }) {
  clearChildren(container);
  const cleanupFns = [];
  const isAdminOrReviewer = Boolean(user.can_approve);

  const tablist = el('div', 'tablist');
  tablist.setAttribute('role', 'tablist');
  tablist.setAttribute('aria-label', isAdminOrReviewer ? 'Admin Dashboard Sections' : 'Customer Dashboard Sections');

  const specs = isAdminOrReviewer
    ? [
        { id: 'payments', label: 'Payments (CRUD)', create: () => createPaymentCrudPanel({ apiFetch, setStatus }) },
        { id: 'conversations', label: 'Customer Chats (Read-Only)', create: () => createAdminConversationsPanel({ apiFetch }) },
        { id: 'approvals', label: 'Approvals & Traces', create: () => createAdminApprovalsPanel({ apiFetch, canDecide: true, openDecisionModal }) },
        { id: 'policies', label: 'Policies & Qdrant', create: () => createAdminPoliciesPanel({ apiFetch, setStatus }) },
        { id: 'query', label: 'Submit AI Query', create: () => createChatPanel({ apiFetch, setStatus }) },
      ]
    : [
        { id: 'chat', label: 'Agent Support Chat', create: () => createChatPanel({ apiFetch, setStatus }) },
        { id: 'history', label: 'Own Request History & Traces', create: () => createAdminApprovalsPanel({ apiFetch, canDecide: false, openDecisionModal }) },
      ];

  const tabs = [];
  const panels = [];
  const instances = [];

  for (let i = 0; i < specs.length; i += 1) {
    const s = specs[i];
    const tabBtn = createButton(s.label, { type: 'button' });
    tabBtn.id = `dash-tab-${s.id}`;
    tabBtn.setAttribute('role', 'tab');
    tabBtn.setAttribute('aria-selected', i === 0 ? 'true' : 'false');
    tablist.appendChild(tabBtn);

    const instance = s.create();
    if (instance.destroy) cleanupFns.push(instance.destroy);

    const panel = el('div', '');
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', tabBtn.id);
    panel.hidden = i !== 0;
    panel.appendChild(instance.element);

    tabs.push(tabBtn);
    panels.push(panel);
    instances.push(instance);

    tabBtn.addEventListener('click', () => {
      tabs.forEach((t, idx) => {
        const active = idx === i;
        t.setAttribute('aria-selected', active ? 'true' : 'false');
        panels[idx].hidden = !active;
      });
      instance.refresh();
    });
  }

  container.appendChild(tablist);
  for (const p of panels) container.appendChild(p);

  // Load initial active tab immediately
  instances[0].refresh();

  return () => {
    for (const fn of cleanupFns) fn();
  };
}
