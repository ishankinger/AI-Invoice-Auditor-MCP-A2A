CREATE SCHEMA IF NOT EXISTS audit;
-- Invoice audit header
CREATE TABLE IF NOT EXISTS audit.invoice_audit (
    invoice_id UUID PRIMARY KEY,
    file_path VARCHAR(1024),
    file_checksum VARCHAR(64),
    extraction_method VARCHAR(32),
    raw_extracted_text TEXT,
    translated_text TEXT,
    source_language VARCHAR(16),
    translation_confidence NUMERIC(4,3),
    invoice_number VARCHAR(128),
    vendor_name VARCHAR(255),
    vendor_id VARCHAR(64),
    po_number VARCHAR(64),
    invoice_date DATE,
    currency CHAR(3),
    subtotal NUMERIC(16,2),
    tax_amount NUMERIC(16,2),
    total_amount NUMERIC(16,2),
    validation_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    recommendation VARCHAR(32),
    human_decision VARCHAR(16),
    human_decided_at TIMESTAMPTZ,
    report TEXT,
    extracted_raw JSONB NOT NULL DEFAULT '{}'::jsonb,
    thread_id VARCHAR(128),
    error_message TEXT,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE audit.invoice_audit
    ADD COLUMN IF NOT EXISTS translation_confidence NUMERIC(4,3);

ALTER TABLE audit.invoice_audit
    ADD COLUMN IF NOT EXISTS report TEXT;

ALTER TABLE audit.invoice_audit
    ADD COLUMN IF NOT EXISTS subtotal NUMERIC(16,2);

ALTER TABLE audit.invoice_audit
    ADD COLUMN IF NOT EXISTS human_decision VARCHAR(16);

ALTER TABLE audit.invoice_audit
    ADD COLUMN IF NOT EXISTS human_decided_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ix_audit_invoice_number
ON audit.invoice_audit(invoice_number);

CREATE INDEX IF NOT EXISTS ix_audit_vendor
ON audit.invoice_audit(vendor_id);

CREATE INDEX IF NOT EXISTS ix_audit_status
ON audit.invoice_audit(validation_status);

-- Invoice lines: separate rows, not an array in the header
CREATE TABLE IF NOT EXISTS audit.invoice_line_items (
    id BIGSERIAL PRIMARY KEY,
    invoice_id UUID NOT NULL
        REFERENCES audit.invoice_audit(invoice_id) ON DELETE CASCADE,
    line_number INTEGER,
    item_code VARCHAR(64),
    description TEXT,
    quantity NUMERIC(14,3),
    unit_price NUMERIC(16,4),
    line_total NUMERIC(16,2),
    currency CHAR(3)
);

-- Detected differences
CREATE TABLE IF NOT EXISTS audit.discrepancies (
    id BIGSERIAL PRIMARY KEY,
    invoice_id UUID NOT NULL
        REFERENCES audit.invoice_audit(invoice_id) ON DELETE CASCADE,
    field_name VARCHAR(64) NOT NULL,
    invoice_value TEXT,
    erp_value TEXT,
    absolute_difference NUMERIC(16,4),
    deviation_pct NUMERIC(10,4),
    severity VARCHAR(16) NOT NULL DEFAULT 'medium',
    message TEXT,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Corrections are appended; the original extracted value is preserved
CREATE TABLE IF NOT EXISTS audit.human_feedback (
    id BIGSERIAL PRIMARY KEY,
    invoice_id UUID NOT NULL
        REFERENCES audit.invoice_audit(invoice_id) ON DELETE CASCADE,
    field_name VARCHAR(64) NOT NULL,
    original_value TEXT,
    corrected_value TEXT NOT NULL,
    corrected_by VARCHAR(128),
    reason TEXT,
    corrected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    revalidated BOOLEAN NOT NULL DEFAULT FALSE
);

-- Every reviewer accept/reject action is retained independently of AI results.
CREATE TABLE IF NOT EXISTS audit.human_decisions (
    id BIGSERIAL PRIMARY KEY,
    invoice_id UUID NOT NULL
        REFERENCES audit.invoice_audit(invoice_id) ON DELETE CASCADE,
    decision VARCHAR(16) NOT NULL CHECK (decision IN ('accept', 'reject')),
    decided_by VARCHAR(128),
    reason TEXT,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_human_decisions_invoice
ON audit.human_decisions(invoice_id, decided_at);

-- Shared state of agent workflow runs. Agents exchange only the run_id over
-- A2A; MCP tools read and update the run state stored here.
CREATE TABLE IF NOT EXISTS audit.workflow_runs (
    run_id UUID PRIMARY KEY,
    workflow VARCHAR(32) NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'running',
    state JSONB NOT NULL DEFAULT '{}'::jsonb,
    completed_steps JSONB NOT NULL DEFAULT '[]'::jsonb,
    errors JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_workflow_runs_created
ON audit.workflow_runs(created_at);

-- The RAG agent's LangGraph checkpointer creates its own checkpoint tables.

-- Responsible AI guardrail decisions (blocked, redacted, flagged, escalated).
-- Details hold pattern names and counts, never the sensitive text itself.
CREATE TABLE IF NOT EXISTS audit.rai_events (
    id BIGSERIAL PRIMARY KEY,
    source VARCHAR(64) NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    action VARCHAR(32) NOT NULL,
    run_id UUID,
    thread_id VARCHAR(128),
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_rai_events_created
ON audit.rai_events(created_at);

CREATE INDEX IF NOT EXISTS ix_rai_events_type
ON audit.rai_events(event_type, created_at);
