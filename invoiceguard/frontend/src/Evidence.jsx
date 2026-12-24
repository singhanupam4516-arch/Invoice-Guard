const NAMES = {
  get_purchase_order: "Purchase order",
  get_goods_receipts: "Goods receipts",
  get_billing_history: "Earlier bills",
  get_vendor_profile: "Vendor record",
  search_contract: "Contract",
};
const label = (key) => key.replaceAll("_", " ");

function Value({ value }) {
  if (Array.isArray(value)) return <ul>{value.map((v, n) => <li key={n}><Value value={v} /></li>)}</ul>;
  if (value && typeof value === "object") {
    if (value.clause) return <><strong>Clause {value.clause}, {value.title}</strong><p>{value.text}</p></>;
    return <dl>{Object.entries(value).map(([k, v]) => <div key={k}><dt>{label(k)}</dt><dd><Value value={v} /></dd></div>)}</dl>;
  }
  return <>{String(value)}</>;
}

export default function Evidence({ items, used }) {
  return (
    <section>
      <h2>Evidence the agent collected</h2>
      {items.map((e) => {
        let result;
        try { result = JSON.parse(e.result); } catch { result = e.result; }
        return (
          <details key={e.id} className="evidence" open={e.tool === "search_contract" && used.includes(e.id)}>
            <summary><b>{e.id}</b> {NAMES[e.tool] || e.tool}{e.args.query && <span className="muted"> searched for “{e.args.query}”</span>}</summary>
            <Value value={result} />
          </details>
        );
      })}
    </section>
  );
}
