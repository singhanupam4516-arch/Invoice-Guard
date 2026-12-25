import { useCallback, useEffect, useRef, useState } from "react";
import { api, followRun } from "./api.js";
import Compare from "./Compare.jsx";
import Evidence from "./Evidence.jsx";
import Review from "./Review.jsx";
import { money, STATUS, STEP, time } from "./format.js";

export default function Detail({ id, onChange }) {
  const [doc, setDoc] = useState(null);
  const [events, setEvents] = useState([]);
  const [step, setStep] = useState("");
  const [error, setError] = useState("");
  const [run, setRun] = useState(0); // goes up when the graph starts moving again
  const lastSeq = useRef(0);

  const load = useCallback(() => api.invoice(id).then(setDoc).catch((e) => setError(e.message)), [id]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => followRun(id, () => lastSeq.current, {
    onEvent: (event) => {
      if (event.seq <= lastSeq.current) return;
      lastSeq.current = event.seq;
      setEvents((all) => [...all, event]);
    },
    onStep: setStep,
    onError: (e) => setError(e.message),
    onDone: () => { setStep(""); load(); onChange(); },
  }), [id, run, load, onChange]);

  async function act(action) {
    setError("");
    try {
      await action();
      setDoc((d) => ({ ...d, status: "processing" }));
      setRun((n) => n + 1);
    } catch (e) {
      setError(e.message);
      load();
    }
  }

  if (!doc) return error ? (
    <div className="notice" role="alert">
      <p>{error} Invoices open only in the browser that ran them, and the demo server clears old ones.</p>
      <p><a href="#/">Go to the start page</a></p>
    </div>
  ) : <p className="muted pad">Opening the invoice</p>;
  const { invoice, status } = doc;

  return (
    <article className="detail">
      <a className="back" href="#/">All invoices</a>
      <header className="detail-head">
        <div>
          <h1>{invoice?.vendor_name || doc.filename}</h1>
          {invoice && <p className="muted">{invoice.invoice_number}, dated {invoice.invoice_date}, order {invoice.po_number || "not printed"}</p>}
        </div>
        <div className="detail-total">
          {invoice && <strong>{money(invoice.total)}</strong>}
          <span className={`status ${status}`}>{STATUS[status]}</span>
        </div>
      </header>
      {error && <p className="notice" role="alert">{error}</p>}
      {status === "failed" && (
        <div className="notice">
          <p>The run stopped before it finished. Completed steps are saved, so it continues from there.</p>
          <button className="primary" onClick={() => act(() => api.retry(id))}>Continue the run</button>
        </div>
      )}

      <div className="detail-body">
        <div className="detail-main">
          {(status === "awaiting_approval" || doc.decision) && <Review doc={doc} onDecide={(d) => act(() => api.decide(id, d))} />}
          {doc.comparison?.length > 0 && <Compare rows={doc.comparison} issues={doc.issues} />}
          {doc.email && (
            <section>
              <h2>Email draft for the vendor</h2>
              <div className="email"><strong>{doc.email.subject}</strong><p>{doc.email.body}</p></div>
              <p className="muted">Nothing has been sent. Copy it into your own email when you are happy with it.</p>
            </section>
          )}
          {doc.evidence?.length > 0 && <Evidence items={doc.evidence} used={doc.proposal?.evidence_ids || []} />}
          {!doc.comparison && status === "processing" && <p className="muted">Results appear here when the checks are done.</p>}
        </div>
        <aside>
          <h2>What happened</h2>
          <ol className="timeline" aria-live="polite">
            {events.map((e) => (
              <li key={e.seq} className={e.node}>
                <strong>{e.title}</strong>
                {e.detail && <p>{e.detail}</p>}
                <time dateTime={e.at}>{time(e.at)}</time>
              </li>
            ))}
            {status === "processing" && <li className="now"><strong>{STEP[step] || "Starting"}</strong></li>}
          </ol>
          <p><button className="plain" onClick={() => api.openFile(id).catch((e) => setError(e.message))}>Open the original PDF</button></p>
          <Checkpoints key={status} id={id} calls={doc.llm_calls} />
        </aside>
      </div>
    </article>
  );
}

function Checkpoints({ id, calls }) {
  const [list, setList] = useState(null);
  return (
    <details onToggle={(e) => e.target.open && !list && api.checkpoints(id).then(setList).catch(() => setList([]))}>
      <summary>Saved states</summary>
      <p className="muted">LangGraph saves after every step, so a run can stop and continue later. Model calls so far: {calls ?? 0}.</p>
      <ol className="checkpoints" reversed>
        {list?.map((c) => <li key={c.id}>{c.next.length ? `before ${c.next.join(", ")}` : "finished"}</li>)}
      </ol>
    </details>
  );
}
