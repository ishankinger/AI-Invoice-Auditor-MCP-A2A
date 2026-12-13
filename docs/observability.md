# Observability with Langfuse

AI Invoice Auditor sends traces to [Langfuse](https://langfuse.com) so you can follow an invoice or a chat question through the API gateway, the orchestrator, each A2A specialist agent, each MCP tool, and every LLM call. You can see one end-to-end trace per request, grouped into a session per invoice run or chat thread, with outcome scores and Responsible AI guardrail decisions.

Tracing is optional. If the Langfuse keys aren't set, every tracing helper does nothing, and a tracing failure never changes an invoice result or an API response.

- [Quick start](#quick-start)
- [How tracing works](#how-tracing-works)
- [Code structure](#code-structure)
- [What gets traced](#what-gets-traced)
- [Trace anatomy](#trace-anatomy)
- [Sessions, IDs, and correlation with the database](#sessions-ids-and-correlation-with-the-database)
- [Scores](#scores)
- [Responsible AI observations](#responsible-ai-observations)
- [Data privacy](#data-privacy)
- [Failure isolation](#failure-isolation)
- [Using the Langfuse UI](#using-the-langfuse-ui)
- [Extending tracing](#extending-tracing)
- [Known gaps and limitations](#known-gaps-and-limitations)
- [Troubleshooting](#troubleshooting)

## Quick start

1. Create a Langfuse project in [Langfuse Cloud](https://cloud.langfuse.com) or on a self-hosted Langfuse server, then create an API key pair in the project settings.
2. Add the keys to `.env` in the repository root:

   ```text
   LANGFUSE_PUBLIC_KEY=pk-lf-...
   LANGFUSE_SECRET_KEY=sk-lf-...
   LANGFUSE_HOST=https://cloud.langfuse.com      # EU Cloud; or https://us.cloud.langfuse.com, or your server
   LANGFUSE_TRACING_ENVIRONMENT=development      # optional, default "development"
   LANGFUSE_RELEASE=1.0.0                        # optional, shown as the trace release
   LANGFUSE_TRACING_ENABLED=true                 # optional, set to false to switch tracing off
   ```

3. Rebuild and start the stack so every container picks up the keys and the tracing packages:

   ```bash
   docker compose up --build
   ```

4. Check that tracing started. Every traced container logs one of these lines at startup:

   ```bash
   docker compose logs orchestrator-agent validation-mcp agent-api | grep -i langfuse
   # ... | INFO | app.common.observability | Langfuse tracing enabled
   # ... | INFO | app.common.observability | Langfuse tracing disabled (LANGFUSE_* keys not set)
   ```

5. Drop an invoice into `data/incoming/` or ask a question in the chat, then open **Tracing → Traces** in Langfuse.

Compose loads `.env` into every agent container through `env_file`, so you don't have to edit `compose.yaml`. Keep the keys out of source control, like the rest of `.env`.

### Environment variables

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `LANGFUSE_PUBLIC_KEY` | Yes | — | Project public key. Tracing stays off without it. |
| `LANGFUSE_SECRET_KEY` | Yes | — | Project secret key. Tracing stays off without it. |
| `LANGFUSE_HOST` or `LANGFUSE_BASE_URL` | No | `https://cloud.langfuse.com` | Langfuse server URL, read by the Langfuse SDK. Newer SDK versions prefer `LANGFUSE_BASE_URL` and still accept `LANGFUSE_HOST`. |
| `LANGFUSE_TRACING_ENVIRONMENT` | No | `development` | Environment attribute on every trace (for example `development`, `staging`, `production`). Use it to filter in the UI. |
| `LANGFUSE_RELEASE` | No | — | Release or version attribute on every trace. |
| `LANGFUSE_TRACING_ENABLED` | No | `true` | Set to `false` to turn tracing off without removing the keys. |
| `LANGFUSE_SAMPLE_RATE`, `LANGFUSE_FLUSH_AT`, `LANGFUSE_FLUSH_INTERVAL`, `LANGFUSE_DEBUG` | No | SDK defaults | Standard Langfuse SDK settings for sampling, export batching, and SDK debug logs. The project doesn't override them. |

The project code reads the first two keys and the three `LANGFUSE_TRACING_*`/`LANGFUSE_RELEASE` settings itself (see [`init_observability`](../agent/app/common/observability.py)). The Langfuse SDK reads everything else directly from the environment.

### Langfuse Cloud or self-hosted

- **Langfuse Cloud** works out of the box. The agent containers reach the internet through the `agent-net` and `invoice-net` bridge networks.
- **Self-hosted Langfuse** must be a Langfuse v3 or later server, because the Python SDK (`langfuse>=3,<5`) sends OpenTelemetry data that older Postgres-only v2 servers can't ingest. Check the [Langfuse compatibility matrix](https://langfuse.com/docs/compatibility) for the minimum server version of the SDK you install.
- If Langfuse runs on the Docker host (for example on `http://localhost:3000`), `localhost` inside an agent container points to the container itself. Use the host gateway instead:

  ```text
  LANGFUSE_HOST=http://host.docker.internal:3000
  ```

  On Linux, also map that name in the shared agent settings of `compose.yaml`:

  ```yaml
  x-agent-base: &agent-base
    # ...
    extra_hosts:
      - "host.docker.internal:host-gateway"
  ```

  Alternatively, attach the agent services to the Langfuse Compose network and use the Langfuse service name as the host.

## How tracing works

The Langfuse Python SDK is built on OpenTelemetry (OTel). Each container runs its own Langfuse client and OTel tracer provider and exports spans to Langfuse in the background over OTLP/HTTP. Instrumentation libraries create spans for agent runs, LLM calls, and HTTP calls. The project adds its own spans for workflows, tool steps, direct Bedrock calls, and guardrail decisions.

```mermaid
flowchart LR
    subgraph containers["Every traced container (same agent image)"]
        CODE["Application code<br/>span() helpers"]
        INSTR["Instrumentations<br/>Google ADK · LangChain/LangGraph ·<br/>httpx · Starlette/FastAPI"]
        SDK["Langfuse client<br/>OTel TracerProvider + batch exporter"]
        CODE --> SDK
        INSTR --> SDK
    end
    SDK -- "OTLP/HTTP (async batches)" --> LF[("Langfuse<br/>Cloud or self-hosted")]
```

A request crosses several containers. To keep it as one trace, the trace context travels in HTTP headers:

1. The **httpx client instrumentation** adds W3C `traceparent` (trace and parent span IDs) and `baggage` headers to every outgoing httpx request. Every A2A call (orchestrator client and ADK `RemoteA2aAgent`) and every MCP call (ADK `McpToolset`) uses httpx.
2. The **Starlette/FastAPI server instrumentation** reads those headers on the receiving side and makes the remote span the parent of everything the request does there.
3. The **session ID** travels as OTel baggage. The [`span`](../agent/app/common/observability.py) helper calls Langfuse's `propagate_attributes(session_id=..., as_baggage=True)`. The Langfuse SDK in the downstream container reads the `langfuse_*` baggage entries and adds the session to its own spans.

```mermaid
sequenceDiagram
    participant API as agent-api / invoice-monitor
    participant ORC as orchestrator-agent
    participant AG as specialist agent (A2A)
    participant MCP as MCP server
    participant LF as Langfuse

    API->>API: span("invoice.process_invoice", session_id=run_id)
    API->>ORC: A2A POST<br/>traceparent + baggage(langfuse_session_id)
    ORC->>ORC: ADK spans (orchestrator LLM, AgentTool calls)
    ORC->>AG: A2A POST<br/>traceparent + baggage
    AG->>AG: ADK spans (specialist LLM, MCP tool calls)
    AG->>MCP: MCP POST /mcp<br/>traceparent + baggage
    MCP->>MCP: span(step, as_type="tool", session_id=run_id)
    API-->>LF: export spans (batched)
    ORC-->>LF: export spans
    AG-->>LF: export spans
    MCP-->>LF: export spans
```

Langfuse combines spans from all containers by trace ID, so the trace for a request contains observations from every service it touched.

## Code structure

All shared tracing code is in [`agent/app/common/observability.py`](../agent/app/common/observability.py). Every service imports it. No other module talks to the Langfuse SDK directly.

### Module API

| Symbol | Kind | What it does |
| --- | --- | --- |
| `_client`, `_initialized` | Module state | The process-wide `Langfuse` client (`None` while tracing is off) and a flag that makes initialization run once. |
| `_enabled_by_env()` | Function | Returns `True` only when both `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set and `LANGFUSE_TRACING_ENABLED` isn't `false`. |
| `init_observability()` | Function | Creates the `Langfuse` client (with `environment` and `release`) and turns on the Google ADK, LangChain/LangGraph, and httpx instrumentations. You can call it more than once. Each instrumentation is enabled separately, so if one package is missing, only that one is skipped and a warning is logged. |
| `instrument_app(app)` | Function | Instruments one HTTP server app: `FastAPIInstrumentor.instrument_app` for FastAPI, otherwise `StarletteInstrumentor.instrument_app`. It instruments the app *object* after creation, so it also works for apps whose classes were imported before tracing started (A2A apps from ADK `to_a2a`, MCP streamable-HTTP apps). Does nothing while tracing is off. |
| `span(name, *, as_type, session_id, input, metadata, **extra)` | Context manager | Opens a Langfuse observation as the current OTel span and yields a handle. Use it for any custom observation. |
| `_Span.update(**fields)` | Handle method | Updates the observation (for example `output`, `level`, `status_message`, `usage_details`). Errors are logged, never raised. |
| `_Span.score(name, value, comment=None)` | Handle method | Adds a **trace-level** score. A string `value` becomes a `CATEGORICAL` score and a number becomes `NUMERIC`. |
| `_NoopSpan` | Class | Handle returned while tracing is off or an observation couldn't start. `update` and `score` do nothing, so callers never need `if tracing:` checks. |

### How `span()` works

```python
with span(
    "generate_report",              # observation name
    as_type="tool",                 # Langfuse observation type
    session_id=run.run_id,          # groups the trace into a session
    input={"run_id": ..., "workflow": ...},
    metadata={"step": ..., "workflow": ...},
) as observation:
    ...
    observation.update(output=response)              # or level="WARNING"/"ERROR"
    observation.score("workflow_success", 1)         # trace-level score
```

Inside, the helper:

1. Returns a `_NoopSpan` right away if tracing is off.
2. If `session_id` is set, enters `langfuse.propagate_attributes(session_id=..., as_baggage=True)` **before** starting the observation, so the observation, all of its children, and downstream services get the session.
3. Enters `_client.start_as_current_observation(name=..., as_type=..., input=..., metadata=..., **extra)`. You can pass extra keyword arguments such as `model` and `model_parameters` for `generation` observations.
4. If the `with` body raises, sets `level="ERROR"` and a `status_message` (first 500 characters of the exception) on the observation and re-raises the original exception.
5. Closes the observation and the session context in a `finally` block. If closing fails, it logs a warning and doesn't replace your result or exception.

Langfuse observation types used by the project: `chain`, `agent`, `tool`, `generation`, and `guardrail`. The SDK also supports `span`, `retriever`, `evaluator`, `embedding`, and `event`.

### Where tracing is initialized

All service entry points call [`configure_logging`](../agent/app/utilities/logging_config.py), which ends by calling `init_observability()`. Each HTTP server also calls `instrument_app` on its app.

| Container(s) | Entry point | Initializes tracing | Instruments HTTP server |
| --- | --- | --- | --- |
| `agent-api` | [`agent/main.py`](../agent/main.py) | `configure_logging()` at import | `instrument_app(app)` right after `FastAPI(...)` |
| `invoice-monitor` | [`app/monitor.py`](../agent/app/monitor.py) | `configure_logging()` in `main()` | — (no server) |
| `orchestrator-agent`, `extraction-agent`, `translation-agent`, `validation-agent`, `reporting-agent`, `indexing-agent` | [`serve_agent`](../agent/app/common/a2a_server.py) | `configure_logging()` | `instrument_app(app)` after `to_a2a(...)` and `protect_app(...)` |
| `extraction-mcp`, `translation-mcp`, `validation-mcp`, `reporting-mcp`, `indexing-mcp` | [`run_mcp_server`](../agent/app/common/mcp_server.py) | `configure_logging()` | `instrument_app(app)` after `streamable_http_app(...)` and `protect_app(...)` |
| `rag-agent` | [`app/rag_agent/server.py`](../agent/app/rag_agent/server.py) | `configure_logging()` in `main()` | `instrument_app(app)` in `create_app()` |
| `agent-migrate` | [`app/migrate.py`](../agent/app/migrate.py) | `configure_logging()` | — (no spans; exits after the schema update) |

`streamlit-ui` and `mock-erp` use separate images and aren't instrumented. See [Known gaps](#known-gaps-and-limitations).

### Dependencies

From [`agent/requirements.txt`](../agent/requirements.txt):

| Package | Role |
| --- | --- |
| `langfuse>=3,<5` | Langfuse client, OTel tracer provider, OTLP exporter, `propagate_attributes` |
| `openinference-instrumentation-google-adk` | Spans for ADK invocations, agent runs, LLM calls (with prompts, responses, and token usage), and tool calls |
| `openinference-instrumentation-langchain` | Spans for LangGraph nodes and LangChain chat-model calls (RAG pipeline, Bedrock advisory review) |
| `opentelemetry-instrumentation-httpx` | Injects `traceparent`/`baggage` into outgoing A2A, MCP, and ERP HTTP calls |
| `opentelemetry-instrumentation-starlette`, `opentelemetry-instrumentation-fastapi` | Extract the trace context from incoming A2A, MCP, and API requests |

## What gets traced

### Automatic instrumentation

| Source | What appears in Langfuse | Containers |
| --- | --- | --- |
| Google ADK (OpenInference) | `invocation [...]`, `agent_run [...]`, `call_llm`, and tool-execution spans of each `LlmAgent`, including the orchestrator's `AgentTool` calls to remote agents and the specialists' MCP tool calls. LLM spans include the system instruction, messages, tool calls, model name, and token usage. | `orchestrator-agent` and the five specialist agents |
| LangChain/LangGraph (OpenInference) | LangGraph graph and node spans (`retrieval_node`, `augmentation_node`, `generation_node`, `reflection_node`) and `ChatBedrockConverse` LLM calls (query understanding, reranking, business-validation advisory review). | `rag-agent`, `validation-mcp` |
| httpx client | Adds trace headers to outgoing requests (A2A, MCP, mock ERP). | All |
| Starlette/FastAPI server | Reads trace headers on incoming requests (A2A, MCP, API). | API, agents, MCP servers, RAG agent |

Span names come from the instrumentation libraries and can change between their versions.

### Custom observations

| Observation name | Type | Created in | Session | Input → Output | Notes |
| --- | --- | --- | --- | --- | --- |
| `invoice.process_invoice`, `invoice.revalidate_invoice` | `chain` | [`execute_invoice_workflow`](../agent/app/common/invoice_workflows.py) (monitor, API `/validate`) | `run_id` | `{workflow, run_id}` → `{status, validation_status, recommendation, completed_steps, errors}` | Root of each invoice workflow. Holds the [scores](#scores). |
| `orchestrator.<operation>` (`process_invoice`, `revalidate_invoice`, `chat`, `chat_history`, `chat_threads`) | `agent` | [`call_orchestrator`](../agent/app/common/orchestrator_client.py) (monitor, API) | `run_id` or `thread_id` (`chat_threads` has none) | Request payload → `{summary, agents_called}` | One A2A round trip to the orchestrator. Errors (A2A failure, guardrail rejection) mark the observation `ERROR`. |
| `<step name>` (for example `extract_invoice_text`, `call_erp`, `generate_report`) | `tool` | [`_run_step`](../agent/app/common/run_store.py) in every MCP server | `run_id` | `{run_id, workflow}` → tool response (`status`, summary, `next_tool`) | Only steps that actually run are traced. Calls that return `already_completed`, missing-prerequisite `blocked`, or run-not-found don't open a span. `StepBlocked` → level `WARNING`. A handler exception → level `ERROR`. |
| `bedrock.converse` | `generation` | [`LanguageTranslator._invoke_bedrock`](../agent/app/translation_agent/language_translator.py) (`translation-mcp`) | Inherited | Prompt → response content blocks | Records `model`, `model_parameters` (`temperature`, `maxTokens`), and `usage_details` (`input`/`output` tokens). Runs twice for a non-English invoice that isn't in the cache: once for the translation and once for the confidence evaluation. |
| `rai.<event_type>` | `guardrail` | [`record_rai_event`](../agent/app/guardrails/events.py) | `run_id` or `thread_id` of the event | `{source, action}`; metadata = full event | One per guardrail decision. See [Responsible AI observations](#responsible-ai-observations). |

## Trace anatomy

The following trees are simplified. Instrumentation-specific names (ADK and LangGraph spans) can differ slightly between versions.

### New invoice (`process_invoice`)

Started by `invoice-monitor`. One trace per invoice, with session `run_id`.

```text
invoice.process_invoice                          chain     invoice-monitor       scores: workflow_success, recommendation
└─ orchestrator.process_invoice                  agent     invoice-monitor
   └─ invocation / agent_run [orchestrator_agent]          orchestrator-agent
      ├─ call_llm                                          decide the next agent
      ├─ extraction_agent (AgentTool → A2A)
      │  └─ agent_run [extraction_agent]                   extraction-agent
      │     ├─ call_llm
      │     └─ extract_invoice_text (MCP call)
      │        └─ extract_invoice_text           tool      extraction-mcp
      │           └─ rai.prompt_injection        guardrail (only when flagged)
      ├─ translation_agent
      │  └─ … translate_invoice                  tool      translation-mcp
      │        ├─ bedrock.converse               generation  translation
      │        └─ bedrock.converse               generation  confidence estimate
      ├─ validation_agent
      │  └─ … receive_invoice → internal_validation → read_references → call_erp
      │        → check_business_references → business_validation (ChatBedrockConverse)
      │        → calculate_outcome  [→ rai.human_oversight when approval is downgraded]
      ├─ reporting_agent
      │  └─ … generate_report                    tool      reporting-mcp
      └─ indexing_agent
         └─ … index_invoice                      tool      indexing-mcp
```

For an English invoice, `translate_invoice` has no `bedrock.converse` children because the translator returns the text unchanged (`translation_status: "not_required"`). A Redis cache hit also skips the translation generation.

### Reviewer revalidation (`revalidate_invoice`)

Started by `POST /validate` on `agent-api`. It has the same structure, but the orchestrator calls only `validation_agent → reporting_agent → indexing_agent`. The root is `invoice.revalidate_invoice` with session `run_id` (a new run for each revalidation).

### Chat (`chat`)

```text
orchestrator.chat                                agent     agent-api     session: thread_id
└─ invocation / agent_run [orchestrator_agent]             orchestrator-agent
   ├─ call_llm
   └─ rag_agent (AgentTool → A2A)
      └─ LangGraph                                         rag-agent
         ├─ retrieval_node     (ChatBedrockConverse: query understanding)
         ├─ augmentation_node  (ChatBedrockConverse: reranking)
         ├─ generation_node    (LiteLLM: model routing + answer)
         ├─ reflection_node    (RAGAS metrics)
         └─ … repeated up to max_retry_count while the RAGAS score ≤ 0.7
   [rai.chat_input_blocked / chat_input_redacted / chat_output_blocked / chat_output_redacted]
```

If the API gateway's early input screen blocks a question, the orchestrator is never called. The trace then contains only `rai.chat_input_blocked` (source `agent_api`). A cached answer has no LangGraph spans.

## Sessions, IDs, and correlation with the database

| Langfuse field | Value | Same value in PostgreSQL |
| --- | --- | --- |
| Session ID of an invoice trace | `run_id` (UUID) | `audit.workflow_runs.run_id` |
| Session ID of a chat trace | `thread_id` (for example `chat:…`) | LangGraph `checkpoints.thread_id`, `audit.rai_events.thread_id` |
| `thread_id` of a new invoice | Same as its `run_id` (set by the monitor) | `audit.invoice_audit.thread_id` |
| `thread_id` of a revalidation | The source invoice's `thread_id`, so all audit versions of an invoice share one history | `audit.invoice_audit.thread_id` |

Guardrail events inside MCP tools are recorded with the run state's `thread_id`. For a new invoice that equals the `run_id`. For a revalidation, the `rai.*` observation can therefore carry the source invoice's thread ID as its session while the surrounding tool span carries the revalidation `run_id`. It stays in the same trace either way.

To go from a Langfuse trace to the stored data:

```sql
-- Run state, completed steps, and step errors of a traced run
SELECT workflow, status, completed_steps, errors, updated_at
FROM audit.workflow_runs WHERE run_id = '<session id>';

-- Audit rows written by generate_report for that run's invoice
SELECT invoice_id, invoice_number, validation_status, recommendation, processed_at
FROM audit.invoice_audit WHERE thread_id = '<thread id>' ORDER BY processed_at;

-- Guardrail decisions persisted for the run or thread
SELECT created_at, source, event_type, action, details
FROM audit.rai_events
WHERE run_id = '<run id>' OR thread_id = '<thread id>'
ORDER BY created_at;
```

## Scores

[`execute_invoice_workflow`](../agent/app/common/invoice_workflows.py) adds trace-level scores to the `invoice.<workflow>` root after it checks the **persisted** run state (not the LLM's summary):

| Score | Type | Values | When |
| --- | --- | --- | --- |
| `workflow_success` | Numeric | `1` | `generate_report` completed. Indexing failures only log a warning and still score `1`. |
| `workflow_success` | Numeric | `0` (comment: error summary) | The run ended without an audit report (`WorkflowFailedError`). |
| `recommendation` | Categorical | `approve`, `reject`, `manual_review` | Successful runs with a recommendation. |

Use these scores in Langfuse dashboards to chart success rates and recommendation mix over time, by environment, or by release.

## Responsible AI observations

Every guardrail decision is sent through [`record_rai_event`](../agent/app/guardrails/events.py). It writes the decision to the `rai.audit` logger, opens a `rai.<event_type>` observation of type `guardrail` (input `{source, action}`; metadata holds `source`, `event_type`, `action`, `run_id`, `thread_id`, and `details`), and, for services on the data network, inserts a row in `audit.rai_events`.

Details contain pattern names, categories, and counts, never the sensitive text that triggered the guardrail. Filter on observation type **Guardrail** or on names that start with `rai.` to review guardrail activity. The full event catalog is in [responsible-ai.md](responsible-ai.md#guardrail-event-catalog).

The A2A agent containers (orchestrator and specialists) can't reach PostgreSQL. Their guardrail decisions (`plan_violation`, `invalid_request`, `run_scope_rewrite`, `tool_budget_exceeded`, `missing_run_scope`) appear **only in logs and Langfuse**. Langfuse is therefore the main place to audit agent-scoping guardrails.

## Data privacy

> [!IMPORTANT]
> Traces contain full LLM prompts and responses. ADK, LangChain, and translator generations include invoice text, translated text, chat questions, and answers. The `SensitiveDataFilter` that masks sensitive data in **logs** doesn't apply to **traces**.

Before you enable tracing with real invoices:

- Prefer a self-hosted Langfuse server inside your trust boundary, or confirm that Langfuse Cloud's data handling is acceptable.
- Set `LANGFUSE_TRACING_ENABLED=false` in environments where trace content isn't allowed.
- Lower `LANGFUSE_SAMPLE_RATE` to trace only part of the requests.
- To mask data before export, pass a `mask` function to the `Langfuse(...)` constructor in `init_observability` (for example one that calls `app.guardrails.detectors.redact`). The project doesn't do this by default.
- Keep `LANGFUSE_SECRET_KEY` in `.env` or a secret store, never in source control.

Guardrail observations are safe by design: their details carry only pattern names and counts.

## Failure isolation

Tracing must never break invoice processing. That's why:

- Without keys, `_client` stays `None`, `span()` yields `_NoopSpan`, and `instrument_app` returns immediately.
- If the client or an instrumentation fails to initialize, a warning is logged and the service runs without that part.
- If an observation fails to start, update, score, or end, a warning is logged and the step keeps its result. The application's own exceptions are re-raised unchanged.
- `record_rai_event` catches tracing errors separately from database persistence, so neither can block the other.
- Spans are exported asynchronously in batches. A slow or unreachable Langfuse server doesn't add latency to requests. Spans that can't be delivered are dropped.

## Using the Langfuse UI

- **Follow one invoice:** open **Sessions** and search for the `run_id`, which the monitor logs as `Started invoice workflow run <run_id> for <file>`. You can also filter **Traces** by name `invoice.process_invoice`.
- **Find failures:** filter traces by score `workflow_success = 0`, or filter observations by level `ERROR` (failed tool steps, orchestrator errors) or `WARNING` (blocked steps).
- **See why an invoice went to manual review:** open the `calculate_outcome` tool observation and look for a `rai.human_oversight` child. Its metadata lists the human-review reasons.
- **Check LLM cost and latency:** use the generation views for `call_llm` (ADK agents), `bedrock.converse` (translation), and LangChain model calls. Token usage is recorded where the provider returns it.
- **Compare environments or versions:** filter by `environment` (`LANGFUSE_TRACING_ENVIRONMENT`) and `release` (`LANGFUSE_RELEASE`).
- **Follow a chat thread:** open the session with the chat `thread_id` (for example `chat:…`).

## Extending tracing

### Trace a new workflow step

Steps that go through `run_step` are traced automatically as `tool` observations. Return a `StepOutcome` whose `summary` contains the values you want to see as output:

```python
@mcp.tool()
def my_step(run_id: str) -> dict:
    return run_step(run_id, "my_step", _my_step, requires=("previous_step",))
```

### Add a custom observation

```python
from app.common.observability import span

with span("erp.lookup", as_type="span", input={"po_number": po}) as obs:
    record = erp.get_purchase_order(po)
    obs.update(output={"found": record is not None})
```

For a direct model call, use `as_type="generation"` and pass `model=...`, `model_parameters=...`, and later `obs.update(usage_details={"input": ..., "output": ...})`, as `LanguageTranslator._invoke_bedrock` does.

### Add a score

Call `observation.score(name, value, comment=...)` on any handle. Strings become categorical scores and numbers become numeric scores. Scores attach to the trace, not to the observation.

### Instrument a new service

Call `configure_logging()` (or `init_observability()`) at startup, and `instrument_app(app)` after you create the Starlette or FastAPI app and add its middleware. Use httpx for outgoing calls so trace headers propagate.

## Known gaps and limitations

- **Direct LiteLLM calls in the RAG pipeline aren't recorded as generations.** `generation_node` calls `litellm.completion` for model routing and answering, and the RAGAS metrics in `reflection_node` call `litellm.acompletion`. These calls appear only inside their LangGraph node span, without prompts or token usage. To capture them, add an OpenTelemetry instrumentation for LiteLLM (for example `openinference-instrumentation-litellm`) and enable it in `init_observability`.
- **Embedding calls aren't traced.** Bedrock embedding calls made through `langchain_qdrant` during indexing and retrieval aren't separate observations.
- **HTTP hop spans may be hidden.** The httpx and Starlette spans exist mainly to carry context. Langfuse SDK v4 (what `langfuse>=3,<5` installs today) exports only Langfuse, `gen_ai.*`, and known LLM-instrumentation spans by default, so plain HTTP spans aren't shown. Observations from downstream services still share the trace ID. To see HTTP hops, pass a custom `should_export_span` callback to `Langfuse(...)`.
- **`streamlit-ui` and `mock-erp` aren't instrumented.** Traces start at `agent-api` or `invoice-monitor`. ERP requests carry trace headers, but the mock ERP doesn't record spans.
- **Agent guardrail events aren't in PostgreSQL** (see [Responsible AI observations](#responsible-ai-observations)).

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No traces at all | Look for `Langfuse tracing enabled` in the container logs. If you see `disabled`, the keys aren't in the container environment: confirm `.env` and recreate the containers (`docker compose up -d --force-recreate`). |
| `Langfuse disabled: …` or `Tracing instrumentation … unavailable` warnings | The image was built without the tracing packages. Rebuild with `docker compose up --build`. |
| Traces arrive from some services only | Check that each container can reach `LANGFUSE_HOST` (Cloud: outbound internet; self-hosted on the host: `host.docker.internal` plus `extra_hosts` on Linux). Set `LANGFUSE_DEBUG=true` on one service to see exporter errors. |
| Self-hosted server rejects data or traces don't show | The server is too old for the SDK. Upgrade to a supported Langfuse version (see the compatibility matrix). |
| A run is split across several traces | A hop didn't propagate headers, usually a client that doesn't use httpx or a server that wasn't passed to `instrument_app`. |
| Traces appear with a delay | Spans are exported in batches. Lower `LANGFUSE_FLUSH_INTERVAL` while debugging. |
| Wrong project or region | Keys are project-specific, and EU and US Cloud are separate hosts. Match `LANGFUSE_HOST` to the region of the keys. |
