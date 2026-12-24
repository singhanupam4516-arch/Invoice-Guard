import { money } from "./format.js";

const show = (n) => (n == null ? "None" : n.toLocaleString("en-IN"));

export default function Compare({ rows, issues }) {
  const flagged = (item, ...codes) => (issues.some((i) => i.item_code === item && codes.includes(i.code)) ? "off" : undefined);
  return (
    <section>
      <h2>Three-way match</h2>
      <div className="table-scroll">
        <table className="match">
          <thead>
            <tr>
              <th scope="col" rowSpan="2">Item</th>
              <th scope="colgroup" colSpan="3" className="order">Ordered</th>
              <th scope="colgroup" colSpan="2" className="received">Received</th>
              <th scope="colgroup" colSpan="3" className="billed">Billed now</th>
            </tr>
            <tr>
              <th scope="col" className="order">Qty</th><th scope="col" className="order">Rate</th><th scope="col" className="order">GST</th>
              <th scope="col" className="received">Accepted</th><th scope="col" className="received">Billed before</th>
              <th scope="col" className="billed">Qty</th><th scope="col" className="billed">Rate</th><th scope="col" className="billed">GST</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, n) => (
              <tr key={n}>
                <th scope="row">{r.item_code}<span>{r.description}</span></th>
                <td className="order">{show(r.po_qty)}</td><td className="order">{money(r.po_rate)}</td><td className="order">{r.po_gst == null ? "" : `${r.po_gst}%`}</td>
                <td className="received">{show(r.accepted_qty)}</td><td className="received">{show(r.billed_qty)}</td>
                <td className="billed"><mark className={flagged(r.item_code, "QTY_ABOVE_RECEIVED", "QTY_ABOVE_PO", "ITEM_NOT_ON_PO")}>{show(r.invoice_qty)}</mark></td>
                <td className="billed"><mark className={flagged(r.item_code, "PRICE_ABOVE_PO")}>{money(r.invoice_rate)}</mark></td>
                <td className="billed"><mark className={flagged(r.item_code, "GST_RATE_MISMATCH")}>{r.invoice_gst}%</mark></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
