# === START: app.py (三系統總入口：Genie + Ops + Quant) ===
import os
from flask import Flask, jsonify, redirect
from genie_app import genie_bp
from ops_app import ops_bp
from quant_app import quant_bp

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False

app.register_blueprint(genie_bp, url_prefix="/genie")
app.register_blueprint(ops_bp, url_prefix="/ops")
app.register_blueprint(quant_bp, url_prefix="/quant")

@app.route("/")
def index():
    return redirect("/genie/app")

@app.route("/healthz")
def healthz():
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
