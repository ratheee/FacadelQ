// Thin wrapper over the backend REST API.
async function request(method, url, body, isForm = false) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opts.body = body;
    else { opts.body = JSON.stringify(body); opts.headers['Content-Type'] = 'application/json'; }
  }
  const res = await fetch(url, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* not JSON */ }
    const err = new Error(detail);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const api = {
  catalog: () => request('GET', '/api/catalog'),
  health: () => request('GET', '/api/health'),
  listProjects: (ids) => request('GET', `/api/projects?ids=${encodeURIComponent(ids.join(','))}`),
  createProject: (name) => request('POST', '/api/projects', { name }),
  createSample: () => request('POST', '/api/sample'),
  getProject: (id) => request('GET', `/api/projects/${id}`),
  saveProject: (p) => request('PUT', `/api/projects/${p.id}`, p),
  deleteProject: (id) => request('DELETE', `/api/projects/${id}`),
  upload: (id, files) => {
    const fd = new FormData();
    for (const f of files) fd.append('files', f);
    return request('POST', `/api/projects/${id}/media`, fd, true);
  },
  redetect: (id, vid) => request('POST', `/api/projects/${id}/views/${vid}/detect`),
  estimate: (id, did) => request('GET', `/api/projects/${id}/estimate?design=${did}`),
  imageUrl: (id, vid) => `/api/projects/${id}/views/${vid}/image`,
  renderUrl: (id, vid, did, v) => `/api/projects/${id}/views/${vid}/render?design=${did}&v=${v}`,
  reportUrl: (id, did) => `/api/projects/${id}/report.pdf?design=${did}`,
};
