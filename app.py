# === [APP.PY 總入口 START] ===
import os
from flask import Flask, redirect
from genie_app import genie_bp
from genie_proj_module import proj_bp
from todo_module import todo_bp
from tag_module import tag_bp
from ops_app import ops_bp

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "assistant-hub-secret-2026")

# 掛載 Genie 及其功能模組（全部走 /genie 前綴）
app.register_blueprint(genie_bp, url_prefix="/genie")
app.register_blueprint(proj_bp, url_prefix="/genie")
app.register_blueprint(todo_bp, url_prefix="/genie")
app.register_blueprint(tag_bp, url_prefix="/genie")

# 掛載 Ops 及其共用 To-Do / Tools 模組（加上獨立 name= 避免 Blueprint 撞名）
app.register_blueprint(ops_bp, url_prefix="/ops")
app.register_blueprint(todo_bp, url_prefix="/ops", name="ops_todo_bp")
app.register_blueprint(tag_bp, url_prefix="/ops", name="ops_tag_bp")

@app.route("/")
def index():
    return redirect("/genie/app")

@app.route("/health")
def health():
    return {"status": "ok", "services": ["genie", "ops"]}, 200

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
# === [APP.PY 總入口 END] ===
