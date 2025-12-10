"""Cloud Run entry point for Diff Viewer Web UI."""

import os
from datetime import datetime
from flask import Flask, render_template, request, jsonify, redirect, url_for

import sys
sys.path.insert(0, "/app")

from shared.config import get_config_from_env
from shared.models import Severity, ReviewStatus
from shared.storage import StorageClient, FirestoreClient
from shared.logging_utils import setup_logging, get_logger
from diff_engine import DiffEngine


app = Flask(__name__, template_folder="templates", static_folder="static")

# Setup logging
setup_logging("viewer", level=os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger("viewer")


def get_firestore():
    """Get Firestore client."""
    config = get_config_from_env()
    return FirestoreClient(
        urls_collection=config.storage.firestore_collection_urls,
        findings_collection=config.storage.firestore_collection_findings,
        snapshots_collection=config.storage.firestore_collection_snapshots,
    )


def get_storage():
    """Get Storage client."""
    config = get_config_from_env()
    return StorageClient(
        bucket_name=config.storage.bucket,
        prefix=config.storage.snapshot_prefix,
    )


@app.route("/", methods=["GET"])
def index():
    """Dashboard view."""
    firestore = get_firestore()

    # Get recent batches
    batches = firestore.list_batches(limit=10)

    # Get findings summary
    summary = firestore.get_findings_summary()

    # Get recent open findings
    open_findings = firestore.get_pending_findings()[:10]

    return render_template(
        "index.html",
        batches=batches,
        summary=summary,
        open_findings=open_findings,
    )


@app.route("/findings", methods=["GET"])
def list_findings():
    """List findings with filters."""
    firestore = get_firestore()

    # Get filters
    batch_id = request.args.get("batch_id")
    severity = request.args.get("severity")
    status = request.args.get("status", "Open")
    page = request.args.get("page", 1, type=int)
    per_page = 20

    # Build query
    if batch_id:
        findings = firestore.get_findings_by_batch(batch_id)
    else:
        findings = firestore.get_pending_findings()

    # Filter by status
    if status and status != "All":
        findings = [f for f in findings if f.get("review_status") == status]

    # Filter by severity
    if severity:
        findings = [f for f in findings if f.get("severity") == severity]

    # Sort by created_at desc
    findings.sort(key=lambda x: x.get("created_at", datetime.min), reverse=True)

    # Paginate
    total = len(findings)
    start = (page - 1) * per_page
    end = start + per_page
    paginated_findings = findings[start:end]

    return render_template(
        "findings.html",
        findings=paginated_findings,
        total=total,
        page=page,
        per_page=per_page,
        batch_id=batch_id,
        severity=severity,
        status=status,
    )


@app.route("/findings/<finding_id>", methods=["GET"])
def view_finding(finding_id: str):
    """View a single finding with diff."""
    firestore = get_firestore()
    storage = get_storage()

    # Get finding
    finding = firestore.get_finding(finding_id)
    if not finding:
        return render_template("error.html", message="Finding not found"), 404

    # Get current and previous snapshots
    url_hash = finding.get("url_hash", "")
    batch_id = finding.get("batch_id", "")

    current_text = storage.load_snapshot_text(batch_id, url_hash)
    current_html = storage.load_snapshot_html(batch_id, url_hash)
    current_meta = storage.load_snapshot_meta(batch_id, url_hash)

    # Get previous batch
    previous_batch = storage.get_previous_batch(batch_id)
    previous_text = ""
    previous_meta = {}

    if previous_batch:
        previous_text = storage.load_snapshot_text(previous_batch, url_hash)
        previous_meta = storage.load_snapshot_meta(previous_batch, url_hash)

    # Compute diff
    diff_engine = DiffEngine()
    diff_result = diff_engine.compute_diff(
        previous_text,
        current_text,
        previous_meta,
        current_meta,
    )

    return render_template(
        "finding_detail.html",
        finding=finding,
        current_text=current_text,
        previous_text=previous_text,
        current_meta=current_meta,
        previous_meta=previous_meta,
        diff_result=diff_result,
        diff_html=_generate_diff_html(previous_text, current_text),
    )


@app.route("/findings/<finding_id>/review", methods=["POST"])
def review_finding(finding_id: str):
    """Mark finding as reviewed or dismissed."""
    firestore = get_firestore()

    data = request.get_json() or request.form
    status = data.get("status", "Reviewed")
    reviewed_by = data.get("reviewed_by", "anonymous")

    if status not in ["Reviewed", "Dismissed", "Open"]:
        return jsonify({"error": "Invalid status"}), 400

    firestore.update_finding_status(finding_id, status, reviewed_by)

    if request.is_json:
        return jsonify({"status": "success", "new_status": status})
    else:
        return redirect(url_for("view_finding", finding_id=finding_id))


@app.route("/url/<url_hash>", methods=["GET"])
def view_url_history(url_hash: str):
    """View history for a specific URL."""
    firestore = get_firestore()
    storage = get_storage()

    # Get URL record
    url_record = firestore.get_url_record(url_hash)
    if not url_record:
        return render_template("error.html", message="URL not found"), 404

    # Get all batches
    batches = storage.list_batches(limit=20)

    # Get snapshots for this URL
    snapshots = []
    for batch_id in batches:
        meta = storage.load_snapshot_meta(batch_id, url_hash)
        if meta:
            snapshots.append({
                "batch_id": batch_id,
                "timestamp": meta.get("crawled_at", ""),
                "title": meta.get("title", ""),
                "checksum": meta.get("checksum", ""),
                "word_count": meta.get("word_count", 0),
            })

    return render_template(
        "url_history.html",
        url_record=url_record,
        snapshots=snapshots,
    )


@app.route("/compare", methods=["GET"])
def compare_snapshots():
    """Compare two snapshots side by side."""
    storage = get_storage()

    url_hash = request.args.get("url_hash", "")
    batch1 = request.args.get("batch1", "")
    batch2 = request.args.get("batch2", "")

    if not url_hash or not batch1 or not batch2:
        return render_template("error.html", message="Missing parameters"), 400

    # Load snapshots
    text1 = storage.load_snapshot_text(batch1, url_hash)
    text2 = storage.load_snapshot_text(batch2, url_hash)
    meta1 = storage.load_snapshot_meta(batch1, url_hash)
    meta2 = storage.load_snapshot_meta(batch2, url_hash)

    # Compute diff
    diff_engine = DiffEngine()
    diff_result = diff_engine.compute_diff(text1, text2, meta1, meta2)

    return render_template(
        "compare.html",
        url_hash=url_hash,
        batch1=batch1,
        batch2=batch2,
        text1=text1,
        text2=text2,
        meta1=meta1,
        meta2=meta2,
        diff_result=diff_result,
        diff_html=_generate_diff_html(text1, text2),
    )


@app.route("/batches", methods=["GET"])
def list_batches():
    """List all crawl batches."""
    firestore = get_firestore()

    batches = firestore.list_batches(limit=50)

    return render_template(
        "batches.html",
        batches=batches,
    )


@app.route("/batches/<batch_id>", methods=["GET"])
def view_batch(batch_id: str):
    """View batch details."""
    firestore = get_firestore()

    batch = firestore.get_batch(batch_id)
    if not batch:
        return render_template("error.html", message="Batch not found"), 404

    findings = firestore.get_findings_by_batch(batch_id)

    # Group findings by severity
    findings_by_severity = {}
    for f in findings:
        sev = f.get("severity", "Info")
        if sev not in findings_by_severity:
            findings_by_severity[sev] = []
        findings_by_severity[sev].append(f)

    return render_template(
        "batch_detail.html",
        batch=batch,
        findings=findings,
        findings_by_severity=findings_by_severity,
    )


@app.route("/api/export", methods=["GET"])
def export_findings():
    """Export findings as CSV."""
    import csv
    import io

    firestore = get_firestore()

    batch_id = request.args.get("batch_id")
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")

    # Get findings
    if batch_id:
        findings = firestore.get_findings_by_batch(batch_id)
    else:
        findings = firestore.get_pending_findings()

    # Build CSV
    output = io.StringIO()
    writer = csv.writer(output)

    # Header
    writer.writerow([
        "Finding ID",
        "URL",
        "Severity",
        "Score",
        "Rules Triggered",
        "Diff Summary",
        "Status",
        "Created At",
        "Reviewed At",
        "Reviewed By",
    ])

    # Rows
    for f in findings:
        rules = ", ".join([r.get("rule_id", "") for r in f.get("rules_triggered", [])])
        writer.writerow([
            f.get("finding_id", ""),
            f.get("url", ""),
            f.get("severity", ""),
            f.get("score", 0),
            rules,
            f.get("diff_summary", "")[:200],
            f.get("review_status", ""),
            f.get("created_at", ""),
            f.get("reviewed_at", ""),
            f.get("reviewed_by", ""),
        ])

    output.seek(0)

    return app.response_class(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=findings.csv"}
    )


def _generate_diff_html(old_text: str, new_text: str) -> str:
    """Generate HTML diff with highlighting.

    Args:
        old_text: Previous text
        new_text: Current text

    Returns:
        HTML string with diff highlighting
    """
    import difflib

    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()

    differ = difflib.HtmlDiff(wrapcolumn=80)

    try:
        return differ.make_table(
            old_lines,
            new_lines,
            fromdesc="Previous",
            todesc="Current",
            context=True,
            numlines=3,
        )
    except Exception as e:
        logger.error(f"Failed to generate HTML diff: {e}")
        return "<p>Unable to generate diff visualization</p>"


@app.route("/health", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({"status": "healthy", "service": "viewer"})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
