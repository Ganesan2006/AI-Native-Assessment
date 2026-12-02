/** AdminApprovalsPanel organism: Pending approvals (Approve/Reject), all runs & redacted traces. */

import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { createApprovalCard } from '../molecules/approvalCard.js';

export function createAdminApprovalsPanel({ apiFetch, canDecide, openDecisionModal }) {
  const card = el('div', 'card');
  const topRow = el('div', 'row');
  topRow.style.justifyContent = 'space-between';
  topRow.appendChild(
    el('h2', '', canDecide ? 'Approvals Queue, Runs & System Traces' : 'Your Run History & Traces')
  );
  const refreshBtn = createButton('Refresh');
  topRow.appendChild(refreshBtn);
  card.appendChild(topRow);

  const listWrap = el('div', '');
  card.appendChild(listWrap);

  async function loadTrace(runId) {
    const { status, data } = await apiFetch(`/v1/runs/${encodeURIComponent(runId)}/trace`);
    if (status === 200 && data?.events) return data.events;
    return [];
  }

  async function refresh() {
    const { status, data } = await apiFetch('/v1/runs');
    clearChildren(listWrap);
    if (status !== 200 || !data) {
      listWrap.appendChild(el('p', 'hint', 'Unable to load runs.'));
      return;
    }
    if (!data.runs.length) {
      listWrap.appendChild(el('p', 'hint', 'No runs recorded yet.'));
      return;
    }
    for (const run of data.runs) {
      listWrap.appendChild(
        createApprovalCard({
          run,
          canDecide,
          onApprove: (runId, action) => openDecisionModal('approve', runId, action, refresh),
          onReject: (runId, action) => openDecisionModal('reject', runId, action, refresh),
          onLoadTrace: loadTrace,
        })
      );
    }
  }

  refreshBtn.addEventListener('click', refresh);

  return { element: card, refresh };
}
