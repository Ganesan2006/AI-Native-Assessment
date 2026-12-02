/** Top-level SPA controller managing JWT session, auth routing, and approval modal dialog. */

import { el } from '../atoms/dom.js';
import { renderAuthPanel } from '../organisms/authPanel.js';
import { renderDashboard } from '../templates/dashboardLayout.js';

const TOKEN_KEY = 'payment_support_jwt_or_token';

const appRoot = document.getElementById('app-root');
const sessionBadge = document.getElementById('session-badge');
const logoutBtn = document.getElementById('logout-btn');
const liveStatus = document.getElementById('live-status');

const decisionDialog = document.getElementById('decision-dialog');
const dlgTitle = document.getElementById('decision-dialog-title');
const dlgLead = document.getElementById('decision-dialog-lead');
const dlgActionId = document.getElementById('dlg-action-id');
const dlgPaymentId = document.getElementById('dlg-payment-id');
const dlgReason = document.getElementById('dlg-reason');
const dlgHash = document.getElementById('dlg-hash');
const dlgComment = document.getElementById('dlg-comment');
const dlgConfirmBtn = document.getElementById('dlg-confirm-btn');

let activeToken = sessionStorage.getItem(TOKEN_KEY) || '';
let cleanupDashboard = null;
let pendingDecision = null;

function setStatus(text) {
  liveStatus.textContent = text;
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (activeToken) {
    headers.set('Authorization', `Bearer ${activeToken}`);
  }
  if (options.body && !(options.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const resp = await fetch(path, { ...options, headers });
  let data = null;
  try {
    data = await resp.json();
  } catch (_) {
    data = null;
  }
  return { status: resp.status, data };
}

function openDecisionModal(decision, runId, action, onDone) {
  pendingDecision = { decision, runId, action, onDone };
  dlgTitle.textContent = decision === 'approve' ? 'Confirm Follow-up Approval' : 'Confirm Proposal Rejection';
  dlgLead.textContent =
    decision === 'approve'
      ? 'Approving dispatches the durable worker to create an idempotent external follow-up.'
      : 'Rejecting marks this proposal rejected and notifies the customer without external side effects.';
  dlgConfirmBtn.textContent = decision === 'approve' ? 'Approve & Execute' : 'Reject Proposal';
  dlgConfirmBtn.className = decision === 'approve' ? 'primary' : 'danger';
  dlgActionId.textContent = action.action_id;
  dlgPaymentId.textContent = action.payment_id;
  dlgReason.textContent = action.reason;
  dlgHash.textContent = action.payload_hash;
  dlgComment.value = '';
  decisionDialog.showModal();
}

decisionDialog.addEventListener('close', async () => {
  const choice = decisionDialog.returnValue;
  decisionDialog.returnValue = '';
  const ctx = pendingDecision;
  pendingDecision = null;
  if (choice !== 'confirm' || !ctx) return;

  const endpoint = ctx.decision === 'approve' ? 'approve' : 'reject';
  const { status, data } = await apiFetch(
    `/v1/runs/${encodeURIComponent(ctx.runId)}/${endpoint}`,
    {
      method: 'POST',
      body: JSON.stringify({
        action_id: ctx.action.action_id,
        payload_hash: ctx.action.payload_hash,
        comment: dlgComment.value.trim(),
      }),
    }
  );
  if (status === 200 || status === 202) {
    setStatus(`Action ${ctx.action.action_id} ${ctx.decision}d (HTTP ${status}).`);
  } else {
    setStatus(data?.error?.message || `Decision failed (HTTP ${status}).`);
  }
  if (ctx.onDone) await ctx.onDone();
});

async function bootstrap() {
  if (cleanupDashboard) {
    cleanupDashboard();
    cleanupDashboard = null;
  }

  if (activeToken) {
    const me = await apiFetch('/v1/auth/me');
    if (me.status === 200 && me.data) {
      const user = me.data;
      sessionBadge.textContent = `${user.display_name} (${user.role} | ${user.tenant_id})`;
      sessionBadge.className = 'badge badge-ok';
      logoutBtn.hidden = false;
      cleanupDashboard = renderDashboard(appRoot, {
        user,
        apiFetch,
        setStatus,
        openDecisionModal,
      });
      return;
    }
    activeToken = '';
    sessionStorage.removeItem(TOKEN_KEY);
  }

  sessionBadge.textContent = 'Not signed in';
  sessionBadge.className = 'badge';
  logoutBtn.hidden = true;

  const tenantsResp = await apiFetch('/v1/tenants');
  const tenants = tenantsResp.status === 200 && tenantsResp.data ? tenantsResp.data.tenants : [];
  renderAuthPanel(appRoot, {
    tenants,
    apiFetch,
    setStatus,
    onAuthenticated: async (token) => {
      activeToken = token;
      sessionStorage.setItem(TOKEN_KEY, token);
      await bootstrap();
    },
  });
}

logoutBtn.addEventListener('click', () => {
  activeToken = '';
  sessionStorage.removeItem(TOKEN_KEY);
  setStatus('Signed out.');
  bootstrap();
});

bootstrap().catch((err) => {
  appRoot.appendChild(el('p', 'error-msg', `Initialization error: ${err.message}`));
});
