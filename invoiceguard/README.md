# InvoiceGuard

An AI agent that investigates supplier invoices before they are paid. It compares each invoice with the purchase order and the goods received, finds out why something does not match, and asks a person to decide.

**Stack:** LangGraph, FastAPI, React (plain JavaScript and CSS), MongoDB Atlas. Works with Groq, OpenAI, Claude, Gemini or Hugging Face.

```text
extract -> validate -> match ---------------------------> post       clean invoice
   ^          |          |
   +--retry---+          +-> investigate <-> tools                   agent loop
                                  |
                               propose -> approve (pauses) -> post
                                              |
                                              +-> close -> draft_email
```

## 1. Run it (no accounts needed)

You need Python 3.11+ (tested on 3.13) and Node.js 20.19+ or 22.12+.

**Terminal 1, backend**

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env             # Windows: copy .env.example .env
uvicorn app.main:app --reload
```

**Terminal 2, frontend**

```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and run a sample.

This starts in **demo mode**: hand-written rules stand in for the AI model, and data lives in memory. The graph, pauses, checkpoints and screens are all real.

## 2. Connect a real model

In `backend/.env`:

```bash
LLM_PROVIDER=groq
LLM_MODEL=openai/gpt-oss-120b
GROQ_API_KEY=your_key
```

Restart the backend. The top bar shows the active model.

| Provider | `LLM_PROVIDER` | Key |
|---|---|---|
| Groq | `groq` | `GROQ_API_KEY` |
| OpenAI | `openai` | `OPENAI_API_KEY` |
| Claude | `anthropic` | `ANTHROPIC_API_KEY` |
| Gemini | `gemini` | `GOOGLE_API_KEY` |
| Hugging Face | `huggingface` | `HUGGINGFACEHUB_API_TOKEN` |

The model must support tool calling. A clean invoice needs 1 model call and an investigated one usually needs 4 to 6, so check your provider's free limits.

## 3. Connect MongoDB Atlas

1. Create a free cluster, a database user, and allow your IP address.
2. Put the connection string in `MONGODB_URI`.
3. Restart. The sample company loads by itself the first time.

To start again: `python -m scripts.seed --reset`. This deletes every processed invoice.

**Optional, vector search:** set `CONTRACT_SEARCH=huggingface`, add the Hugging Face token, then run `python -m scripts.seed`. It creates the embeddings and the Atlas index.

## 4. Measure it

```bash
python -m scripts.evaluate --limit 20 --pause 5    # quick check on a free tier
python -m scripts.evaluate                         # all 100 labelled invoices
```

The report is saved in `backend/evaluation/`.

| Number | Meaning |
|---|---|
| `field_accuracy` | Invoice fields read correctly |
| `exception_precision` | Of the problems flagged, how many were real |
| `exception_recall` | Of the real problems, how many were caught |
| `action_accuracy` | Correct pay, hold, reject or auto-post |
| `wrongly_recommended_payment` | The most important one: bad invoices it would have paid |

**Demo mode scores 100% because its rules were written for this dataset. Never put that on a resume.** Use only numbers from a real model.

## 5. Where each LangGraph idea lives

Read `backend/app/graph.py` first. It is the heart of the project.

| Idea | Where | Why it is needed |
|---|---|---|
| Typed state and reducers | `State` | Messages and evidence append, everything else replaces |
| `Command` routing | `validate`, `match`, `approve` | A node updates state and picks the next node together |
| Self-correction | `validate` to `extract` | The error text goes back to the model, once |
| Agent loop | `investigate` and `tools` | The model picks tools until it has enough, 4 rounds at most |
| Human in the loop | `interrupt()` in `approve` | The run stops until someone decides |
| Checkpoints | `get_checkpointer()` in `db.py` | State is saved after each step |
| Resume | `continue_run` in `runner.py` | After a crash, finished steps are not repeated |
| Retry policy | `RetryPolicy` in `build_graph` | Rate limits and network errors |
| Streaming | `runner.py` and `/events` | Live timeline in React |

### Files

```text
backend/app/graph.py     the workflow
backend/app/rules.py     GST, GSTIN, matching. Plain Python, no AI
backend/app/tools.py     five read-only tools for the agent
backend/app/llm.py       prompts and provider switching
backend/app/demo.py      the rule-based stand-in
backend/app/runner.py    background runs, timeline, crash recovery
backend/app/main.py      the API
backend/scripts/         dataset generator, seeding, evaluation
frontend/src/            React screens
```

## 6. Questions an interviewer will ask

**Why an agent and not a chain?** Each mismatch needs different evidence, and that is known only at runtime. A price rise needs the contract; a short delivery needs the receipts.

**Where do you not use AI?** Arithmetic, GSTIN checks, matching, duplicate detection and posting. These have exact answers.

**What if the model is wrong?** Python checks its recommendation. It cannot pay a duplicate or an unknown GSTIN, and "pay" without cited evidence becomes "hold". A person makes the final decision on every mismatch.

**What about prompt injection?** The "Hidden instruction" sample has text telling the agent to pay. Prompts mark invoice text as untrusted, but the real protection is that tools are read-only and the agent has no way to post.

**How do you avoid paying twice?** The ledger ID is the invoice ID, so repeating a step changes nothing. A unique index on vendor plus normalised invoice number blocks a second copy.

**What happens if the server crashes?** At startup it finds unfinished runs and continues from the last checkpoint. `tests/test_restart.py` kills the server twice to prove it.

**What is still weak?** See the next section. Knowing the limits is a good answer.

## 7. Limits

- Reads PDFs with selectable text, not scans.
- The data is synthetic, so real invoices will score lower.
- No user accounts. The reviewer types a name, and `ACCESS_CODE` only protects uploads and decisions. **Anyone with the link can read invoices, so never upload real ones to a public deployment.**
- Run one backend process. Crash recovery and the posting lock assume it.
- GST rules are simplified: place of supply is the buyer's state, with no cess, reverse charge or credit notes.

## 8. Tests

```bash
cd backend
python -m pytest
TEST_MONGODB_URI="mongodb://127.0.0.1:27017" python -m pytest    # adds the crash test, macOS or Linux
```

## 9. Deploy

1. Push to GitHub. `.env` is already ignored.
2. **Render:** New, Blueprint, pick the repository. Fill in the values it asks for. Set `ACCESS_CODE`.
3. **Vercel:** import the repository with root directory `frontend`. Add `VITE_API_URL` with your Render URL.
4. Back on Render, set `CORS_ORIGINS` to your Vercel URL.
5. In Atlas, allow Render's outbound IP addresses.
