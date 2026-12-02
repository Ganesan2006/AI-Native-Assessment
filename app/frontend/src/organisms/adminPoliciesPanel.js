/** AdminPoliciesPanel organism: Upload PDF/DOC/DOCX/MD/TXT/JSON, view & edit RAG entries synced with Qdrant. */

import { createBadge } from '../atoms/badge.js';
import { createButton } from '../atoms/button.js';
import { clearChildren, el } from '../atoms/dom.js';
import { attachValidationListeners, validateFormFields } from '../atoms/input.js';
import { createFormField } from '../molecules/formField.js';

function slugifyFilename(name) {
  const stem = String(name || '').replace(/\.[^.]+$/, '');
  const slug = stem.replace(/[^A-Za-z0-9_-]+/g, '-').replace(/^-+|-+$/g, '');
  return slug || 'uploaded-policy';
}

export function createAdminPoliciesPanel({ apiFetch, setStatus }) {
  const root = el('div', 'grid-2');
  const leftCol = el('div', '');
  const listCard = el('div', 'card');

  // --- Card 1: Multi-format Policy File Upload (.pdf, .doc, .docx, .md, .txt, .json) ---
  const uploadCard = el('div', 'card');
  uploadCard.appendChild(el('h2', '', 'Upload Policy File to Qdrant RAG'));
  uploadCard.appendChild(
    el('p', 'hint', 'Supported formats: .pdf, .doc, .docx, .md, .txt, .json (max 5 MB).')
  );

  const uploadForm = document.createElement('form');
  uploadForm.noValidate = true;

  const fileWrap = el('div', 'field');
  const fileLabel = el('label', '', 'Policy Document File');
  fileLabel.htmlFor = 'pol-upload-file';
  const fileInput = document.createElement('input');
  fileInput.id = 'pol-upload-file';
  fileInput.name = 'file';
  fileInput.type = 'file';
  fileInput.accept = '.pdf,.doc,.docx,.md,.txt,.json';
  fileInput.required = true;
  fileInput.className = 'upload-input';
  const fileErr = el('span', 'error-msg', 'Select a .pdf, .doc, .docx, .md, .txt, or .json file.');
  fileWrap.appendChild(fileLabel);
  fileWrap.appendChild(fileInput);
  fileWrap.appendChild(fileErr);

  const upDocIdField = createFormField({
    id: 'up-doc-id',
    name: 'document_id',
    label: 'Document ID (optional, auto from filename)',
    pattern: '[A-Za-z0-9_-]+',
    identifier: true,
    errorText: 'Alphanumeric, underscore, or hyphen only.',
  });
  const upVerField = createFormField({
    id: 'up-version',
    name: 'version',
    label: 'Version',
    type: 'number',
    required: true,
    errorText: 'Enter version >= 1.',
  });
  upVerField.control.min = '1';
  upVerField.control.value = '1';

  const upTitleField = createFormField({
    id: 'up-title',
    name: 'title',
    label: 'Title (optional)',
  });
  const upAuthField = createFormField({
    id: 'up-authority',
    name: 'authority',
    label: 'Authority',
    required: true,
    options: [
      { value: 'policy', label: 'policy (indexed & retrieved)' },
      { value: 'reference', label: 'reference (excluded from RAG)' },
      { value: 'untrusted', label: 'untrusted (blocked from RAG)' },
    ],
  });
  const upStatusField = createFormField({
    id: 'up-status',
    name: 'status',
    label: 'Status',
    required: true,
    options: [
      { value: 'active', label: 'active' },
      { value: 'superseded', label: 'superseded' },
    ],
  });
  const uploadBtn = createButton('Upload, Parse & Sync Qdrant', { type: 'submit', variant: 'primary' });

  fileInput.addEventListener('change', () => {
    const f = fileInput.files?.[0];
    if (!f) return;
    if (!upDocIdField.control.value.trim()) {
      upDocIdField.control.value = slugifyFilename(f.name);
    }
    if (!upTitleField.control.value.trim()) {
      upTitleField.control.value = slugifyFilename(f.name).replace(/[-_]+/g, ' ');
    }
  });

  uploadForm.appendChild(fileWrap);
  uploadForm.appendChild(upDocIdField.wrap);
  uploadForm.appendChild(upVerField.wrap);
  uploadForm.appendChild(upTitleField.wrap);
  uploadForm.appendChild(upAuthField.wrap);
  uploadForm.appendChild(upStatusField.wrap);
  uploadForm.appendChild(uploadBtn);
  attachValidationListeners(uploadForm);
  uploadCard.appendChild(uploadForm);

  // --- Card 2: Manual Create / Full Document Edit ---
  const formCard = el('div', 'card');
  const formHeading = el('h2', '', 'Add / Edit Policy Document (Qdrant Sync)');
  formCard.appendChild(formHeading);
  const form = document.createElement('form');
  form.noValidate = true;

  const docIdField = createFormField({
    id: 'pol-doc-id',
    name: 'document_id',
    label: 'Document ID',
    required: true,
    pattern: '[A-Za-z0-9_-]+',
    identifier: true,
    errorText: 'Alphanumeric, underscore, or hyphen only.',
  });
  const verField = createFormField({
    id: 'pol-version',
    name: 'version',
    label: 'Version',
    type: 'number',
    required: true,
    errorText: 'Enter version >= 1.',
  });
  verField.control.min = '1';
  verField.control.value = '1';

  const titleField = createFormField({
    id: 'pol-title',
    name: 'title',
    label: 'Title',
    required: true,
    errorText: 'Title is required.',
  });
  const authField = createFormField({
    id: 'pol-authority',
    name: 'authority',
    label: 'Authority',
    required: true,
    options: [
      { value: 'policy', label: 'policy (indexed & retrieved)' },
      { value: 'reference', label: 'reference (excluded from RAG)' },
      { value: 'untrusted', label: 'untrusted (blocked from RAG)' },
    ],
  });
  const statusField = createFormField({
    id: 'pol-status',
    name: 'status',
    label: 'Status',
    required: true,
    options: [
      { value: 'active', label: 'active' },
      { value: 'superseded', label: 'superseded' },
    ],
  });
  const contentField = createFormField({
    id: 'pol-content',
    name: 'content',
    label: 'Policy Text',
    textarea: true,
    required: true,
    errorText: 'Policy content is required.',
  });

  const btnRow = el('div', 'row');
  const saveBtn = createButton('Save & Sync to Qdrant', { type: 'submit', variant: 'primary' });
  const cancelEditBtn = createButton('Cancel Edit');
  cancelEditBtn.hidden = true;
  btnRow.appendChild(saveBtn);
  btnRow.appendChild(cancelEditBtn);

  form.appendChild(docIdField.wrap);
  form.appendChild(verField.wrap);
  form.appendChild(titleField.wrap);
  form.appendChild(authField.wrap);
  form.appendChild(statusField.wrap);
  form.appendChild(contentField.wrap);
  form.appendChild(btnRow);
  attachValidationListeners(form);
  formCard.appendChild(form);

  leftCol.appendChild(uploadCard);
  leftCol.appendChild(formCard);

  // --- Right Column: View Every Policy & Edit Individual RAG Entries ---
  const headRow = el('div', 'row');
  headRow.style.justifyContent = 'space-between';
  headRow.appendChild(el('h2', '', 'Tenant Policy & Qdrant RAG Entries'));
  const refreshBtn = createButton('Refresh');
  headRow.appendChild(refreshBtn);
  listCard.appendChild(headRow);

  const summaryBar = el('div', 'row');
  summaryBar.style.marginBottom = '0.75rem';
  listCard.appendChild(summaryBar);

  const docsList = el('div', '');
  listCard.appendChild(docsList);

  root.appendChild(leftCol);
  root.appendChild(listCard);

  let editingDoc = null;
  const expandedDocs = new Set();

  function setDocEditMode(doc) {
    editingDoc = doc;
    if (doc) {
      formHeading.textContent = `Editing Policy: ${doc.document_id} v${doc.version}`;
      docIdField.control.value = doc.document_id;
      docIdField.control.readOnly = true;
      verField.control.value = String(doc.version);
      verField.control.readOnly = true;
      titleField.control.value = doc.title;
      authField.control.value = doc.authority;
      statusField.control.value = doc.status;
      contentField.control.value = doc.content;
      saveBtn.textContent = 'Update Policy & Sync Qdrant';
      cancelEditBtn.hidden = false;
      formCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } else {
      formHeading.textContent = 'Add / Edit Policy Document (Qdrant Sync)';
      docIdField.control.readOnly = false;
      verField.control.readOnly = false;
      form.reset();
      verField.control.value = '1';
      saveBtn.textContent = 'Save & Sync to Qdrant';
      cancelEditBtn.hidden = true;
    }
  }

  cancelEditBtn.addEventListener('click', () => setDocEditMode(null));

  function renderChunkEntry(d, ch) {
    const cBox = el('div', 'rag-chunk-box');
    const cHead = el('div', 'row');
    cHead.style.justifyContent = 'space-between';

    const metaRow = el('div', 'row');
    metaRow.appendChild(el('strong', 'mono', `RAG Entry #${ch.chunk_number}`));
    metaRow.appendChild(
      createBadge(
        ch.indexed_in_qdrant ? 'Qdrant Indexed' : 'Not in Qdrant',
        ch.indexed_in_qdrant ? 'active' : 'failed'
      )
    );
    metaRow.appendChild(el('span', 'mono hint', `point: ${ch.qdrant_point_id.slice(0, 12)}…`));
    cHead.appendChild(metaRow);

    const editChunkBtn = createButton('Edit RAG Entry');
    cHead.appendChild(editChunkBtn);
    cBox.appendChild(cHead);

    const textView = el('div', 'rag-chunk-text', ch.chunk_text);
    cBox.appendChild(textView);

    const editorWrap = el('div', '');
    editorWrap.hidden = true;
    const ta = document.createElement('textarea');
    ta.value = ch.chunk_text;
    ta.style.width = '100%';
    ta.style.marginTop = '0.4rem';
    const editorActions = el('div', 'row');
    editorActions.style.marginTop = '0.4rem';
    const saveChunkBtn = createButton('Save RAG Entry & Re-index', { variant: 'primary' });
    const cancelChunkBtn = createButton('Cancel');
    editorActions.appendChild(saveChunkBtn);
    editorActions.appendChild(cancelChunkBtn);
    editorWrap.appendChild(ta);
    editorWrap.appendChild(editorActions);
    cBox.appendChild(editorWrap);

    editChunkBtn.addEventListener('click', () => {
      ta.value = ch.chunk_text;
      textView.hidden = true;
      editChunkBtn.hidden = true;
      editorWrap.hidden = false;
      ta.focus();
    });

    cancelChunkBtn.addEventListener('click', () => {
      editorWrap.hidden = true;
      textView.hidden = false;
      editChunkBtn.hidden = false;
    });

    saveChunkBtn.addEventListener('click', async () => {
      const updatedText = ta.value.trim();
      if (!updatedText) {
        setStatus('RAG chunk text cannot be empty.');
        return;
      }
      saveChunkBtn.disabled = true;
      try {
        const resp = await apiFetch(
          `/v1/policies/${encodeURIComponent(d.document_id)}/${d.version}/chunks/${ch.chunk_number}`,
          {
            method: 'PATCH',
            body: JSON.stringify({ chunk_text: updatedText }),
          }
        );
        if (resp.status === 200) {
          expandedDocs.add(`${d.document_id}:v${d.version}`);
          setStatus(`Updated RAG entry #${ch.chunk_number} of ${d.document_id} v${d.version} & synced Qdrant.`);
          await refresh();
        } else {
          setStatus(resp.data?.error?.message || `Chunk update failed (HTTP ${resp.status}).`);
        }
      } finally {
        saveChunkBtn.disabled = false;
      }
    });

    return cBox;
  }

  async function refresh() {
    const { status, data } = await apiFetch('/v1/policies');
    clearChildren(summaryBar);
    clearChildren(docsList);
    if (status !== 200 || !data) {
      docsList.appendChild(el('p', 'hint', 'Unable to load policies.'));
      return;
    }

    const totalChunks = data.policies.reduce((acc, p) => acc + (p.chunks?.length || 0), 0);
    summaryBar.appendChild(createBadge(`Tenant: ${data.tenant_id}`, 'active'));
    summaryBar.appendChild(createBadge(`Documents: ${data.policies.length}`, 'active'));
    summaryBar.appendChild(
      createBadge(`Qdrant Vectors: ${data.qdrant_point_count ?? totalChunks}`, 'active')
    );

    if (data.policies.length === 0) {
      docsList.appendChild(el('p', 'hint', 'No policy entries yet. Upload a document or add one on the left.'));
      return;
    }

    for (const d of data.policies) {
      const docKey = `${d.document_id}:v${d.version}`;
      const box = el('div', 'quote-box');
      const row = el('div', 'row');
      row.appendChild(el('strong', 'mono', `${d.document_id} v${d.version}`));
      row.appendChild(createBadge(d.status, d.status));
      row.appendChild(createBadge(`authority: ${d.authority}`, d.authority === 'policy' ? 'active' : 'failed'));
      const chunks = Array.isArray(d.chunks) ? d.chunks : [];
      row.appendChild(createBadge(`${chunks.length} RAG ${chunks.length === 1 ? 'entry' : 'entries'}`, 'queued'));
      box.appendChild(row);
      box.appendChild(el('div', '', d.title));

      const actionRow = el('div', 'row');
      actionRow.style.marginTop = '0.45rem';

      const editDocBtn = createButton('Edit Document', {
        onClick: () => setDocEditMode(d),
      });

      const toggleStatus = d.status === 'active' ? 'superseded' : 'active';
      const toggleBtn = createButton(`Mark ${toggleStatus}`, {
        onClick: async () => {
          const resp = await apiFetch(
            `/v1/policies/${encodeURIComponent(d.document_id)}/${d.version}`,
            { method: 'PATCH', body: JSON.stringify({ status: toggleStatus }) }
          );
          if (resp.status === 200) {
            setStatus(`Updated ${d.document_id} v${d.version} to ${toggleStatus} & synced Qdrant.`);
            await refresh();
          }
        },
      });

      const isExpanded = expandedDocs.has(docKey) || chunks.length <= 1;
      const chunksWrap = el('div', 'rag-chunks-list');
      chunksWrap.hidden = !isExpanded;
      for (const ch of chunks) {
        chunksWrap.appendChild(renderChunkEntry(d, ch));
      }

      const toggleChunksBtn = createButton(
        isExpanded ? `Hide RAG Entries (${chunks.length})` : `View / Edit RAG Entries (${chunks.length})`,
        {
          onClick: () => {
            if (chunksWrap.hidden) {
              expandedDocs.add(docKey);
              chunksWrap.hidden = false;
              toggleChunksBtn.textContent = `Hide RAG Entries (${chunks.length})`;
            } else {
              expandedDocs.delete(docKey);
              chunksWrap.hidden = true;
              toggleChunksBtn.textContent = `View / Edit RAG Entries (${chunks.length})`;
            }
          },
        }
      );

      let confirmDelete = false;
      const deleteBtn = createButton('Delete', {
        variant: 'danger',
        onClick: async () => {
          if (!confirmDelete) {
            confirmDelete = true;
            deleteBtn.textContent = 'Confirm Delete';
            setTimeout(() => {
              confirmDelete = false;
              deleteBtn.textContent = 'Delete';
            }, 3500);
            return;
          }
          const resp = await apiFetch(
            `/v1/policies/${encodeURIComponent(d.document_id)}/${d.version}`,
            { method: 'DELETE' }
          );
          if (resp.status === 200) {
            if (editingDoc && editingDoc.document_id === d.document_id && editingDoc.version === d.version) {
              setDocEditMode(null);
            }
            setStatus(`Deleted ${d.document_id} v${d.version} and removed Qdrant vectors.`);
            await refresh();
          } else {
            setStatus(resp.data?.error?.message || `Delete failed (HTTP ${resp.status}).`);
          }
        },
      });

      actionRow.appendChild(editDocBtn);
      actionRow.appendChild(toggleBtn);
      actionRow.appendChild(toggleChunksBtn);
      actionRow.appendChild(deleteBtn);
      box.appendChild(actionRow);
      box.appendChild(chunksWrap);
      docsList.appendChild(box);
    }
  }

  uploadForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = fileInput.files?.[0];
    if (!f) {
      fileInput.classList.add('user-invalid-fallback');
      setStatus('Please choose a PDF, DOC/DOCX, MD, TXT, or JSON policy file.');
      return;
    }
    fileInput.classList.remove('user-invalid-fallback');
    if (!validateFormFields(uploadForm)) return;

    const fd = new FormData();
    fd.append('file', f);
    if (upDocIdField.control.value.trim()) fd.append('document_id', upDocIdField.control.value.trim());
    fd.append('version', String(Number(upVerField.control.value || 1)));
    if (upTitleField.control.value.trim()) fd.append('title', upTitleField.control.value.trim());
    fd.append('authority', upAuthField.control.value);
    fd.append('status', upStatusField.control.value);

    uploadBtn.disabled = true;
    try {
      const { status, data } = await apiFetch('/v1/policies/upload', {
        method: 'POST',
        body: fd,
      });
      if (status === 201 && data) {
        const names = (data.policies || []).map((p) => `${p.document_id} v${p.version}`).join(', ');
        for (const p of data.policies || []) {
          expandedDocs.add(`${p.document_id}:v${p.version}`);
        }
        uploadForm.reset();
        upVerField.control.value = '1';
        setStatus(`Uploaded & synced to Qdrant RAG (${data.uploaded_count} doc: ${names}).`);
        await refresh();
      } else {
        setStatus(data?.error?.message || `Upload failed (HTTP ${status}).`);
      }
    } finally {
      uploadBtn.disabled = false;
    }
  });

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!validateFormFields(form)) return;
    saveBtn.disabled = true;
    try {
      const isEditing = Boolean(editingDoc);
      const url = isEditing
        ? `/v1/policies/${encodeURIComponent(editingDoc.document_id)}/${editingDoc.version}`
        : '/v1/policies';
      const method = isEditing ? 'PUT' : 'POST';
      const payload = isEditing
        ? {
            title: titleField.control.value.trim(),
            authority: authField.control.value,
            status: statusField.control.value,
            content: contentField.control.value.trim(),
          }
        : {
            document_id: docIdField.control.value.trim(),
            version: Number(verField.control.value),
            title: titleField.control.value.trim(),
            authority: authField.control.value,
            status: statusField.control.value,
            content: contentField.control.value.trim(),
          };
      const { status, data } = await apiFetch(url, {
        method,
        body: JSON.stringify(payload),
      });
      if ((status === 200 || status === 201) && data) {
        expandedDocs.add(`${data.policy.document_id}:v${data.policy.version}`);
        setStatus(
          `${isEditing ? 'Updated' : 'Saved'} ${data.policy.document_id} v${data.policy.version} and synced Qdrant.`
        );
        setDocEditMode(null);
        await refresh();
      } else {
        setStatus(data?.error?.message || `Save failed (HTTP ${status}).`);
      }
    } finally {
      saveBtn.disabled = false;
    }
  });

  refreshBtn.addEventListener('click', refresh);

  return { element: root, refresh };
}
