# Cody: SmartSpend's assistant

Cody runs entirely inside SmartSpend. It never calls an outside AI service: a small scikit-learn
classifier works out what kind of question was asked (the *intent*), and a handler answers it from
SmartSpend's own data or help articles.

## How a question is answered
1. `nlu.classify` gives every intent a probability. Under `nlu.MIN_CONFIDENCE` Cody says it isn't
   sure and offers its closest guesses (the question is logged with intent `fallback`).
2. `engine.HANDLERS[intent]` builds the answer: `{text (markdown), table, link, suggestions}`.
3. `how_to` questions are matched to an article in `help/*.md` by `help_search`.
   Spending questions (`handlers/spending.py`) get their period, categories/products and income vs
   spending from `extract.py`; everyday words like "food" map to categories in `vocab.yaml`.
   Market questions (`handlers/markets.py`, only for users with `get_market_signals`) read the
   current cards, the latest model runs and `market_signal_history`: every card a scan makes is
   kept there (`markets/history.py`) and scored like the back-test once its hold period ends
   (worker job `evaluate_signals`). Stock nicknames live under `stock_aliases` in `vocab.yaml`.
   A short follow-up ("and 2024?", "what about Dine Out", "and weekly?", "what about TCS")
   reuses the previous question.
4. Every question and answer is stored in `cody_messages`, with the user's thumbs up/down.

## Learning from real questions
**Cody → Cody Training** (`/app/cody/training`, needs `manage_cody`) lists questions Cody wasn't
sure about, said it can't answer, or got a thumbs down for. For each one a reviewer either picks
the intent it should have been, marks it **Can't answer yet** (Cody learns to say so, and it joins
the wishlist of things to build), or **Ignore**s it.

**Retrain Cody** (or `python -m cody.train`, and automatically every Sunday after the market
retrains) trains on the YAML examples plus every reviewed question. The new model goes live only
if, scored on the same questions by cross-validation, it is at least as accurate as the live one
(`train.TOLERANCE`). Every run is logged in `cody_model_runs` and shown on the page.

## Teaching Cody by hand
- **A new phrasing for an existing intent:** add it under `examples` in `intents/*.yaml`.
- **A new everyday word for categories:** add it under `category_words` in `vocab.yaml`.
- **A new help topic:** add `help/<topic>.md` with a `title`, `keywords` and optional `link` header.
  No retraining is needed.
- **A new kind of question:** add an intent (name, label, sample, 20+ examples) in a YAML file and
  a handler registered with `@handler("<intent name>")` (in `engine.py`, or a module under
  `handlers/` imported at the end of `engine.py`).

Then check quality with `python -m cody.train --dry-run`: look at `per_intent_f1` and `mistakes`.
Cody retrains itself automatically when the examples change. The model is cached in
`models/cody_intents.joblib` (not committed).

## Access
Every `/chat` endpoint needs the login token (`Authorization: Bearer`, issued by `/login`, see
`auth.py`) and the `use_cody` capability. Cody takes the user from the token, so it only ever reads
the signed-in user's data. `manage_cody` is for reviewing questions and retraining.

## Limits and housekeeping
- **Rate limit** (`limits.py`): 15 questions a minute and 400 a day per user, counted from
  `cody_messages`, so it holds across API processes. Over the limit, `/chat/ask` returns 429
  with a `Retry-After` header and a plain message the panel shows.
- **Retention** (`cleanup.py`): questions older than 90 days are deleted daily at 03:00 by the
  markets worker (or `python -m cody.cleanup`), except reviewed ones Cody trains on.
- **Typos:** categories, products and stock names tolerate close misspellings ("grocries",
  "relaince", "bajaj fianance"); stock guesses are only tried for words that never appear in
  Cody's example questions, so ordinary words can't turn into a stock.
- **Shortcut:** Ctrl+/ (⌘/ on a Mac) opens and closes the panel; Esc closes it.

## Not built (yet)
A small local language model as a fallback for questions the intent bot can't place. Consider it
only if the review queue shows many such questions and the server has memory to spare (a useful
model needs several GB); it would still run on the server, never through an outside API.
