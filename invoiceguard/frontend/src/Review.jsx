import { useState } from "react";
import { money } from "./format.js";

const LABEL = { pay: "Approve payment", hold: "Put on hold", reject: "Reject invoice" };
const ADVICE = { pay: "Agent recommends paying", hold: "Agent recommends a hold", reject: "Agent recommends rejecting" };
const DONE = { pay: "approved payment", hold: "put this on hold", reject: "rejected this" };

export default function Review({ doc, onDecide }) {
  const { proposal, issues, decision, allowed_actions: allowed, status } = doc;
  const [reviewer, setReviewer] = useState("");
  const [note, setNote] = useState("");
  // The reasoning often repeats a mismatch word for word. Show it once.
  const unmentioned = issues.filter((i) => !proposal?.reasoning.includes(i.message));
  const atRisk = Math.max(0, ...issues.map((i) => i.amount_at_risk));

  return (
    <section className="review">
      {proposal && (
        <>
          <h2>{ADVICE[proposal.action]}</h2>
          <p className="summary">{proposal.summary}</p>
          {proposal.reasoning !== proposal.summary && <p>{proposal.reasoning}</p>}
          {proposal.policy_note && <p className="policy">{proposal.policy_note}</p>}
          {proposal.evidence_ids.length > 0 && <p className="muted">Based on {proposal.evidence_ids.join(", ")}</p>}
        </>
      )}
      {unmentioned.length > 0 && (
        <ul className="issues">{unmentioned.map((i, n) => <li key={n}>{i.message}</li>)}</ul>
      )}
      {atRisk > 0 && <p>Largest amount in question: <strong>{money(atRisk)}</strong></p>}

      {status === "awaiting_approval" ? (
        <form onSubmit={(e) => { e.preventDefault(); onDecide({ action: e.nativeEvent.submitter.value, reviewer: reviewer.trim(), note: note.trim() }); }}>
          <label>Your name<input required minLength="2" maxLength="60" value={reviewer} onChange={(e) => setReviewer(e.target.value)} /></label>
          <label>Note for the record, optional<input maxLength="500" value={note} onChange={(e) => setNote(e.target.value)} /></label>
          <div className="actions">
            {allowed.map((a) => <button key={a} value={a} className={a === proposal?.action ? "primary" : "secondary"}>{LABEL[a]}</button>)}
          </div>
          {!allowed.includes("pay") && <p className="muted">Payment is not available for this type of mismatch.</p>}
        </form>
      ) : decision && (
        <p className="decided"><strong>{decision.reviewer}</strong> {DONE[decision.action]}{decision.note && `: ${decision.note}`}</p>
      )}
    </section>
  );
}
