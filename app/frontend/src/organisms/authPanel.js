/** AuthPanel organism: Login (Customer/Admin), Customer Sign-up, and Assessment Token tabs. */

import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { attachValidationListeners, validateFormFields } from '../atoms/input.js';
import { createFormField } from '../molecules/formField.js';

export function renderAuthPanel(container, { tenants, apiFetch, setStatus, onAuthenticated }) {
  clearChildren(container);
  const wrap = el('div', 'auth-wrap card');

  // Accessible Tablist
  const tablist = el('div', 'tablist');
  tablist.setAttribute('role', 'tablist');
  tablist.setAttribute('aria-label', 'Authentication methods');

  const loginTab = createButton('Sign In', { type: 'button' });
  const signupTab = createButton('Customer Sign Up', { type: 'button' });
  const tokenTab = createButton('API Token', { type: 'button' });
  for (const [idx, t] of [loginTab, signupTab, tokenTab].entries()) {
    t.setAttribute('role', 'tab');
    t.id = `auth-tab-${idx}`;
    t.setAttribute('aria-selected', idx === 0 ? 'true' : 'false');
    tablist.appendChild(t);
  }
  wrap.appendChild(tablist);

  const loginPanel = el('div', '');
  loginPanel.setAttribute('role', 'tabpanel');
  loginPanel.setAttribute('aria-labelledby', loginTab.id);

  const signupPanel = el('div', '');
  signupPanel.setAttribute('role', 'tabpanel');
  signupPanel.setAttribute('aria-labelledby', signupTab.id);
  signupPanel.hidden = true;

  const tokenPanel = el('div', '');
  tokenPanel.setAttribute('role', 'tabpanel');
  tokenPanel.setAttribute('aria-labelledby', tokenTab.id);
  tokenPanel.hidden = true;

  function selectTab(activeIdx) {
    const tabs = [loginTab, signupTab, tokenTab];
    const panels = [loginPanel, signupPanel, tokenPanel];
    tabs.forEach((t, i) => {
      const sel = i === activeIdx;
      t.setAttribute('aria-selected', sel ? 'true' : 'false');
      panels[i].hidden = !sel;
    });
  }
  loginTab.addEventListener('click', () => selectTab(0));
  signupTab.addEventListener('click', () => selectTab(1));
  tokenTab.addEventListener('click', () => selectTab(2));

  // --- 1. Sign In Form (Customer or Admin) ---
  const loginForm = document.createElement('form');
  loginForm.noValidate = true;
  loginForm.setAttribute('aria-label', 'User and Admin Sign In');
  loginForm.appendChild(el('h2', '', 'Login (Customer or Admin)'));
  loginForm.appendChild(
    el('p', 'hint', 'Backend authenticates credentials, verifies role, and issues a tenant-scoped JWT session.')
  );

  const loginEmail = createFormField({
    id: 'login-email',
    name: 'email',
    label: 'Email',
    type: 'email',
    required: true,
    autocomplete: 'username',
    identifier: true,
    errorText: 'Enter a valid email address.',
  });
  const loginPw = createFormField({
    id: 'login-password',
    name: 'password',
    label: 'Password',
    type: 'password',
    required: true,
    autocomplete: 'current-password',
    errorText: 'Password is required.',
  });
  const loginShowBtn = createButton('Show password', {
    onClick: () => {
      const show = loginPw.control.type === 'password';
      loginPw.control.type = show ? 'text' : 'password';
      loginShowBtn.setAttribute('aria-pressed', show ? 'true' : 'false');
      loginShowBtn.textContent = show ? 'Hide password' : 'Show password';
    },
  });
  loginShowBtn.setAttribute('aria-pressed', 'false');
  loginPw.wrap.appendChild(loginShowBtn);

  const loginSubmit = createButton('Sign In', { type: 'submit', variant: 'primary' });
  loginForm.appendChild(loginEmail.wrap);
  loginForm.appendChild(loginPw.wrap);
  loginForm.appendChild(loginSubmit);
  attachValidationListeners(loginForm);

  loginForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!validateFormFields(loginForm)) return;
    loginSubmit.disabled = true;
    try {
      const { status, data } = await apiFetch('/v1/auth/login', {
        method: 'POST',
        body: JSON.stringify({
          email: loginEmail.control.value.trim(),
          password: loginPw.control.value,
        }),
      });
      if (status === 200 && data?.access_token) {
        setStatus(`Signed in as ${data.user.display_name} (${data.user.role} / ${data.user.tenant_id}).`);
        onAuthenticated(data.access_token);
      } else {
        setStatus(data?.detail?.message || data?.error?.message || `Login failed (HTTP ${status}).`);
      }
    } finally {
      loginSubmit.disabled = false;
    }
  });
  loginPanel.appendChild(loginForm);

  // --- 2. Customer Sign Up Form ---
  const signupForm = document.createElement('form');
  signupForm.noValidate = true;
  signupForm.setAttribute('aria-label', 'Customer Registration');
  signupForm.appendChild(el('h2', '', 'Customer Sign Up'));
  signupForm.appendChild(
    el('p', 'hint', 'Create a customer account under your company tenant. Admins are provisioned via CLI.')
  );

  const tenantOpts = (tenants || []).map((t) => ({ value: t.tenant_id, label: `${t.tenant_name} (${t.tenant_id})` }));
  const regTenant = createFormField({
    id: 'reg-tenant',
    name: 'tenant_id',
    label: 'Company / Tenant',
    required: true,
    options: tenantOpts.length ? tenantOpts : [{ value: 'atlas', label: 'Atlas' }, { value: 'boreal', label: 'Boreal' }],
  });
  const regName = createFormField({
    id: 'reg-name',
    name: 'display_name',
    label: 'Customer Full Name',
    required: true,
    autocomplete: 'name',
    errorText: 'Enter your name.',
  });
  const regEmail = createFormField({
    id: 'reg-email',
    name: 'email',
    label: 'Email',
    type: 'email',
    required: true,
    autocomplete: 'email',
    identifier: true,
    errorText: 'Enter a valid email address.',
  });
  const regPw = createFormField({
    id: 'reg-password',
    name: 'password',
    label: 'Password (min 6 characters)',
    type: 'password',
    required: true,
    autocomplete: 'new-password',
    errorText: 'Enter at least 6 characters.',
  });
  regPw.control.minLength = 6;
  const regSubmit = createButton('Create Customer Account', { type: 'submit', variant: 'primary' });
  signupForm.appendChild(regTenant.wrap);
  signupForm.appendChild(regName.wrap);
  signupForm.appendChild(regEmail.wrap);
  signupForm.appendChild(regPw.wrap);
  signupForm.appendChild(regSubmit);
  attachValidationListeners(signupForm);

  signupForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!validateFormFields(signupForm)) return;
    regSubmit.disabled = true;
    try {
      const { status, data } = await apiFetch('/v1/auth/register', {
        method: 'POST',
        body: JSON.stringify({
          tenant_id: regTenant.control.value,
          display_name: regName.control.value.trim(),
          email: regEmail.control.value.trim(),
          password: regPw.control.value,
        }),
      });
      if (status === 201 && data?.access_token) {
        setStatus(`Registered ${data.user.display_name} (${data.user.tenant_id}).`);
        onAuthenticated(data.access_token);
      } else {
        setStatus(data?.detail?.message || data?.error?.message || `Sign up failed (HTTP ${status}).`);
      }
    } finally {
      regSubmit.disabled = false;
    }
  });
  signupPanel.appendChild(signupForm);

  // --- 3. Local Assessment API Token Tab ---
  const tokForm = document.createElement('form');
  tokForm.noValidate = true;
  tokForm.appendChild(el('h2', '', 'Local Assessment Bearer Token'));
  const tokPreset = createFormField({
    id: 'tok-preset',
    name: 'preset',
    label: 'Preset Token',
    options: [
      { value: '', label: '-- Choose assessment token --' },
      { value: 'atlas-reviewer-key', label: 'Atlas Reviewer (atlas-reviewer-key)' },
      { value: 'atlas-reader-key', label: 'Atlas Reader (atlas-reader-key)' },
      { value: 'boreal-reviewer-key', label: 'Boreal Reviewer (boreal-reviewer-key)' },
      { value: 'boreal-reader-key', label: 'Boreal Reader (boreal-reader-key)' },
    ],
  });
  const tokInput = createFormField({
    id: 'tok-value',
    name: 'token',
    label: 'Bearer Token',
    type: 'password',
    required: true,
    identifier: true,
    errorText: 'Enter a Bearer token.',
  });
  tokPreset.control.addEventListener('change', () => {
    if (tokPreset.control.value) tokInput.control.value = tokPreset.control.value;
  });
  const tokSubmit = createButton('Connect with Token', { type: 'submit', variant: 'primary' });
  tokForm.appendChild(tokPreset.wrap);
  tokForm.appendChild(tokInput.wrap);
  tokForm.appendChild(tokSubmit);
  attachValidationListeners(tokForm);
  tokForm.addEventListener('submit', (e) => {
    e.preventDefault();
    if (!validateFormFields(tokForm)) return;
    onAuthenticated(tokInput.control.value.trim());
  });
  tokenPanel.appendChild(tokForm);

  wrap.appendChild(loginPanel);
  wrap.appendChild(signupPanel);
  wrap.appendChild(tokenPanel);
  container.appendChild(wrap);
}
