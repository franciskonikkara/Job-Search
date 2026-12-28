// Runs on the Job Desk dashboard only (127.0.0.1:8000). Tells the dashboard
// the extension is installed, and passes its "Autofill application" clicks on.
document.documentElement.dataset.jobdeskExtension = chrome.runtime.getManifest().version;
window.addEventListener("message", e => {
  if (e.source !== window || !e.data || e.data.source !== "jobdesk-page") return;
  if (e.data.type === "open-autofill" && Number.isInteger(e.data.pickId) && /^https?:\/\//.test(e.data.url || "")) {
    chrome.runtime.sendMessage({ type: "open-autofill", pickId: e.data.pickId, url: e.data.url });
  }
});
