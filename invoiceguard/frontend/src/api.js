const BASE = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
let accessCode = "";

export const setAccessCode = (code) => { accessCode = code; };
export const fileUrl = (id) => `${BASE}/api/invoices/${id}/file`;

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(BASE + path, { ...options, headers: { ...options.headers, "X-Access-Code": accessCode } });
  } catch {
    throw new Error("The server did not respond. Check that the backend is running.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "The request was not accepted. Check what you entered.");
  return body;
}

const post = (path, data) =>
  request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data || {}) });

export const api = {
  health: () => request("/api/health"),
  invoices: () => request("/api/invoices"),
  invoice: (id) => request(`/api/invoices/${id}`),
  samples: () => request("/api/samples"),
  checkpoints: (id) => request(`/api/invoices/${id}/checkpoints`),
  runSample: (file) => post(`/api/samples/${file}`),
  decide: (id, decision) => post(`/api/invoices/${id}/decision`, decision),
  retry: (id) => post(`/api/invoices/${id}/retry`),
  upload: (file) => {
    const form = new FormData();
    form.append("file", file);
    return request("/api/invoices", { method: "POST", body: form });
  },
};

// Follow a run live. The browser reconnects by itself, so the caller must ignore repeated events.
export function followRun(id, after, { onEvent, onStep, onDone }) {
  const source = new EventSource(`${BASE}/api/invoices/${id}/events?after=${after}`);
  source.onmessage = (e) => onEvent(JSON.parse(e.data));
  source.addEventListener("step", (e) => onStep(JSON.parse(e.data).step));
  source.addEventListener("done", () => { source.close(); onDone(); });
  return () => source.close();
}
