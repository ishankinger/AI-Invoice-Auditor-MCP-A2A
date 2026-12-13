from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.queries import (
    get_purchase_order,
    get_vendor,
    get_sku,
)

app = FastAPI(title="Mock ERP API")

@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/po/{po_number}")
def read_purchase_order(
    po_number: str,
    db: Session = Depends(get_db),
):
    # API REQUEST -> ERP DATABASE QUERY happens here,
    # through get_purchase_order().
    # The agent should use this endpoint instead of querying erp.*.
    result = get_purchase_order(db, po_number)

    if result is None:
        raise HTTPException(
            status_code=404,
            detail=f"Purchase order {po_number} not found",
        )

    return result


@app.get("/vendor/{vendor_id}")
def read_vendor(
    vendor_id: str,
    db: Session = Depends(get_db),
):
    result = get_vendor(db, vendor_id)

    if result is None:
        raise HTTPException(status_code=404, detail="Vendor not found")

    return result


@app.get("/sku/{item_code}")
def read_sku(
    item_code: str,
    db: Session = Depends(get_db),
):
    result = get_sku(db, item_code)

    if result is None:
        raise HTTPException(status_code=404, detail="SKU not found")

    return result
