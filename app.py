# === START: app.py (第 1 段 - 專案總入口，掛載 Genie 與 Ops) ===
import os
from flask import Flask, redirect
from genie_app import genie_bp
from ops_app import ops_bp

app = Flask(__name__)

app.register_blueprint(genie_bp, url_prefix="/genie")
app.register_blueprint(ops_bp, url_prefix="/ops")

@app.route("/")
def root_index():
    return redirect("/genie/app")

@app.route("/health")
def health_check():
    return {"status": "ok", "services": ["genie", "ops"]}, 200

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port, debug=False)
# === END: app.py (第 1 段 - 專案總入口，掛載 Genie 與 Ops) ===
