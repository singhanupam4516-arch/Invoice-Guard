const rupees = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });
export const money = (n) => (n == null ? "" : rupees.format(n));
export const time = (iso) => new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export const STATUS = {
  processing: "Checking",
  awaiting_approval: "Needs your decision",
  posted: "Posted",
  on_hold: "On hold",
  rejected: "Rejected",
  failed: "Stopped",
};

export const STEP = {
  extract: "Reading the invoice",
  validate: "Checking the arithmetic",
  match: "Comparing with our records",
  investigate: "Agent is thinking",
  tools: "Looking things up",
  propose: "Writing a recommendation",
  approve: "Getting your decision ready",
  post: "Posting to the ledger",
  close: "Closing the invoice",
  draft_email: "Drafting an email",
};
