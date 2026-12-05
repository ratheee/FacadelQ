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

// Shrink large photos in the browser before upload: a 12 MP phone photo
// (5-10 MB) becomes ~2000 px / ~0.6 MB, which matters on mobile data. The
// server works at 1600 px anyway. Rotation from EXIF is applied first.
// Videos, small images and formats the browser can't decode are sent as-is.
const UPLOAD_MAX_SIDE = 2000;

async function shrinkImage(file) {
  if (!file.type.startsWith('image/') || file.size < 1.5e6) return file;
  try {
    const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' });
    const s = UPLOAD_MAX_SIDE / Math.max(bmp.width, bmp.height);
    if (s >= 1) { bmp.close(); return file; }
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(bmp.width * s);
    canvas.height = Math.round(bmp.height * s);
    canvas.getContext('2d').drawImage(bmp, 0, 0, canvas.width, canvas.height);
    bmp.close();
    const blob = await new Promise((res) => canvas.toBlob(res, 'image/jpeg', 0.92));
    if (!blob || blob.size >= file.size) return file;
    return new File([blob], file.name.replace(/\.[^.]+$/, '') + '.jpg', { type: 'image/jpeg' });
  } catch {
    return file; // e.g. HEIC in browsers without support - the server decodes it
  }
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
  upload: async (id, files) => {
    const fd = new FormData();
    for (const f of await Promise.all(files.map(shrinkImage))) fd.append('files', f);
    return request('POST', `/api/projects/${id}/media`, fd, true);
  },
  materialGuide: (id) => request('GET', `/api/projects/${id}/material-guide`),
  smartSelect: (id, vid, points, negative) =>
    request('POST', `/api/projects/${id}/views/${vid}/smart-select`, { points, negative }),
  redetect: (id, vid) => request('POST', `/api/projects/${id}/views/${vid}/detect`),
  estimate: (id, did) => request('GET', `/api/projects/${id}/estimate?design=${did}`),
  imageUrl: (id, vid) => `/api/projects/${id}/views/${vid}/image`,
  renderUrl: (id, vid, did, v) => `/api/projects/${id}/views/${vid}/render?design=${did}&v=${v}`,
  reportUrl: (id, did) => `/api/projects/${id}/report.pdf?design=${did}`,
};
