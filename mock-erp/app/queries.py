from sqlalchemy import text
from sqlalchemy.orm import Session


def get_purchase_order(db: Session, po_number: str):
    # ERP DATABASE QUERY:
    # This function is called by the Mock ERP API, not by the validator.
    header = db.execute(
        text("""
            SELECT po_number, vendor_id, currency
            FROM erp.purchase_orders
            WHERE po_number = :po
        """),
        {"po": po_number},
    ).mappings().first()

    if not header:
        return None

    lines = db.execute(
        text("""
            SELECT item_code, description, qty, unit_price, currency
            FROM erp.po_lines
            WHERE po_number = :po
            ORDER BY id
        """),
        {"po": po_number},
    ).mappings().all()

    return {
        "po_number": header["po_number"],
        "vendor_id": header["vendor_id"],
        "currency": (
            header["currency"].strip()
            if header["currency"] else None
        ),
        "lines": [
            {
                "item_code": line["item_code"],
                "description": line["description"],
                "qty": str(line["qty"]),
                "unit_price": str(line["unit_price"]),
                "currency": (
                    line["currency"].strip()
                    if line["currency"] else None
                ),
            }
            for line in lines
        ],
    }


def get_vendor(db: Session, vendor_id: str):
    # ERP DATABASE QUERY: Mock ERP reads the vendor master here.
    row = db.execute(
        text("""
            SELECT vendor_id, vendor_name, country, currency
            FROM erp.vendors
            WHERE vendor_id = :id
        """),
        {"id": vendor_id},
    ).mappings().first()

    if not row:
        return None

    return dict(row)


def get_sku(db: Session, item_code: str):
    # ERP DATABASE QUERY: Mock ERP reads the SKU master here.
    row = db.execute(
        text("""
            SELECT item_code, category, uom, gst_rate
            FROM erp.sku_master
            WHERE item_code = :id
        """),
        {"id": item_code},
    ).mappings().first()

    if not row:
        return None

    return {
        "item_code": row["item_code"],
        "category": row["category"],
        "uom": row["uom"],
        "gst_rate": str(row["gst_rate"]) if row["gst_rate"] is not None else None,
    }
