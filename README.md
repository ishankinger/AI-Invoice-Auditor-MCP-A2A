# AI Invoice Auditor

AI Invoice Auditor is a document-processing and review application for checking supplier invoices against purchase orders and reference data. It extracts invoice content, translates non-English text, validates invoice fields and line items, records an audit trail, and produces a report for human review. A Streamlit interface provides invoice review and a chat experience over previously indexed invoices and reports. The repository includes a mock ERP service and sample reference data so the application can run as a self-contained development environment.

The processing logic runs as a multi-agent system: a Google ADK orchestrator agent coordinates specialist agents over the Agent2Agent (A2A) protocol, and each specialist agent uses tools served by its own Model Context Protocol (MCP) server.

## Features

- Multi-agent architecture: an LLM orchestrator (Google ADK) calls extraction, translation, validation, reporting, indexing, and RAG agents over A2A; each specialist's tools are served by a dedicated MCP server.
- Watches an incoming directory for PDF, DOCX, and PNG invoices.
- Extracts text from documents, using OCR for image-based content.
- Detects source language and translates invoice text to English with Amazon Bedrock.
- Checks required fields, supported currencies, invoice totals, and purchase order, vendor, and SKU references.
- Applies configurable tolerances and produces an approval, rejection, or manual-review recommendation.
- Saves invoice audit data, human decisions, agent workflow runs, and chat checkpoints in PostgreSQL.
- Writes HTML reports to `data/reports` and indexes invoice/report text in Qdrant for retrieval-assisted chat.
- Provides a Streamlit interface for reviewing and editing invoice data, recording a human decision, revalidating corrections, and chatting with the assistant.
- Applies Responsible AI guardrails across agents, MCP tools, and chat: prompt-injection and harmful-content screening, sensitive-data masking, deterministic agent and tool scoping, translation-fidelity checks, human-oversight rules, and an auditable record of every guardrail decision. See [docs/responsible-ai.md](docs/responsible-ai.md).
- Optional end-to-end tracing with Langfuse: one trace per invoice or chat request across the API, orchestrator, A2A agents, MCP tools, and LLM calls, with workflow scores and guardrail observations. See [docs/observability.md](docs/observability.md).

## Documentation

| Document | Contents |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | A2A/MCP architecture, code structure, run store, orchestrator callbacks, tool catalog, validation decision logic, RAG pipeline, request flows, data model, deployment topology, and how to extend the system |
| [docs/responsible-ai.md](docs/responsible-ai.md) | Responsible AI guardrails: where each applies, policy reference, detectors, human oversight, guardrail event catalog, and audit trail |
| [docs/observability.md](docs/observability.md) | Langfuse tracing: setup, how context propagates across containers, the `observability.py` API, trace anatomy, sessions, scores, data privacy, and troubleshooting |

## Architecture

```text
  Streamlit UI :8501 ──HTTP──► agent-api :8000 ──┐            invoice-monitor (data/incoming)
                                                 |                   |
                                                 │ A2A               │ A2A
                                                 |                   |
                                                 ▼                   ▼
                ┌──────────── orchestrator-agent :8100 (Google ADK LlmAgent) ──────────────────────────┐
                |                |               |                  |                   |              |
                │ A2A            │ A2A           │ A2A              │ A2A               │ A2A          │ A2A
                |                |               |                  |                   |              |
                ▼                ▼               ▼                  ▼                   ▼              ▼
        extraction-agent    translation-agent   validation-agent  reporting-agent   indexing-agent   rag-agent
                |                |               |                    |              |                |
              :8101            :8102            :8103                 :8104          :8105            :8106
                │ MCP            │ MCP           │ MCP                │ MCP          │ MCP        (LangGraph RAG pipeline)
                |                |               |                    |              |          
                ▼                ▼               ▼                    ▼              ▼       
        extraction-mcp   translation-mcp      validation-mcp     reporting-mcp   indexing-mcp
              :9101            :9102            :9103            :9104          :9105
                |                |               |                 |              |
                └────────────────┴───────┬───────┴─────────────────┴──────────────┘
                                         |
                                         ▼
                  PostgreSQL :5432 · Redis · Qdrant :6333 · Mock ERP :8001
```

