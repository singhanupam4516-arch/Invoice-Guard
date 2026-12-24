import { useCallback, useEffect, useState } from "react";
import { api, setAccessCode } from "./api.js";
import Detail from "./Detail.jsx";
import Queue from "./Queue.jsx";
import Start from "./Start.jsx";

const readHash = () => window.location.hash.match(/^#\/invoice\/([a-f0-9]+)$/)?.[1] || null;

export default function App() {
  const [selected, setSelected] = useState(readHash);
  const [invoices, setInvoices] = useState([]);
  const [health, setHealth] = useState(null);
  const [error, setError] = useState("");

  const refresh = useCallback(
    () => api.invoices().then((list) => { setInvoices(list); setError(""); }).catch((e) => setError(e.message)), []);

  useEffect(() => {
    const onHash = () => setSelected(readHash());
    window.addEventListener("hashchange", onHash);
    api.health().then(setHealth).catch(() => {});
    refresh();
    return () => window.removeEventListener("hashchange", onHash);
  }, [refresh]);

  const busy = invoices.some((i) => i.status === "processing");
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(refresh, 2000);
    return () => clearInterval(timer);
  }, [busy, refresh]);

  const open = (id) => { window.location.hash = id ? `/invoice/${id}` : "/"; };
  const started = ({ id }) => { refresh(); open(id); };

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
          {selected
            ? <Detail key={selected} id={selected} onChange={refresh} />
            : <Start onStarted={started} />}
        </main>
      </div>
    </div>
  );
}
