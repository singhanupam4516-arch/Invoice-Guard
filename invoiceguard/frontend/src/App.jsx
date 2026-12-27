import { useCallback, useEffect, useState } from "react";
import { api, setAccessCode, startFresh } from "./api.js";
import Detail from "./Detail.jsx";
import Queue from "./Queue.jsx";
import Start from "./Start.jsx";

const readHash = () => window.location.hash.match(/^#\/invoice\/([a-f0-9]+)$/)?.[1] || null;

export default function App() {
  const [selected, setSelected] = useState(readHash);
  const [invoices, setInvoices] = useState([]);
  const [health, setHealth] = useState(null);
  const [error, setError] = useState("");
  const [slow, setSlow] = useState(false);

  const refresh = useCallback(
    () => api.invoices().then((list) => { setInvoices(list); setError(""); }).catch((e) => setError(e.message)), []);

  useEffect(() => {
    const onHash = () => setSelected(readHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => setSlow(true), 2500);
    api.wake()
      .then((h) => { setHealth(h); refresh(); })
      .catch((e) => setError(e.message))
      .finally(() => { clearTimeout(timer); setSlow(false); });
    return () => clearTimeout(timer);
  }, [refresh]);

  const busy = invoices.some((i) => i.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(refresh, 2000);
    return () => clearInterval(timer);
  }, [busy, refresh]);

  const open = (id) => { window.location.hash = id ? `/invoice/${id}` : "/"; };
  const started = ({ id }) => { refresh(); open(id); };
  const clear = () => { startFresh(); setInvoices([]); refresh(); };

  return (
    <div className={selected ? "app has-selection" : "app"}>
      <header className="topbar">
        <a href="#/" className="brand"><span className="slips" aria-hidden="true"><i /><i /><i /></span>InvoiceGuard</a>
        {health && (
          <p className="mode">
            {health.provider === "demo" ? "Demo mode, no AI model connected" : `${health.provider}: ${health.model}`}
            {health.storage === "memory" && ". Data clears on restart"}
          </p>
        )}
        {health?.needs_code && (
          <label className="code">Access code <input type="password" autoComplete="off" onChange={(e) => setAccessCode(e.target.value)} /></label>
        )}
      </header>
      {error && <p className="notice" role="alert">{error}</p>}
      <div className="columns">
        <Queue invoices={invoices} selected={selected} onOpen={open} />
        <main>
          {slow && (
            <div className="waking" role="status">
              <h2>Waking up the server</h2>
              <p>It sleeps when nobody is using it. This usually takes about a minute, and the page continues by itself.</p>
              <div className="waking-bar" aria-hidden="true" />
            </div>
          )}
          {selected
            ? health && <Detail key={selected} id={selected} onChange={refresh} />
            : <Start ready={Boolean(health)} demo={health?.provider === "demo"} hasInvoices={invoices.length > 0} onStarted={started} onClear={clear} />}
        </main>
      </div>
    </div>
  );
}
