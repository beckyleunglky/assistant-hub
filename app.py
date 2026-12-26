# === START: app.py (三系統總入口：Genie + Ops + Quant) ===
import os
from flask import Flask, jsonify, redirect
from genie_app import genie_bp
from ops_app import ops_bp
from quant_app import quant_bp

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False
# 12 MB request cap: generous enough for a base64 receipt photo from a
# phone (shared_core separately caps the decoded image payload), small
# enough to reject abusive oversized bodies before they are parsed.
app.config["MAX_CONTENT_LENGTH"] = 12 * 1024 * 1024

app.register_blueprint(genie_bp, url_prefix="/genie")
app.register_blueprint(ops_bp, url_prefix="/ops")
app.register_blueprint(quant_bp, url_prefix="/quant")


@app.after_request
def _security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    # Deliberately no script-src/style-src CSP: the blueprints serve
    # embedded inline JS/CSS, so a strict CSP would break the app.
    # frame-ancestors alone still prevents clickjacking by other sites
    # without touching inline scripts.
    resp.headers.setdefault("Content-Security-Policy",
                            "frame-ancestors 'self'")
    return resp


@app.errorhandler(404)
def _not_found(_err):
    return jsonify({"ok": False, "error": "Not found"}), 404


@app.errorhandler(413)
def _too_large(_err):
    return jsonify({"ok": False, "error": "Request too large"}), 413


@app.errorhandler(500)
def _server_error(_err):
    # Generic message only; exception detail stays in server logs.
    return jsonify({"ok": False, "error": "Internal server error"}), 500


@app.route("/")
def index():
    return redirect("/genie/app")

@app.route("/healthz")
def healthz():
    # Shape unchanged; booleans only, no config values or secrets.
    return jsonify({
        "ok": True,
        "services": ["genie", "ops", "quant"],
        "genie_gas_configured": bool(os.environ.get("GENIE_GAS_URL")),
        "ops_gas_configured": bool(os.environ.get("OPS_GAS_URL")),
        "quant_gas_configured": bool(os.environ.get("QUANT_GAS_URL")),
        "ai_configured": bool(
            os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GROQ_API_KEY")
            or os.environ.get("OPENROUTER_API_KEY")
        ),
    })

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
# === END: app.py (三系統總入口：Genie + Ops + Quant) ===