The orchestrator is a Google ADK LLM agent whose tools are the remote A2A agents. The extraction, translation, validation, reporting, and indexing agents are Google ADK LLM agents that use `McpToolset` to call the tools of their own MCP server; those tools contain the logic of the former LangGraph workflow nodes. The RAG agent wraps the unchanged LangGraph RAG pipeline (retrieval → augmentation → generation → reflection with retries) in an A2A server. Agents exchange only a `run_id`; invoice state is stored per workflow run in PostgreSQL and every tool step is recorded there.

See [docs/architecture.md](docs/architecture.md) for the full architecture, code structure, request flows, tool catalog, and network layout.

Docker Compose runs these services. All agent, MCP, API, and monitor containers use the single `ai-invoice-auditor-agent:1.0` image.

| Service | Purpose | Host address |
| --- | --- | --- |
| `streamlit-ui` | Invoice review and chat interface | <http://localhost:8501> |
| `agent-api` | FastAPI gateway for chat, history, and revalidation; calls the orchestrator | <http://localhost:8000> |
| `invoice-monitor` | Watches `data/incoming` and starts `process_invoice` runs | Internal |
| `orchestrator-agent` | Google ADK orchestrator (A2A, port 8100) | Internal |
| `extraction-agent` / `extraction-mcp` | Document text extraction and OCR (ports 8101 / 9101) | Internal |
| `translation-agent` / `translation-mcp` | Language detection, translation, field parsing (ports 8102 / 9102) | Internal |
| `validation-agent` / `validation-mcp` | Rule, ERP reference, and business validation (ports 8103 / 9103) | Internal |
| `reporting-agent` / `reporting-mcp` | JSON/HTML reports and audit persistence (ports 8104 / 9104) | Internal |
| `indexing-agent` / `indexing-mcp` | Qdrant indexing for chat (ports 8105 / 9105) | Internal |
| `rag-agent` | LangGraph RAG chat pipeline over A2A (port 8106) | Internal |
| `agent-migrate` | One-shot schema bootstrap; also builds the shared agent image | — |
| `mock-erp` | Purchase order, vendor, and SKU lookup API | <http://localhost:8001> |
| `postgres` | ERP records, audit records, workflow runs, and chat checkpoints | <http://localhost:5432> |
| `qdrant` | Vector storage used by invoice chat | <http://localhost:6333> |
| `redis` | Translation/chat cache | Internal to Compose network |

The containers are attached to three bridge networks: `agent-net` for A2A traffic between the orchestrator and agents, `mcp-net` (internal) for traffic between each agent and its MCP server, and `invoice-net` for the databases, ERP, and UI.

## Requirements

- Docker Engine and the Docker Compose plugin
- AWS credentials with access to the configured Amazon Bedrock chat, translation, and embedding models in the selected region
- Enough disk space for container images and the PostgreSQL and Qdrant volumes

The agent image includes Tesseract OCR (English, German, and Spanish) and Poppler utilities for PDF processing. No local Python installation is needed when using Docker Compose.

## Quick start

1. Create a local environment file:

   ```bash
   cp .env.example .env
   ```

2. Edit `.env`. Set a strong local `POSTGRES_PASSWORD` and configure AWS credentials using the standard AWS credential chain (for example, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, or an attached role). Confirm the AWS region and model IDs are available to your account. The `.env.example` file contains model and workflow settings; replace any example values with valid settings for your AWS account.

3. Start the stack from the repository root:

   ```bash
   docker compose up --build
   ```

   The first startup builds the application images, initializes the ERP and audit database schemas, loads the mock ERP JSON data, and starts the services. The agent image is built once and shared by every agent, MCP server, API, and monitor container. Wait until the `agent-api` container reports healthy; it becomes healthy after the orchestrator and all agents are up.

4. Open <http://localhost:8501> to use the interface. The agent's FastAPI documentation is available at <http://localhost:8000/docs>; the mock ERP API documentation is at <http://localhost:8001/docs>.

