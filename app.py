# === [APP.PY PART 1/1 開始：Flask 總入口與 Blueprint 掛載] ===
import os
from flask import Flask, redirect
from genie_app import genie_bp
from ops_app import ops_bp

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "assistant-hub-secret-key-2026")

app.register_blueprint(genie_bp, url_prefix="/genie")
app.register_blueprint(ops_bp, url_prefix="/ops")

@app.route("/")
def index():
    return redirect("/genie/app")

@app.route("/health")
def health():
    return {"status": "ok", "services": ["genie", "ops"]}, 200

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
# === [APP.PY PART 1/1 結束：Flask 總入口與 Blueprint 掛載] ===
