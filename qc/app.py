"""Flask application for the outbound QC checkpoint drill."""

from __future__ import annotations

import os
import time

from flask import Flask, jsonify, render_template, request

from .checkpoint import CheckpointManager, DrillError, IntakeRejected

DB_PATH_ENV = "QC_DB_PATH"
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=os.path.join(PROJECT_ROOT, "templates"),
        static_folder=os.path.join(PROJECT_ROOT, "static"),
    )
    app.json.ensure_ascii = False

    db_path = db_path or os.environ.get(DB_PATH_ENV, "data/qc.db")
    manager = CheckpointManager(db_path)
    recovery = manager.recover_on_startup()
    app.extensions["qc"] = manager
    app.extensions["qc_recovery"] = recovery

    def manager_of() -> CheckpointManager:
        return app.extensions["qc"]

    @app.errorhandler(IntakeRejected)
    def handle_intake_rejected(exc: IntakeRejected):
        # 503 + resend flag: the device knows this input must be resent.
        return jsonify({
            "ok": False,
            "error": str(exc),
            "reason": exc.reason,
            "resend": True,
            "waited_ms": round(exc.waited_ms, 1),
        }), 503

    @app.errorhandler(DrillError)
    def handle_drill_error(exc: DrillError):
        return jsonify({"ok": False, "error": str(exc), "resend": False}), 400

    @app.get("/")
    def index():
        state = manager_of().state()
        return render_template(
            "index.html",
            initial_state=state,
            recovery=app.extensions.get("qc_recovery"),
        )

    @app.get("/healthz")
    def healthz():
        return jsonify({"ok": True})

    @app.get("/api/state")
    def api_state():
        return jsonify(manager_of().state())

    @app.get("/api/recovery")
    def api_recovery():
        return jsonify(app.extensions.get("qc_recovery"))

    @app.post("/api/scan")
    def api_scan():
        received_mono = time.monotonic()  # the budget starts at receipt
        body = request.get_json(silent=True) or request.form
        result = manager_of().submit_scan(
            parcel_id=body.get("parcel_id", ""),
            barcode=body.get("barcode", ""),
            operator=body.get("operator", "operator"),
            lock_timeout_ms=body.get("lock_timeout_ms"),
            received_mono=received_mono,
        )
        return jsonify({"ok": True, "received": True, "record": result})

    @app.post("/api/weight")
    def api_weight():
        received_mono = time.monotonic()  # the budget starts at receipt
        body = request.get_json(silent=True) or request.form
        result = manager_of().submit_weight(
            parcel_id=body.get("parcel_id", ""),
            gross_grams=body.get("gross_grams", ""),
            operator=body.get("operator", "operator"),
            lock_timeout_ms=body.get("lock_timeout_ms"),
            received_mono=received_mono,
        )
        return jsonify({"ok": True, "received": True, "record": result})

    @app.post("/api/lock-hold")
    def api_lock_hold():
        body = request.get_json(silent=True) or request.form
        result = manager_of().start_lock_hold(body.get("hold_ms", 1500))
        return jsonify({"ok": True, **result}), 202

    @app.post("/api/pause")
    def api_pause():
        body = request.get_json(silent=True) or request.form
        paused = str(body.get("paused", "")).lower() in ("1", "true", "yes", "on")
        result = manager_of().set_paused(paused, operator=body.get("operator", "duty"))
        return jsonify({"ok": True, **result})

    @app.post("/api/save")
    def api_save():
        body = request.get_json(silent=True) or request.form
        result = manager_of().start_save(
            mode=body.get("mode", "wait"),
            simulate_failure=str(body.get("simulate_failure", "")).lower()
            in ("1", "true", "yes", "on"),
            operator=body.get("operator", "duty"),
            delay_seconds=body.get("delay_seconds", 0),
        )
        return jsonify({"ok": True, **result}), 202

    @app.post("/api/seed")
    def api_seed():
        body = request.get_json(silent=True) or request.form
        result = manager_of().seed_upstream(body.get("count", 6))
        return jsonify({"ok": True, **result})

    @app.post("/api/reset")
    def api_reset():
        result = manager_of().reset()
        app.extensions["qc_recovery"] = manager_of().recover_on_startup()
        return jsonify({"ok": True, **result})

    return app


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    create_app().run(host="0.0.0.0", port=port, threaded=True)
