let csrfToken = null;
let unauthorizedHandler = () => {};

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export const setCsrf = (token) => {
  csrfToken = token;
};

export const onUnauthorized = (handler) => {
  unauthorizedHandler = handler;
};

function describe(data, fallback) {
  if (!data || data.detail === undefined) return fallback;
  if (typeof data.detail === 'string') return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail.map((d) => `${(d.loc || []).slice(1).join('.')}: ${d.msg}`).join('; ');
  }
  return fallback;
}

export async function api(method, path, { json, form, query } = {}) {
  const headers = {};
  if (csrfToken && method !== 'GET') headers['X-CSRF-Token'] = csrfToken;
  let body;
  if (json !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(json);
  } else if (form) {
    body = form;
  }
  const url = query ? `${path}?${new URLSearchParams(query)}` : path;
  let response;
  try {
    response = await fetch(url, { method, headers, body, credentials: 'same-origin' });
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Check your connection.');
  }
  let data = null;
  if ((response.headers.get('content-type') || '').includes('application/json')) {
    data = await response.json().catch(() => null);
  }
  if (!response.ok) {
    if (response.status === 401 && path !== '/api/auth/login') unauthorizedHandler();
    throw new ApiError(response.status, describe(data, `Request failed (${response.status})`));
  }
  return data;
}