To stop the containers while preserving database and vector data, run:

```bash
docker compose down
```

To also remove persisted PostgreSQL and Qdrant data, run `docker compose down -v`. This permanently deletes the data held in those Compose volumes.

## Processing invoices

Place a supported invoice file in `data/incoming/`:

```text
data/incoming/invoice-001.pdf
```

The `invoice-monitor` container scans this directory every `POLL_SECONDS` (5 seconds by default) and waits for the file size and modification time to remain stable across scans before processing it. For each stable file it creates a workflow run and sends a `process_invoice` request to the orchestrator, which calls the extraction, translation, validation, reporting, and indexing agents in order. Supported extensions are configured in `config/rules.yaml` and default to `.pdf`, `.docx`, and `.png`. The same file is identified by SHA-256 checksum and is skipped after a successful prior audit unless `REPROCESS_EXISTING=true` is set.

Processed files remain in the incoming directory. Audit records and recommendations are stored in PostgreSQL, reports are written to `data/reports/`, and the Streamlit interface reads available audit records from the database. A same-basename `.meta.json` file may be placed beside an invoice to supply source metadata; see `agent/app/monitoring/invoice_monitor.py` for the accepted metadata fields.

The UI supports reviewing invoice headers and line items, recording a human accept/reject decision, and submitting edited values for revalidation. Revalidation sends a `revalidate_invoice` request to the orchestrator (validation → reporting → indexing agents), creates a new audit version, and records changed fields as human feedback.

Each run's state, completed tool steps, and errors are stored in `audit.workflow_runs`, which is useful when tracing a run through the agents. With Langfuse enabled, the same `run_id` is the session ID of the run's trace.

## Configuration

### Environment variables

Compose reads `.env` for database credentials and model settings. Common settings include:

