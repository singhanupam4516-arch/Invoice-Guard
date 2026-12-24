import { money, STATUS } from "./format.js";

const ORDER = { awaiting_approval: 0, failed: 1, processing: 2 };

export default function Queue({ invoices, selected, onOpen }) {
  // Work that needs a person comes first. The server already sorts by newest.
  const sorted = [...invoices].sort((a, b) => (ORDER[a.status] ?? 3) - (ORDER[b.status] ?? 3));
  const waiting = invoices.filter((i) => i.status === "awaiting_approval").length;

  return (
    <nav className="queue" aria-label="Invoices">
      <div className="queue-head">
        <h2>{waiting ? `${waiting} waiting for you` : "Invoices"}</h2>
        <button className="plain" onClick={() => onOpen(null)}>Add invoice</button>
      </div>
      {!sorted.length && <p className="muted pad">Checked invoices will be listed here.</p>}
      <ul>
        {sorted.map((i) => (
          <li key={i.id}>
            <button className="row" aria-current={i.id === selected ? "true" : undefined} onClick={() => onOpen(i.id)}>
              <span className="row-name">{i.invoice?.vendor_name || i.filename}</span>
              <span className="muted">{i.invoice?.invoice_number || "Reading"}</span>
              <span>{money(i.invoice?.total)}</span>
              <span className={`status ${i.status}`}>{STATUS[i.status]}</span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  );
}
