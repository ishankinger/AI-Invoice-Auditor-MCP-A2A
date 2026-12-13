"""HTML rendering of the invoice audit report."""
import html
from datetime import datetime, timezone
from typing import Any

STATUS_THEMES = {
    "approve": "approved",
    "approved": "approved",
    "reject": "rejected",
    "rejected": "rejected",
}

REPORT_STYLES = """
:root{--ink:#e5e9f0;--muted:#9ca3af;--line:#303238;--paper:#171719;--wash:#0d0d0f;--dark:#0d0d0f}
*{box-sizing:border-box}body{margin:0;background:var(--wash);color:var(--ink);font:14px/1.55 Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
html{scrollbar-color:#55565d #171719;scrollbar-width:thin}::-webkit-scrollbar{width:10px;height:10px}::-webkit-scrollbar-track{background:#171719}::-webkit-scrollbar-thumb{background:#55565d;border:2px solid #171719;border-radius:999px}::-webkit-scrollbar-thumb:hover{background:#777982}
main{max-width:1080px;margin:0 auto;padding:28px 20px 48px}header{padding:24px 26px;border:1px solid #303238;border-radius:10px;background:var(--dark);color:#e5e9f0;box-shadow:0 1px 3px rgba(0,0,0,.3)}
.eyebrow{font-size:11px;letter-spacing:.14em;text-transform:uppercase;opacity:.75}h1{font-size:26px;line-height:1.2;margin:8px 0}.subtitle{opacity:.82;margin:0}
.badges{display:flex;gap:8px;flex-wrap:wrap;margin-top:18px}.badge{padding:4px 10px;border-radius:999px;background:rgba(255,255,255,.12);font-size:12px;font-weight:650}.badge.approved{background:#14532d;color:#dcfce7}.badge.rejected{background:#7f1d1d;color:#fee2e2}.badge.manual-review{background:#78350f;color:#fef3c7}
section{margin-top:18px;padding:20px;border:1px solid var(--line);border-radius:10px;background:var(--paper);box-shadow:0 1px 3px rgba(0,0,0,.3)}h2{font-size:16px;margin:0 0 15px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.field,.metric{padding:12px;border:1px solid var(--line);border-radius:8px;background:#1f1f22;min-width:0}.label{display:block;color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.06em;margin-bottom:5px}.value{font-weight:650;overflow-wrap:anywhere}.metric strong{display:block;font-size:22px;margin-top:4px}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:10px 11px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{color:var(--muted);background:#222225;font-size:11px;text-transform:uppercase;letter-spacing:.05em;white-space:nowrap}td{overflow-wrap:anywhere}.number{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}.empty{color:var(--muted);padding:16px}.severity{font-weight:650;text-transform:capitalize}.errors{color:#fca5a5}footer{padding:16px 2px;color:var(--muted);font-size:11px;text-align:center}
@media(max-width:600px){main{padding:14px 10px 30px}header{padding:20px}h1{font-size:22px}section{padding:15px}}
"""


def _esc(value: Any) -> str:
    return html.escape("—" if value is None or value == "" else str(value))


def _bullet_list(items: list, css_class: str = "") -> str:
    class_attr = f" class='{css_class}'" if css_class else ""
    return f"<ul{class_attr}>" + "".join(f"<li>{_esc(item)}</li>" for item in items) + "</ul>"


