// chrome.storage.local, or localStorage when the page is opened outside the
// extension (handy for testing the settings page in a normal tab).
const ext = typeof chrome !== "undefined" && chrome.storage && chrome.storage.local;

export async function get(keys) {
  if (ext) return chrome.storage.local.get(keys);
  const out = {};
  for (const k of keys) { const v = localStorage.getItem("jobdesk:" + k); if (v !== null) out[k] = JSON.parse(v); }
  return out;
}

export async function set(obj) {
  if (ext) return chrome.storage.local.set(obj);
  for (const [k, v] of Object.entries(obj)) localStorage.setItem("jobdesk:" + k, JSON.stringify(v));
}

export const DEFAULTS = {
  settings: { jobDesk: true, jobDeskUrl: "http://127.0.0.1:8000" },
};
