import json
import os
from pathlib import Path
from decimal import Decimal
from sqlalchemy import create_engine, text


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+psycopg://invoice_app:local_dev_password_change_me"
    "@localhost:5432/invoice_auditor",
)


def load_json(filename):
    path = Path(__file__).resolve().parent / "erp_mock" / filename
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in ("records", "data", "items", "results"):
            if isinstance(data.get(key), list):
                return data[key]
        return [data]

    raise ValueError(f"Unsupported JSON format: {filename}")


def get_value(record, *keys):
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]

    lower = {str(k).lower(): v for k, v in record.items()}

    for key in keys:
        if key.lower() in lower and lower[key.lower()] is not None:
            return lower[key.lower()]

    return None


def required(value, field):
    if value is None or str(value).strip() == "":
        raise ValueError(f"Missing required field: {field}")
    return str(value).strip()


def decimal_value(value, field):
    if value is None:
        raise ValueError(f"Missing required numeric field: {field}")
    return Decimal(str(value).replace(",", "").strip())


def main():
    vendors = load_json("vendors.json")
    po_records = load_json("po_records.json")
    skus = load_json("sku_master.json")

    engine = create_engine(DATABASE_URL, pool_pre_ping=True)

    # The transaction rolls back the import if a record fails.
    with engine.begin() as db:

        # Development-only reload: this deletes current ERP seed records.
        db.execute(text("DELETE FROM erp.po_lines"))
        db.execute(text("DELETE FROM erp.purchase_orders"))
        db.execute(text("DELETE FROM erp.sku_master"))
        db.execute(text("DELETE FROM erp.vendors"))

        for row in vendors:
            db.execute(text("""
                INSERT INTO erp.vendors
                    (vendor_id, vendor_name, country, currency, source_record)
                VALUES
                    (:id, :name, :country, :currency, CAST(:raw AS jsonb))
            """), {
                "id": required(
                    get_value(row, "vendor_id", "vendorId", "id"),
                    "vendor_id",
                ),
                "name": required(
                    get_value(row, "vendor_name", "vendorName", "name"),
                    "vendor_name",
                ),
                "country": get_value(row, "country"),
                "currency": (
                    str(get_value(row, "currency")).upper()
                    if get_value(row, "currency") else None
                ),
                "raw": json.dumps(row),
            })

        for row in skus:
            gst = get_value(row, "gst_rate", "gstRate", "gst")

            db.execute(text("""
                INSERT INTO erp.sku_master
                    (item_code, category, uom, gst_rate, source_record)
                VALUES
                    (:code, :category, :uom, :gst, CAST(:raw AS jsonb))
            """), {
                "code": required(
                    get_value(row, "item_code", "itemCode", "sku", "sku_code"),
                    "item_code",
                ),
                "category": get_value(row, "category"),
                "uom": get_value(row, "uom", "unit_of_measure"),
                "gst": Decimal(str(gst)) if gst not in (None, "") else None,
                "raw": json.dumps(row),
            })

        grouped = {}

        for row in po_records:
            po = required(
                get_value(
                    row, "po_number", "poNumber", "po", "purchase_order"
                ),
                "po_number",
            )

            vendor_id = required(
                get_value(row, "vendor_id", "vendorId"),
                "vendor_id",
            )

            # Each PO contains multiple nested line items.
            line_items = get_value(row, "line_items", "lineItems")

            if not isinstance(line_items, list) or not line_items:
                raise ValueError(
                    f"PO {po} has missing or invalid line_items"
                )

            for item in line_items:
                item_code = required(
                    get_value(
                        item, "item_code", "itemCode", "sku", "sku_code"
                    ),
                    "item_code",
                )

                qty = decimal_value(
                    get_value(item, "qty", "quantity", "ordered_qty"),
                    "qty",
                )

                price = decimal_value(
                    get_value(
                        item, "unit_price", "unitPrice", "price"
                    ),
                    "unit_price",
                )

                currency = (
                    get_value(item, "currency")
                    or get_value(row, "currency")
                )

                group = grouped.setdefault(
                    po,
                    {
                        "vendor_id": vendor_id,
                        "currency": currency,
                        "lines": [],
                    },
                )

                if group["vendor_id"] != vendor_id:
                    raise ValueError(
                        f"PO {po} has conflicting vendors"
                    )

                if group["currency"] and currency:
                    if str(group["currency"]).upper() != str(currency).upper():
                        raise ValueError(
                            f"PO {po} has conflicting currencies"
                        )

                group["currency"] = group["currency"] or currency

                # Store the nested item, not the outer PO record.
                group["lines"].append(
                    (item, item_code, qty, price)
                )

        # Insert purchase-order headers and line items.
        for po, group in grouped.items():
            db.execute(
                text("""
                    INSERT INTO erp.purchase_orders
                        (po_number, vendor_id, currency, source_record)
                    VALUES
                        (:po, :vendor, :currency, CAST(:raw AS jsonb))
                """),
                {
                    "po": po,
                    "vendor": group["vendor_id"],
                    "currency": group["currency"],
                    "raw": json.dumps({
                        "po_number": po,
                        "vendor_id": group["vendor_id"],
                    }),
                },
            )

            for item, item_code, qty, price in group["lines"]:
                db.execute(
                    text("""
                        INSERT INTO erp.po_lines
                            (
                                po_number,
                                item_code,
                                description,
                                qty,
                                unit_price,
                                currency,
                                source_record
                            )
                        VALUES
                            (
                                :po,
                                :code,
                                :description,
                                :qty,
                                :price,
                                :currency,
                                CAST(:raw AS jsonb)
                            )
                    """),
                    {
                        "po": po,
                        "code": item_code,
                        "description": get_value(
                            item,
                            "description",
                            "item_description",
                            "product_description",
                        ),
                        "qty": qty,
                        "price": price,
                        "currency": group["currency"],
                        "raw": json.dumps(item),
                    },
                )


    print(
        f"Loaded {len(vendors)} vendors, {len(skus)} SKUs, "
        f"{len(grouped)} purchase orders, {len(po_records)} PO lines."
    )


if __name__ == "__main__":
    main()