def render_html_report(
    invoice: dict[str, Any],
    lines: list[dict[str, Any]],
    discrepancies: list[dict[str, Any]],
    counts: dict[str, int],
    state: dict[str, Any],
) -> str:
    invoice_id = str(invoice.get("invoice_id", "unknown"))
    status = str(state.get("validation_status", "incomplete"))
    recommendation = str(state.get("recommendation", "manual_review"))
    status_theme = STATUS_THEMES.get(recommendation.strip().lower(), "manual-review")
    title = _esc(invoice.get("invoice_number") or invoice_id)
    currency = _esc(invoice.get("currency"))

    line_rows = "".join(
        "<tr>"
        f"<td>{_esc(item.get('line_number'))}</td>"
        f"<td>{_esc(item.get('item_code'))}</td>"
        f"<td>{_esc(item.get('description'))}</td>"
        f"<td class='number'>{_esc(item.get('quantity'))}</td>"
        f"<td class='number'>{_esc(item.get('unit_price'))}</td>"
        f"<td class='number'>{_esc(item.get('line_total'))}</td>"
        "</tr>"
        for item in lines
    ) or '<tr><td colspan="6" class="empty">No line items were extracted.</td></tr>'

    discrepancy_rows = "".join(
        "<tr>"
        f"<td>{_esc(item.get('field_name'))}</td>"
        f"<td>{_esc(item.get('invoice_value'))}</td>"
        f"<td>{_esc(item.get('erp_value', item.get('expected_value')))}</td>"
        f"<td>{_esc(item.get('deviation_pct'))}</td>"
        f"<td><span class='severity'>{_esc(item.get('severity'))}</span></td>"
        f"<td>{_esc(item.get('message'))}</td>"
        "</tr>"
        for item in discrepancies
    ) or '<tr><td colspan="6" class="empty">No discrepancies found.</td></tr>'

    missing_items = state.get("missing_fields", []) or []
    missing_html = (
        _bullet_list(missing_items)
        if missing_items else "<p class='empty'>No required fields are missing.</p>"
    )

    erp_error = state.get("erp_error")
    error_items = (
        ([erp_error] if erp_error else [])
        + (state.get("reference_errors", []) or [])
        + (state.get("internal_errors", []) or [])
    )
    errors_html = (
        _bullet_list(error_items, "errors")
        if error_items else "<p class='empty'>No processing errors.</p>"
    )
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rai_html = _responsible_ai_html(state.get("responsible_ai") or {})

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Invoice audit · {title}</title>
<style>{REPORT_STYLES}</style></head><body><main>
<header><div class="eyebrow">Invoice audit report</div><h1>{title}</h1>
<p class="subtitle">{_esc(invoice.get('vendor_name'))} · Generated {_esc(generated_at)}</p>
<div class="badges"><span class="badge {status_theme}">Status: {_esc(status)}</span><span class="badge {status_theme}">Recommendation: {_esc(recommendation)}</span><span class="badge">Confidence: {_esc(invoice.get('translation_confidence'))}</span></div></header>
<section><h2>Invoice overview</h2><div class="grid">
<div class="field"><span class="label">Vendor</span><span class="value">{_esc(invoice.get('vendor_name'))}</span></div>
<div class="field"><span class="label">Vendor ID</span><span class="value">{_esc(invoice.get('vendor_id'))}</span></div>
<div class="field"><span class="label">Invoice date</span><span class="value">{_esc(invoice.get('invoice_date'))}</span></div>
<div class="field"><span class="label">Purchase order</span><span class="value">{_esc(invoice.get('po_number'))}</span></div>
<div class="field"><span class="label">Currency</span><span class="value">{currency}</span></div>
<div class="field"><span class="label">Source language</span><span class="value">{_esc(invoice.get('source_language'))}</span></div>
</div><div class="grid" style="margin-top:10px">
<div class="metric"><span class="label">Subtotal</span><strong>{_esc(invoice.get('subtotal'))} {currency}</strong></div>
<div class="metric"><span class="label">Tax</span><strong>{_esc(invoice.get('tax_amount'))} {currency}</strong></div>
<div class="metric"><span class="label">Invoice total</span><strong>{_esc(invoice.get('total_amount'))} {currency}</strong></div>
</div></section>
<section><h2>Validation findings</h2><div class="grid" style="margin-bottom:14px">
<div class="metric"><span class="label">Low</span><strong>{counts['low']}</strong></div><div class="metric"><span class="label">Medium</span><strong>{counts['medium']}</strong></div><div class="metric"><span class="label">High</span><strong>{counts['high']}</strong></div>
</div><div class="table-wrap"><table><thead><tr><th>Field</th><th>Invoice value</th><th>Reference value</th><th>Deviation</th><th>Severity</th><th>Details</th></tr></thead><tbody>{discrepancy_rows}</tbody></table></div>
<h2 style="margin-top:20px">Missing fields</h2>{missing_html}</section>
<section><h2>Line items</h2><div class="table-wrap"><table><thead><tr><th>#</th><th>Item code</th><th>Description</th><th class="number">Quantity</th><th class="number">Unit price</th><th class="number">Line total</th></tr></thead><tbody>{line_rows}</tbody></table></div></section>
<section><h2>Processing errors</h2>{errors_html}</section>
{rai_html}
<footer>Invoice ID {_esc(invoice_id)} · Extraction method {_esc(invoice.get('extraction_method'))}</footer>
</main></body></html>"""


def _responsible_ai_html(rai: dict[str, Any]) -> str:
    """Transparency section: how AI contributed and why human review is needed."""
    if not rai:
        return ""
    finding_rows = "".join(
        "<tr>"
        f"<td>{_esc(item.get('check'))}</td>"
        f"<td><span class='severity'>{_esc(item.get('severity'))}</span></td>"
        f"<td>{_esc(item.get('step'))}</td>"
        f"<td>{_esc(item.get('message'))}</td>"
        "</tr>"
        for item in rai.get("findings") or []
    ) or '<tr><td colspan="4" class="empty">No Responsible AI findings.</td></tr>'
    reasons = rai.get("human_review_reasons") or []
    reasons_html = _bullet_list(reasons) if reasons else ""
    review = "Required" if rai.get("human_review_required") else "Recommended"
    return (
        "<section><h2>Responsible AI</h2>"
        f"<p>{_esc(rai.get('decision_basis'))}</p>"
        f"<p><strong>Human review:</strong> {review}</p>{reasons_html}"
        "<div class=\"table-wrap\"><table><thead><tr><th>Check</th><th>Severity</th>"
        f"<th>Step</th><th>Message</th></tr></thead><tbody>{finding_rows}</tbody></table></div>"
        "</section>"
    )
