/** Единый клиент Django API для сайта и локальной разработки. */
const localApi = 'http://127.0.0.1:8000/api';
const isFileProtocol = window.location.protocol === 'file:';
const isLocalHost = ['localhost', '127.0.0.1'].includes(window.location.hostname);
const API_BASE_URL = isFileProtocol ? localApi : '/api';

function escapeHtml(value) {
  return String(value ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

async function apiRequest(path, params = {}, options = {}) {
  const url = new URL(`${API_BASE_URL}/${path}/`, window.location.href);
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') {
      url.searchParams.set(key, value);
    }
  });

  let response = await fetch(url, options);
  // При отдельном локальном сервере статики /api/ может вернуть HTML.
  if (isLocalHost && window.location.port !== '8000' &&
      (response.ok || response.status === 404) &&
      response.headers.get('Content-Type')?.includes('text/html')) {
    response = await fetch(`${localApi}/${path}/${url.search}`, options);
  }

  if (!response.ok) {
    const error = new Error(`API ${url.pathname}: ${response.status}`);
    error.status = response.status;
    throw error;
  }

  return response.json();
}

const EcoAPI = {
  BASE_URL: API_BASE_URL,
  getWaste: (params, options) => apiRequest('waste', params, options),
  getWasteItem: (id) => apiRequest(`waste/${encodeURIComponent(id)}`),
  getPoints: (params) => apiRequest('points', params),
};
