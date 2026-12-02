/** Admin-only PaymentCrudPanel organism: Create, Read, Update, Delete payments. */

import { createBadge } from '../atoms/badge.js';
import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { attachValidationListeners, validateFormFields } from '../atoms/input.js';
import { createFormField } from '../molecules/formField.js';

export function createPaymentCrudPanel({ apiFetch, setStatus }) {
  const root = el('div', 'grid-2');
  const formCard = el('div', 'card');
  const tableCard = el('div', 'card');

  const formTitle = el('h2', '', 'Create Payment');
  formCard.appendChild(formTitle);

  const form = document.createElement('form');
  form.noValidate = true;

  const pidField = createFormField({
    id: 'pay-crud-id',
    name: 'payment_id',
    label: 'Payment ID (optional on create)',
    hint: 'Leave blank to auto-generate, or specify e.g. pay_cust_01.',
    pattern: '[A-Za-z0-9_-]{1,64}',
    identifier: true,
    errorText: 'Use 1-64 ASCII letters, digits, _ or -.',
  });

  const customerField = createFormField({
    id: 'pay-crud-customer',
    name: 'customer_user_id',
    label: 'Customer Name',
    required: true,
    options: [{ value: '', label: '-- Loading customers --' }],
    errorText: 'Select a customer.',
  });

  const purposeField = createFormField({
    id: 'pay-crud-purpose',
    name: 'purpose',
    label: 'Purpose',
    required: true,
    options: [
      { value: 'Logistic', label: 'Logistic' },
      { value: 'Transportation', label: 'Transportation' },
      { value: 'Staffing', label: 'Staffing' },
      { value: 'Vendor Settlement', label: 'Vendor Settlement' },
      { value: 'Infrastructure', label: 'Infrastructure' },
      { value: 'Consulting', label: 'Consulting' },
    ],
  });

  const forWhoField = createFormField({
    id: 'pay-crud-for-who',
    name: 'for_who_user_id',
    label: 'For Who (Customer)',
    required: true,
    options: [{ value: '', label: '-- Loading customers --' }],
    errorText: 'Select a recipient customer.',
  });

  const statusField = createFormField({
    id: 'pay-crud-status',
    name: 'status',
    label: 'Payment Status',
    required: true,
    options: [
      { value: 'initialised', label: 'initialised' },
      { value: 'held', label: 'held' },
      { value: 'queued', label: 'queued' },
      { value: 'running', label: 'running' },
      { value: 'succeeded', label: 'succeeded' },
      { value: 'failed', label: 'failed' },
      { value: 'result', label: 'result' },
    ],
  });

  const descField = createFormField({
    id: 'pay-crud-desc',
    name: 'description',
    label: 'Description (Current Payment Status Details)',
    textarea: true,
    maxLength: 4000,
  });

  const btnRow = el('div', 'row');
  const submitBtn = createButton('Create Payment', { type: 'submit', variant: 'primary' });
  const resetBtn = createButton('Cancel Edit', {
    onClick: () => exitEditMode(),
  });
  resetBtn.hidden = true;
  btnRow.appendChild(submitBtn);
  btnRow.appendChild(resetBtn);

  form.appendChild(pidField.wrap);
  form.appendChild(customerField.wrap);
  form.appendChild(purposeField.wrap);
  form.appendChild(forWhoField.wrap);
  form.appendChild(statusField.wrap);
  form.appendChild(descField.wrap);
  form.appendChild(btnRow);
  attachValidationListeners(form);
  formCard.appendChild(form);

  // Table Card
  const tHeadRow = el('div', 'row');
  tHeadRow.style.justifyContent = 'space-between';
  tHeadRow.appendChild(el('h2', '', 'Tenant Payments (CRUD)'));
  const refreshBtn = createButton('Refresh');
  tHeadRow.appendChild(refreshBtn);
  tableCard.appendChild(tHeadRow);

  const tableWrapper = el('div', 'table-wrapper');
  tableWrapper.tabIndex = 0;
  tableWrapper.setAttribute('role', 'region');
  tableWrapper.setAttribute('aria-label', 'Payment records');
  tableCard.appendChild(tableWrapper);

  root.appendChild(formCard);
  root.appendChild(tableCard);

  let editingPaymentId = null;

  function exitEditMode() {
    editingPaymentId = null;
    formTitle.textContent = 'Create Payment';
    submitBtn.textContent = 'Create Payment';
    resetBtn.hidden = true;
    pidField.control.disabled = false;
    pidField.control.value = '';
    descField.control.value = '';
    statusField.control.value = 'initialised';
  }

  function enterEditMode(p) {
    editingPaymentId = p.payment_id;
    formTitle.textContent = `Edit Payment: ${p.payment_id}`;
    submitBtn.textContent = 'Save Changes';
    resetBtn.hidden = false;
    pidField.control.value = p.payment_id;
    pidField.control.disabled = true;
    customerField.control.value = p.customer_user_id;
    purposeField.control.value = p.purpose;
    forWhoField.control.value = p.for_who_user_id;
    statusField.control.value = p.status;
    descField.control.value = p.description || '';
    customerField.control.focus();
  }

  function populateSelect(selectEl, opts) {
    const prev = selectEl.value;
    clearChildren(selectEl);
    if (!opts.length) {
      const o = document.createElement('option');
      o.value = '';
      o.textContent = '-- No registered customers in tenant yet --';
      selectEl.appendChild(o);
      return;
    }
    for (const opt of opts) {
      const o = document.createElement('option');
      o.value = opt.value;
      o.textContent = opt.label;
      selectEl.appendChild(o);
    }
    if (prev && opts.some((x) => x.value === prev)) {
      selectEl.value = prev;
    }
  }

  async function loadDropdowns() {
    const [custResp, metaResp] = await Promise.all([
      apiFetch('/v1/users/customers'),
      apiFetch('/v1/payments/meta'),
    ]);
    if (custResp.status === 200 && custResp.data) {
      const opts = custResp.data.customers.map((c) => ({
        value: c.user_id,
        label: `${c.display_name} (${c.email})`,
      }));
      populateSelect(customerField.control, opts);
      populateSelect(forWhoField.control, opts);
    }
    if (metaResp.status === 200 && metaResp.data) {
      populateSelect(
        purposeField.control,
        metaResp.data.purposes.map((x) => ({ value: x, label: x }))
      );
      populateSelect(
        statusField.control,
        metaResp.data.statuses.map((x) => ({ value: x, label: x }))
      );
    }
  }

  async function loadPaymentsTable() {
    const { status, data } = await apiFetch('/v1/payments');
    clearChildren(tableWrapper);
    if (status !== 200 || !data) {
      tableWrapper.appendChild(el('p', 'hint', 'Unable to load payments.'));
      return;
    }
    if (!data.payments.length) {
      tableWrapper.appendChild(el('p', 'hint', 'No payments created yet. Register a customer and create a payment on the left.'));
      return;
    }

    const table = document.createElement('table');
    const thead = document.createElement('thead');
    const hr = document.createElement('tr');
    for (const h of ['Payment ID', 'Customer', 'Purpose', 'For Who', 'Status', 'Description', 'Actions']) {
      hr.appendChild(el('th', '', h));
    }
    thead.appendChild(hr);
    table.appendChild(thead);

    const tbody = document.createElement('tbody');
    for (const p of data.payments) {
      const tr = document.createElement('tr');
      const th = el('th', 'mono', p.payment_id);
      tr.appendChild(th);

      const tdCust = el('td', '', p.customer_name);
      tdCust.dataset.label = 'Customer';
      tr.appendChild(tdCust);

      const tdPurp = el('td', '', p.purpose);
      tdPurp.dataset.label = 'Purpose';
      tr.appendChild(tdPurp);

      const tdFor = el('td', '', p.for_who_name);
      tdFor.dataset.label = 'For Who';
      tr.appendChild(tdFor);

      const tdStat = el('td', '');
      tdStat.dataset.label = 'Status';
      tdStat.appendChild(createBadge(p.status, p.status));
      tr.appendChild(tdStat);

      const tdDesc = el('td', '', p.description || '-');
      tdDesc.dataset.label = 'Description';
      tr.appendChild(tdDesc);

      const tdAct = el('td', '');
      tdAct.dataset.label = 'Actions';
      const actRow = el('div', 'row');
      actRow.appendChild(createButton('Edit', { onClick: () => enterEditMode(p) }));
      actRow.appendChild(
        createButton('Delete', {
          variant: 'danger',
          onClick: async () => {
            const resp = await apiFetch(`/v1/payments/${encodeURIComponent(p.payment_id)}`, {
              method: 'DELETE',
            });
            if (resp.status === 200) {
              setStatus(`Deleted payment ${p.payment_id}.`);
              if (editingPaymentId === p.payment_id) exitEditMode();
              await loadPaymentsTable();
            } else {
              setStatus(resp.data?.error?.message || `Delete failed (HTTP ${resp.status}).`);
            }
          },
        })
      );
      tdAct.appendChild(actRow);
      tr.appendChild(tdAct);
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    tableWrapper.appendChild(table);
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!validateFormFields(form)) return;
    if (!customerField.control.value || !forWhoField.control.value) {
      setStatus('A registered customer must exist in this tenant before creating a payment.');
      return;
    }

    submitBtn.disabled = true;
    try {
      if (editingPaymentId) {
        const { status, data } = await apiFetch(`/v1/payments/${encodeURIComponent(editingPaymentId)}`, {
          method: 'PUT',
          body: JSON.stringify({
            customer_user_id: customerField.control.value,
            purpose: purposeField.control.value,
            for_who_user_id: forWhoField.control.value,
            status: statusField.control.value,
            description: descField.control.value.trim(),
          }),
        });
        if (status === 200) {
          setStatus(`Updated payment ${editingPaymentId}.`);
          exitEditMode();
          await loadPaymentsTable();
        } else {
          setStatus(data?.detail?.message || data?.error?.message || `Update failed (HTTP ${status}).`);
        }
      } else {
        const payload = {
          customer_user_id: customerField.control.value,
          purpose: purposeField.control.value,
          for_who_user_id: forWhoField.control.value,
          status: statusField.control.value,
          description: descField.control.value.trim(),
        };
        const customId = pidField.control.value.trim();
        if (customId) payload.payment_id = customId;
        const { status, data } = await apiFetch('/v1/payments', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        if (status === 201) {
          setStatus(`Created payment ${data.payment.payment_id} (${data.payment.status}).`);
          exitEditMode();
          await loadPaymentsTable();
        } else {
          setStatus(data?.detail?.message || data?.error?.message || `Create failed (HTTP ${status}).`);
        }
      }
    } finally {
      submitBtn.disabled = false;
    }
  });

  refreshBtn.addEventListener('click', () => refresh());

  async function refresh() {
    await loadDropdowns();
    await loadPaymentsTable();
  }

  return { element: root, refresh };
}