| Variable | Purpose |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | PostgreSQL database and application credentials; all are required by Compose. |
| `AWS_REGION` | AWS region used for translation and AWS-backed model calls. |
| `BEDROCK_TRANSLATION_MODEL_ID` | Bedrock model used to translate invoice text. |
| `BEDROCK_VALIDATION_MODEL_ID` | Optional Bedrock model for the advisory business-validation summary. Without it, the deterministic audit runs alone. |
| `CHAT_MODEL_ID`, `CHAT_REGION_NAME` | Chat and reasoning model configuration. The Google ADK agents also use this Bedrock model through LiteLLM. |
| `AGENT_MODEL`, `AGENT_MODEL_REGION` | Optional LiteLLM model string (for example `bedrock/<model-id>`) and region for the ADK agents, overriding `CHAT_MODEL_ID`. |
| `A2A_TIMEOUT_SECONDS`, `MCP_TIMEOUT_SECONDS` | Optional timeouts for agent-to-agent calls (default 900) and MCP tool calls (default 600). |
| `THREADS_CACHE_TTL_SECONDS` | Optional cache lifetime of the API's chat-thread list (default 30). |
| `ROUTER_MODEL`, `NOVA_MODEL`, `CLAUDE_MODEL`, `COHERE_MODEL` | LiteLLM model strings used by the RAG generation step (router and candidate answer models). All four must be set. |
| `EMBEDDING_MODEL_ID`, `EMBEDDING_REGION_NAME` | Embedding model and region used for Qdrant indexing/retrieval. |
| `COLLECTION_NAME` | Qdrant collection used for invoice and report chunks. |
| `POLL_SECONDS`, `FILE_STABILITY_SCANS` | Incoming-file polling and stability settings. |
| `REPROCESS_EXISTING` | When `true`, allow checksum-matched invoices to be processed again. Defaults to `false`. |
| `TESSERACT_LANGUAGES` | Installed OCR languages, default `eng+deu+spa`. |
| `MIN_PDF_EMBEDDED_TEXT_CHARS` | Minimum embedded PDF text before OCR is used. |
| `RAI_POLICY_FILE` | Responsible AI policy file; Compose sets `/config/rai_policy.yaml`. |
| `BEDROCK_GUARDRAIL_ID`, `BEDROCK_GUARDRAIL_VERSION`, `BEDROCK_GUARDRAIL_REGION` | Optional Amazon Bedrock guardrail applied to chat questions and answers. |
| `INTERNAL_AUTH_TOKEN` | Optional shared token; when set, A2A agents and MCP servers require it as a bearer token. |
| `REDIS_CACHE_TTL_SECONDS` | Optional lifetime of cached translations (default 2592000, 30 days). |
| `TRANSLATION_PROMPT_FILE` | Optional path of a custom translation prompt JSON file inside the container. |
| `LOG_LEVEL` | Optional log level of the agent containers (default `INFO`). |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | Optional Langfuse tracing. Both keys enable it. See [Observability](#observability-langfuse). |
| `LANGFUSE_TRACING_ENVIRONMENT`, `LANGFUSE_RELEASE`, `LANGFUSE_TRACING_ENABLED` | Optional trace environment (default `development`), release label, and on/off switch. |

The agent containers read additional settings such as `DATABASE_URL`, `CHECKPOINT_URL`, `MOCK_ERP_BASE_URL`, `QDRANT_URL`, `REDIS_URL`, `INCOMING_DIR`, `REPORTS_DIR`, and `RULES_FILE` from the Compose service configuration. Agent and MCP server addresses default to the Compose service names and can be overridden with `<NAME>_AGENT_URL` (for example `VALIDATION_AGENT_URL`) and `<NAME>_MCP_URL` (for example `VALIDATION_MCP_URL`). Keep AWS credentials out of source control and never commit `.env`.

### Invoice rules

Edit [`config/rules.yaml`](config/rules.yaml) to change required header and line-item fields, expected data types, accepted currencies, comparison tolerances, recommendation policies, reporting options, and supported file types. The monitor and validation workflow load these rules at startup and processing time. For example, the current configuration defines a 5% unit-price tolerance, 0% quantity and total tolerances, and a 95% translation-confidence threshold for automatic approval after the deterministic checks pass.

Responsible AI guardrails are configured in [`config/rai_policy.yaml`](config/rai_policy.yaml): chat limits and refusal text, sensitive-data types to mask, translation-quality thresholds, the invoice amount above which approval always needs a human reviewer, and agent tool-call limits. See [docs/responsible-ai.md](docs/responsible-ai.md).

The RAG assistant persona is configured in [`config/personas.yaml`](config/personas.yaml) and loaded for each generated answer. Docker Compose mounts `./config` read-only at `/config` in the agent containers, so persona edits are available without rebuilding the image. Prompt templates, including the instructions of each ADK agent (`*_agent_prompt.json`), are stored as JSON files in [`agent/app/prompts/`](agent/app/prompts/).

## API overview

The `agent-api` service is a FastAPI gateway. Every endpoint except `/health` sends an A2A request to the orchestrator agent, which delegates to the agent responsible for the operation. Interactive request/response schemas are documented at <http://localhost:8000/docs> while the stack is running.

| Endpoint | Orchestrator operation | Description |
| --- | --- | --- |
| `GET /health` | — | Check Redis, PostgreSQL, and orchestrator availability. |
| `POST /chat` | `chat` → RAG agent | Ask the RAG assistant. Accepts `query` and optional `thread_id`. |
| `GET /threads` | `chat_threads` → RAG agent | List persisted chat threads (cached briefly). |
| `GET /history?thread_id=...` | `chat_history` → RAG agent | Read a chat thread's message history. |
| `POST /validate` | `revalidate_invoice` → validation, reporting, indexing agents | Revalidate edited invoice fields against rules and ERP references. The response includes the `run_id` of the workflow run. |

The mock ERP exposes `GET /po/{po_number}`, `GET /vendor/{vendor_id}`, and `GET /sku/{item_code}`. It reads its data from PostgreSQL, seeded at service startup from `mock-erp/app/erp_mock/` JSON files.

Example chat request:

```bash
curl -X POST http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"Which invoices have unresolved discrepancies?","thread_id":"chat:demo"}'
```

## Repository layout

```text
agent/                        Agent image: API gateway, monitor, agents, MCP servers
  main.py                     FastAPI gateway (calls the orchestrator over A2A)
  app/orchestrator_agent/     Google ADK orchestrator and its A2A server
  app/extraction_agent/       ADK agent, A2A server, extraction MCP server, PDF/DOCX/OCR extractor
  app/translation_agent/      ADK agent, A2A server, translation MCP server, translator, field parser, Redis cache
  app/validation_agent/       ADK agent, A2A server, validation MCP server
  app/reporting_agent/        ADK agent, A2A server, reporting MCP server
  app/indexing_agent/         ADK agent, A2A server, indexing MCP server
  app/rag_agent/              A2A wrapper around the LangGraph RAG pipeline
  app/common/                 Topology settings, A2A/MCP hosting, run store, orchestrator client, Langfuse tracing
  app/guardrails/             Responsible AI policy, detectors, agent/tool/chat guardrails, service auth
  app/api/                    Revalidation logic and API schemas
  app/monitoring/             Incoming-directory monitor
docs/architecture.md          A2A/MCP architecture, code structure, and request flows
docs/responsible-ai.md        Responsible AI guardrails
docs/observability.md         Langfuse tracing and observability
mock-erp/               Mock ERP API, database schema, and seed data
streamlit-ui/           Invoice review and chat interface
config/                 Validation rules, personas, and Responsible AI policy
agent/app/prompts/      Translation, validation, and RAG prompt templates
data/incoming/          Drop supported invoice files here
data/output/            Reserved output mount
data/reports/           Generated HTML reports
compose.yaml             Local multi-service deployment
```

## Development notes

Each service has its own `requirements.txt` and Dockerfile. The recommended local development environment is Docker Compose because it provides the PostgreSQL, Redis, Qdrant, and mock ERP dependencies expected by the application. The PostgreSQL schemas are initialized from `mock-erp/app/erp_schema.sql` and `agent/app/audit_schema.sql` when the database volume is first created. The `agent-migrate` service reapplies the idempotent `audit_schema.sql` on every startup, so existing volumes receive new tables such as `audit.workflow_runs`.

To run one agent role outside Compose, use the same modules the containers run, for example `python -m app.validation_agent.validator_server` (MCP server) and `python -m app.validation_agent.server` (A2A agent), with the `<NAME>_AGENT_URL` and `<NAME>_MCP_URL` variables pointing at reachable services.

The repository doesn't include an automated test suite. The guardrail modules need only PyYAML and no services; see [Checking the guardrails locally](docs/responsible-ai.md#checking-the-guardrails-locally) for a quick check of policy changes.

The mock ERP seed script clears and reloads the ERP reference tables whenever its container starts. Do not use it against a real ERP database. Changing initialization SQL does not update an already initialized PostgreSQL volume; recreate the volume only when you intentionally want a fresh development database.

## Observability (Langfuse)

All agents, MCP servers, the RAG agent, the API gateway, and the monitor send traces to [Langfuse](https://langfuse.com) when these variables are set in `.env` (Langfuse Cloud or a self-hosted Langfuse v3+ server):

```text
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com      # or https://us.cloud.langfuse.com / your host
LANGFUSE_TRACING_ENVIRONMENT=development      # optional
LANGFUSE_TRACING_ENABLED=true                 # set to false to switch tracing off
```

Without the keys, tracing does nothing, and tracing failures never affect invoice processing. Rebuild the agent image after you change tracing dependencies (`docker compose up --build`). Each container logs `Langfuse tracing enabled` or `disabled` at startup.

- **One trace per request:** W3C trace context (`traceparent`, `baggage`) is propagated over the A2A and MCP HTTP calls, so a request through the API or monitor → orchestrator → specialist agent → MCP tool appears as a single trace.
- **Sessions:** traces are grouped by `run_id` (invoice workflows, same as `audit.workflow_runs.run_id`) or `thread_id` (chat).
- **LLM calls:** ADK agents (OpenInference), the LangGraph RAG pipeline and Bedrock advisory review (LangChain instrumentation), and the translator's direct Bedrock calls (a `generation` with token usage) are recorded with their full prompts and responses.
- **Tool steps:** every workflow step (`run_step`) is a `tool` observation with its status. Failed steps are marked `ERROR` and blocked steps `WARNING`.
- **Scores:** each invoice workflow records `workflow_success` (1/0) and a categorical `recommendation` (approve / reject / manual_review).
- **Guardrails:** every Responsible AI decision is a `rai.<event_type>` `guardrail` observation.
- Shared code lives in [`agent/app/common/observability.py`](agent/app/common/observability.py).

> [!IMPORTANT]
> Traces contain invoice text, translations, and chat content, and the log masking filter doesn't apply to them. Disable tracing or use a self-hosted Langfuse server if that isn't acceptable.

If Langfuse runs on the Docker host, use `LANGFUSE_HOST=http://host.docker.internal:3000` (plus an `extra_hosts` entry on Linux). See [docs/observability.md](docs/observability.md) for the full guide: architecture, code walkthrough, trace anatomy, correlating traces with the database, extending tracing, known gaps, and troubleshooting.

## Troubleshooting

- **Services remain unhealthy:** run `docker compose ps` to find the unhealthy container, then `docker compose logs <service>` (for example `agent-migrate`, `orchestrator-agent`, `validation-agent`, or `validation-mcp`). Confirm the database credentials in `.env` match across services.
- **An invoice or revalidation stops partway:** query `audit.workflow_runs` for the run's `completed_steps` and `errors`, and check the logs of the agent and MCP server for the step that did not complete.
- **Translation fails with "Unable to load translation prompt":** `TRANSLATION_PROMPT_FILE` must point to a JSON prompt file inside the container. Remove the variable to use the bundled `agent/app/prompts/translation_prompt.json`.
- **Agents fail at startup with "both aws_access_key_id and aws_secret_access_key must be specified":** set both `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` (check the variable names for typos), or use `AWS_PROFILE` instead.
- **Bedrock authorization or model errors:** verify AWS credentials, region, model access, and model IDs. Credentials are read by the AWS SDK and LiteLLM inside the agent containers. The orchestrator and specialist agents need a Bedrock model that supports tool use.
- **Invoice is not picked up:** check its extension against `supported_extensions`, ensure it is in `data/incoming/`, and wait for the configured stability scans.
- **Invoice is skipped:** the monitor may have already audited the same checksum. Set `REPROCESS_EXISTING=true` for an intentional rerun.
- **OCR is unavailable or misses text:** check the configured Tesseract languages and the image/PDF quality. OCR languages need to be installed in the agent image.
- **Chat has no invoice context:** confirm invoice processing completed, the agent can reach Qdrant and Bedrock, and the configured collection and embedding model are consistent.
- **No traces in Langfuse:** run `docker compose logs agent-api | grep -i langfuse`. If tracing is disabled, check the keys in `.env` and recreate the containers. If it's enabled but nothing arrives, check that the containers can reach `LANGFUSE_HOST`. See [observability troubleshooting](docs/observability.md#troubleshooting).
- **Tracing a stuck run:** search the Langfuse session for the `run_id` to see which agent or tool step failed (level `ERROR`) or was blocked (`WARNING`).

## Data and security

This project is a development-oriented reference application. The included ERP records are mock data. The Responsible AI guardrails ([docs/responsible-ai.md](docs/responsible-ai.md)) mask sensitive data in logs, chat, and the search index, and record guardrail decisions in `audit.rai_events`; set `INTERNAL_AUTH_TOKEN` to authenticate calls between the agents and MCP servers. Langfuse traces, when enabled, contain unmasked prompts and responses ([docs/observability.md](docs/observability.md#data-privacy)). Before using real invoices, review data retention, access control, encryption, logging, model-provider data handling, and deployment security for your organization. Keep `.env` and invoice documents out of version control. The Compose configuration publishes service ports on the host for local development; restrict or remove those mappings in a production deployment.
