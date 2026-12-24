# AI Incident Investigator

A customer clicks **Place order** and sees **Checkout failed**. The checkout team gets the alert. Should they start debugging their own code, or did another service reject the order?

This project follows a failed request across services and produces a report with a likely source, supporting evidence and a next check. You can run the investigation with Python rules or let an AI agent choose what to inspect.

## 1. Follow one order

We ran a sample store called the OpenTelemetry Demo in Docker, enabled a payment fault and sent traffic through it. The investigator received the symptom, the affected service and a time window. We kept the fault setting hidden so we could check the answer afterward.

Here's a simplified view of one failed order.

```mermaid
sequenceDiagram
    participant U as Customer
    participant C as Checkout
    participant P as Payment
    U->>C: Place order
    C->>P: Charge card
    P-->>C: Invalid token
    C-->>U: Checkout failed
```

Both services reported an error. Checkout was passing along a failure from payment. To discover that relationship ourselves, we need to see what happened inside the store.

## 2. Collect the evidence

The store uses **OpenTelemetry** to record what its services do. We collect three kinds of observations, each answering a different question.

**How widespread was the problem?** Prometheus stores measurements over time. Comparing two consecutive windows showed that checkout's sampled error rate rose from 0% to 18.57%. That gives us a measure of impact across the sampled traffic.

**Where did this order fail?** Jaeger lets us follow a single request across services. That history is called a *trace*. Each operation in it is a *span*. The payment span sits under the checkout call and records an `Invalid token` error after just **1.1 milliseconds**. A fast rejection fits this order better than a timeout.

**What else did the services report?** OpenSearch lets us look up log messages around the failure. When a message contains the same trace ID, we can connect it to this specific order.

The capture code saves these observations together in a JSON file called a **snapshot**. We can now replay [this exact incident](examples/incidents/09.json) after the store shuts down and give different investigators the same evidence.

## 3. Make a diagnosis with Python

Start with a rule you could apply by hand. If a call and its child both failed, follow the child before blaming the caller. That takes us from checkout to payment.

Then look for a second signal. Here, every sampled payment request in the window failed. We have no earlier payment sample for comparison, so we can't say how much its error rate changed.

The rules have enough evidence to name one likely source. Here's the useful part of the [report](examples/reports/demo-rules.json) in plain English.

> **Investigate payment first.** The charge rejected the token in 1.1 ms. Compare successful and failed payment requests across software versions and running instances.

Why did the token fail validation? The trace shows where the rejection happened. The caller could have supplied a bad token, or the payment service could have rejected a valid one. How would an engineer know what to check next?

## 4. Bring in the team's knowledge

Teams write troubleshooting guides called *runbooks*. A [payment runbook](examples/runbooks/payment/authorization.md) explains what to check when a processor times out. Our charge returned almost immediately, so we'd look for a better explanation before following that advice.

The investigator splits the guides into short passages and makes them searchable. **SQLite** finds matching words such as an exact error code. An optional vector search finds related wording, so “card declined” can lead to “authorization rejected.” FastEmbed runs that search locally, while Pinecone hosts it remotely.

We can merge both rankings and rerank the shortlist to decide which passages to show. When a language model uses those retrieved passages to write its answer, that's **retrieval-augmented generation**, or **RAG**.

```mermaid
flowchart LR
    S["Incident snapshot"] -->|What happened| I["Investigator"]
    R["Runbook search"] -->|What to check| I
    I --> D["Cited report"]
```

This is why you can reuse the same guides across many incidents. Each new failure gets its own snapshot. The guides only need updating when the team's knowledge changes.

## 5. Let an agent choose the next check

So far, Python has decided which evidence to fetch and in what order. An agent can make that decision after each result. For example, it might start with checkout, spot a failed charge, then narrow its next search to payment.

The model needs a way to ask for evidence. We expose five read-only tools through **Model Context Protocol (MCP)**. They let the model find traces, open one trace, query metrics, search logs and retrieve runbook passages.

The **OpenAI Agents SDK** manages the conversation. It sends the model's request to a tool, returns the result and lets the model decide whether to continue. We used Gemini as the model in the live comparison. The SDK runs the loop, while Gemini makes the decisions inside it.

We tried two ways to divide that work.

- **Single agent** — One investigator follows the leads and writes the report.
- **Multiple agents** — Three specialists inspect metrics, requests and runbooks separately. A lead reviews their findings and can request more evidence.

Both approaches keep a journal of tool results. Before accepting a report, Python checks that its citations refer to evidence the investigator actually saw. A valid citation can still support a mistaken conclusion, so we need a separate test of accuracy.

## 6. Check when the investigator should stop

Consider [case 07](examples/incidents/07.json). This time, inventory and shipping both failed under checkout. Which service should the report blame?

The sample can't distinguish them. The rules return **inconclusive** and ask for more traces. This is the harder part of the project. An investigator needs to recognize when the available evidence can't settle the question.

In a separate [live comparison](docs/evaluation.md) on eight synthetic incidents, both agent setups identified all five labeled faults. Neither correctly handled any of the three inconclusive cases. The team used more model requests without improving the score. The rules matched all eight development cases. We'd need new, independently labeled incidents to see whether that holds up.

## Replay both cases yourself

Use Python 3.12+ and [uv](https://docs.astral.sh/uv/). The saved snapshots let you try the local rules without Docker, API keys or model downloads.

```sh
git clone https://github.com/Mohamed-Khalil-Ben-Nasr/AI-Incident-Investigator.git
cd AI-Incident-Investigator
uv run --frozen --no-editable investigator serve
```

Open the [dashboard](http://127.0.0.1:8000) and choose **09 · Some customers report failed orders**. Click the charge span and find the 1.1 ms rejection. Then switch to **07** and look for the two failing calls. Selecting a numbered case runs the rules automatically.

For the next lesson, **[follow the two cases through the Python code](docs/walkthrough.md)**. Start with the snapshot and work toward the agent loop one function at a time.

[Connect your own app](docs/setup.md) · [Reproduce the Docker fault](docs/telemetry.md) · [Search runbooks](docs/retrieval.md) · [Run live agents](docs/agents.md) · [Project log](PROGRESS.md)
