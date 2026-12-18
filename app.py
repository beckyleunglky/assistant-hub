# === [APP.PY 總入口 開始] ===
import os
from flask import Flask, redirect
from genie_app import genie_bp
from proj_module import proj_bp
from todo_module import todo_bp
from tag_module import tag_bp
from ops_app import ops_bp
from ops_todo_module import ops_todo_bp
from ops_tag_module import ops_tag_bp

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "assistant-hub-secret-key-2026")

# 掛載 Genie 及其三大原版功能模組（全部走 /genie 前綴）
app.register_blueprint(genie_bp, url_prefix="/genie")
app.register_blueprint(proj_bp, url_prefix="/genie")
app.register_blueprint(todo_bp, url_prefix="/genie")
app.register_blueprint(tag_bp, url_prefix="/genie")

# 掛載 Ops 及其兩大原版功能模組（全部走 /ops 前綴）
app.register_blueprint(ops_bp, url_prefix="/ops")
app.register_blueprint(ops_todo_bp, url_prefix="/ops")
app.register_blueprint(ops_tag_bp, url_prefix="/ops")

@app.route("/")
def index():
    return redirect("/genie/app")

@app.route("/health")
def health():
    return {"status": "ok", "services": ["genie", "ops"]}, 200

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
# === [APP.PY 總入口 結束] ===
