import { useEffect, useRef, useState } from "react";
import { api } from "./api.js";

export default function Start({ ready, demo, hasInvoices, onStarted, onClear }) {
  const [samples, setSamples] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const input = useRef(null);

  useEffect(() => { if (ready) api.samples().then(setSamples).catch((e) => setError(e.message)); }, [ready]);

  async function run(action) {
    setBusy(true);
    setError("");
    try {
      onStarted(await action());
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  }

  return (
    <section className="start">
      <h1>Check a supplier invoice before you pay it</h1>
      <p className="lead">
        The invoice is compared with the purchase order and the goods received. If something is off, an agent
        looks for the reason in contracts and past bills, then asks you to decide.
      </p>
      <input ref={input} type="file" accept="application/pdf" hidden
        onChange={(e) => { const file = e.target.files[0]; e.target.value = ""; if (file) run(() => api.upload(file)); }} />
      <button className="primary" disabled={busy || !ready} onClick={() => input.current.click()}>Choose a PDF invoice</button>
      <span className="muted beside">{demo ? "Demo mode reads only the sample invoices, because no AI model is connected." : "Up to 2 MB and 5 pages. The PDF needs selectable text."}</span>
      {error && <p className="notice" role="alert">{error}</p>}

      <h2>Or run a sample</h2>
      <ul className="samples">
        {samples.map((s) => (
          <li key={s.file}>
            <button disabled={busy} onClick={() => run(() => api.runSample(s.file))}>
              <strong>{s.title}</strong><span>{s.hint}</span>
            </button>
          </li>
        ))}
      </ul>
      {ready && (
        <p className="muted">
          Only this browser can see the invoices you run. Running a sample twice flags the second one as a duplicate.
          {hasInvoices && <> <button className="plain" disabled={busy} onClick={onClear}>Start again with an empty list</button></>}
        </p>
      )}
    </section>
  );
}
