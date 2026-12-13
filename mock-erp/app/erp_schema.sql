CREATE SCHEMA IF NOT EXISTS erp;

-- ERP vendor master
CREATE TABLE IF NOT EXISTS erp.vendors (
    vendor_id VARCHAR(64) PRIMARY KEY,
    vendor_name VARCHAR(255) NOT NULL,
    country VARCHAR(100),
    currency CHAR(3),
    source_record JSONB NOT NULL DEFAULT '{}'::jsonb
);

-- ERP SKU master
CREATE TABLE IF NOT EXISTS erp.sku_master (
    item_code VARCHAR(64) PRIMARY KEY,
    category VARCHAR(100),
    uom VARCHAR(32),
    gst_rate NUMERIC(7,4),
    source_record JSONB NOT NULL DEFAULT '{}'::jsonb
);

-- One row per purchase order
CREATE TABLE IF NOT EXISTS erp.purchase_orders (
    po_number VARCHAR(64) PRIMARY KEY,
    vendor_id VARCHAR(64) NOT NULL
        REFERENCES erp.vendors(vendor_id),
    currency CHAR(3),
    source_record JSONB NOT NULL DEFAULT '{}'::jsonb
);

-- One row per purchase-order item
CREATE TABLE IF NOT EXISTS erp.po_lines (
    id BIGSERIAL PRIMARY KEY,
    po_number VARCHAR(64) NOT NULL
        REFERENCES erp.purchase_orders(po_number) ON DELETE CASCADE,
    item_code VARCHAR(64) NOT NULL
        REFERENCES erp.sku_master(item_code),
    description TEXT,
    qty NUMERIC(14,3) NOT NULL CHECK (qty >= 0),
    unit_price NUMERIC(16,4) NOT NULL CHECK (unit_price >= 0),
    currency CHAR(3),
    source_record JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS ix_po_lines_po
ON erp.po_lines(po_number);

CREATE INDEX IF NOT EXISTS ix_po_lines_item
ON erp.po_lines(item_code);
