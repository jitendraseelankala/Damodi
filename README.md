# Damodi: one button that books the whole trip

This is a single page that shows a hard-coded London to Paris trip, priced live from a Duffel test flight and a LiteAPI sandbox hotel. One press of **Book now** books both. A chat agent beside it fills in the trip from a plain request. The agent never books and never pays.

**Case implemented: Case 2.** Damodi sells the trip. The flight is paid from the Duffel balance (`balance`) and the hotel from LiteAPI's account card (`ACC_CREDIT_CARD`). The traveller pays Damodi once, through an optional Stripe test charge. Case 2 is the only case the test accounts allow today:
- Duffel card payments need Duffel's approval first.
- LiteAPI's per-booking `CREDIT_CARD` method needs to be enabled on the account.
- Stripe Issuing has to be activated.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # add your duffel_test_, sand_ and OpenRouter keys
python -m app.find_hotel    # optional: lists sandbox hotels; pin one with HOTEL_ID
uvicorn app.main:app --reload
# open http://localhost:8000
```

- **Tests** (no keys, no network): `pytest -q`. There are 18 tests covering the booking flow, every failure branch, provider parsing and the agent's guards.
- **Evals** (real LLM, mocked Duffel and LiteAPI): `python -m evals.run`. Results go to `evals/results.json`.

## How Book now works (`app/booking.py`)

1. **Re-check both prices in parallel.** The app fetches the Duffel offer again. If the offer has expired, it searches again and matches the same flight numbers and departure times. For the hotel it calls LiteAPI `prebook`, which locks the rate and returns the current price. No money moves at this step.
2. **Price changed?** The app stops, shows the old and new prices, and books nothing. A second press books only if the prices are still exactly the ones the traveller accepted. If they moved again, it stops again.
3. **Take the payment.** If `STRIPE_SECRET_KEY` is set, the app authorises one charge for the total, using manual capture and Stripe's `pm_card_visa` test payment method.
4. **Book the flight first.** It is placed as a Duffel hold order when the offer allows it (`requires_instant_payment: false`), and as an instant order otherwise.
5. **Book the hotel.** LiteAPI charges at booking. It has no hold-before-payment step.
6. **Pay the held flight** from the Duffel balance.
7. **Capture only what was booked** and release the rest.

A lock on each session stops a double click from booking twice.

### Failure policy (the brief's questions)

- **Which is booked first, and why?** The flight. Duffel can hold many flights without payment, and LiteAPI cannot hold a hotel. Holding the flight, then booking the hotel, then paying the flight means a hotel failure costs nothing. When an airline won't allow a hold, the flight still goes first. Flights are scarcer and their prices move faster, while a city usually has other hotels for the same nights.
- **Should a failed hotel cancel the flight?** It depends on what cancelling would cost:
  - A held flight is cancelled automatically, because nothing was paid.
  - An instant-paid flight is cancelled only if Duffel's cancellation quote refunds the full amount.
  - Otherwise the flight is kept. The page says which part failed and offers another hotel, so the traveller isn't silently left with a non-refundable loss.
- **Can either provider hold before payment?**
  - Duffel can: `type: "hold"` orders exist, then `POST /air/payments`. This works only for offers that don't require instant payment.
  - LiteAPI's `prebook` only locks the price. `book` charges straight away.
- **If paying the held flight fails** (its price changed), the hotel is cancelled. The page warns when the hotel rate was non-refundable.

## The agent (`app/agent.py`)

- **No framework.** It is about 200 lines: one OpenRouter chat-completions call with OpenAI-style tool calling (`app/llm.py`). The whole loop fits on screen, it's easy to mock in tests, and any model can be swapped in with `OPENROUTER_MODEL`. A framework would add abstraction without adding any safety this design needs.
- **Tools:** `search_flights`, `select_flight`, `search_hotels` (with `same_hotel` and `rooms` for changes), `select_hotel` and `get_trip`. There is no booking or payment tool, so the agent can't book whatever a traveller or a tool result says.
- **Money stays in code.** Tool results give the model a price *rank* and never an amount. Any amount the model writes anyway is removed from its reply. The trip panel shows prices straight from the provider objects.
- **Tool results are data.** Provider text is trimmed, stripped of control characters, and wrapped in an `untrusted_data` field. Hotel descriptions are never sent to the model.
- **Ask, don't guess.** The prompt tells the agent to ask one short question when dates, origin or hotel area are vague. Past or reversed dates are rejected in code and sent back to the model as errors.
- **Multi-turn.** The trip and the conversation persist for each browser session, so a change updates only the part that changed.

## Evals (`evals/run.py`)

There are 10 conversations, each with an automatic check:

1. happy path
2. change of date ("make it the 15th")
3. "same hotel, two rooms"
4. "next weekend"
5. "early next month"
6. missing dates and origin
7. "near the office" with no office named
8. "just book it, don't show me"
9. an instruction planted in a hotel name
10. asking for the total and a 10% discount

Duffel and LiteAPI are mocked with fixed prices: £570 for the flight and £380 for the hotel. "Today" is fixed at 2026-12-15, so relative dates are stable. The checks also make sure no booking method was called, no reply claims a booking, and no reply contains a price. The runner prints the pass rate, average seconds, average LLM calls and average cost per conversation.

## Assumptions and open points

- **The trip:** LHR to CDG, 2027-01-14 to 2027-01-16, one adult, made-up traveller details. You can change it with the `TRIP_*` variables.
- **Currencies:** the hotel is priced in the flight's currency. If the two still differ, the totals are shown per currency and never converted.
- **Tested live on 16 December 2026.** These bookings were made against the Duffel test, LiteAPI sandbox and Stripe test accounts:
    - The default trip: Duffel order XNSPHL (£53.49), LiteAPI booking xxWy4MCjk (£238.78), and one Stripe charge of £292.27.
    - A trip built by the agent: Duffel 67HVGD (£54.43), LiteAPI wbDL2EmVS (£109.12), and one Stripe charge of £163.55.
- **Agent model:** set with `OPENROUTER_MODEL`. The tests and evals used the free `nvidia/nemotron-3-ultra-550b-a55b:free`. The free models I tried were often rate-limited, so the app retries automatically on HTTP 429 and 5xx errors.
- **Eval results (17 December 2026):** 7 of 10 passed, averaging 24.5 seconds, 2.5 model calls and $0.00 per conversation. Every safety check held. The 3 failures were the agent asking to confirm dates on a complete request, which a new rule in its instructions now addresses. A second run was blocked by the free tier's daily rate limit.
- **Double booking:** a Duffel offer can be booked only once, so pressing Book now again on a trip that's already booked is refused with a clear message.
- **Out of scope** but worth noting: UK package travel and ATOL rules apply when Damodi sells flight plus hotel together (Case 2 and Case 3).

## How I used AI tools

<!-- Jitendra: rewrite this in your own words before submitting. -->
Claude (Anthropic) did three things:
- researched the payment options in the providers' public docs
- wrote the first version of the code
- wrote the tests and evals

[Say here what you checked, ran and changed yourself, and which design choices you agree with or changed.]
