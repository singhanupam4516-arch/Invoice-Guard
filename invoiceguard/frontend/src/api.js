const BASE = (import.meta.env.VITE_API_URL || "").replace(/\/$/, "");
let accessCode = "";

// Each browser gets a random ID, and the server keeps that visitor's invoices apart from everyone else's.
const KEY = "invoiceguard-visitor";
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
const remember = (id) => { try { localStorage.setItem(KEY, id); } catch { /* private mode: the ID lasts until the tab closes */ } return id; };
let visitorId = (() => { try { return localStorage.getItem(KEY); } catch { return null; } })() || remember(newId());

export const startFresh = () => { visitorId = remember(newId()); };
const identity = () => ({ "X-Access-Code": accessCode, "X-Visitor-Id": visitorId });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export const setAccessCode = (code) => { accessCode = code; };

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(BASE + path, { ...options, headers: { ...options.headers, ...identity() } });
  } catch {
    throw new Error("The server did not respond. Check that the backend is running.");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "The request was not accepted. Check what you entered.");
  return body;
}

const post = (path, data) =>
  request(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data || {}) });

// A free server sleeps when idle. Keep asking until it answers, for up to two minutes.
async function wake() {
  const giveUp = Date.now() + 120000;
  for (;;) {
    try {
      return await request("/api/health");
    } catch (error) {
      if (Date.now() > giveUp) throw error;
      await wait(3000);
    }
  }
}

// Opened from a click, so the tab is created first. Otherwise the browser would block it as a pop-up.
async function openFile(id) {
  const tab = window.open("", "_blank");
  try {
    const response = await fetch(`${BASE}/api/invoices/${id}/file`, { headers: identity() });
    if (!response.ok) throw new Error("The PDF could not be opened. Reload the page and try again.");
    const url = URL.createObjectURL(await response.blob());
    if (tab) tab.location = url;
    else window.location = url;
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (error) {
    tab?.close();
    throw error;
  }
}

export const api = {
  wake,
  openFile,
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

// Follow a run live. This uses fetch and not EventSource, because EventSource cannot send the visitor ID header.
export function followRun(id, getLastSeq, { onEvent, onStep, onDone, onError }) {
  const stop = new AbortController();

  async function readOnce() {
    const response = await fetch(`${BASE}/api/invoices/${id}/events?after=${getLastSeq()}`, { headers: identity(), signal: stop.signal });
    if (response.status === 404) throw Object.assign(new Error("Invoice not found."), { final: true });
    if (!response.ok) throw new Error("The live updates stopped.");
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return false;
      buffer += value;
      const messages = buffer.split("\n\n");
      buffer = messages.pop(); // the last piece may be half a message
      for (const message of messages) {
        const type = message.match(/^event: (.*)$/m)?.[1];
        const data = message.match(/^data: (.*)$/m)?.[1];
        if (!data) continue;
        if (type === "done") return true;
        if (type === "step") onStep(JSON.parse(data).step);
        else onEvent(JSON.parse(data));
      }
    }
  }

  (async () => {
    while (!stop.signal.aborted) {
      try {
        if (await readOnce()) { if (!stop.signal.aborted) onDone(); return; }
      } catch (error) {
        if (stop.signal.aborted) return;
        if (error.final) { onError(error); return; }
      }
      await wait(1500); // the connection dropped: carry on from the last event
    }
  })();
  return () => stop.abort();
}
