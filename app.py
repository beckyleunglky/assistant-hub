# === [HUB_APP 1/1] START ===
# 功能：assistant-hub 統一總入口（掛載 /genie 與 /ops 兩套獨立藍圖及根目錄跳轉）
import os
from flask import Flask, redirect
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

app = Flask(__name__)

from genie_app import genie_bp
from ops_app import ops_bp

app.register_blueprint(genie_bp, url_prefix="/genie")
app.register_blueprint(ops_bp, url_prefix="/ops")

@app.route("/")
def root_redirect():
    return redirect("/genie")

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
# === [HUB_APP 1/1] END ===


