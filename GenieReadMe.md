# ✨ Assistant Hub (`genie` + `ops`)

雙系統合併架構，將個人生活總管（**Genie**）與公司行政助理（**Ops**）整合於單一 Render Web Service 中，共用 AI 雙引擎與核心功能模組，同時各自連接獨立 Google Sheets 與 PWA 桌面捷徑。

---

## 🌐 存取路徑與獨立 PWA

部署完成後可透過以下兩個獨立網址使用，並各自「加到主畫面」建立獨立 App 圖示：

* **✨ Genie 個人生活總管**：`https://onrender.com`（開啟根目錄 `/` 亦會自動跳轉至此）
* **💼 Ops 公司行政助理**：`https://onrender.com`

---

## 📂 專案檔案結構

```text
assistant-hub/
├── app.py              # Flask 總入口（註冊 /genie 與 /ops 藍圖及根目錄跳轉）
├── genie_app.py        # Genie 主程式（暖金主題、AI 引擎池、獨立 Manifest）
├── ops_app.py          # Ops 主程式（商務藍主題、自動路由攔截器、獨立 Manifest）
├── proj_module.py      # 共用 Project 專案進度看板模組
├── todo_module.py      # 共用 To-Do 多清單待辦事項模組
├── tag_module.py       # 共用 Tag 快捷指令標籤模組
├── Procfile            # Render Gunicorn 啟動設定
├── requirements.txt    # Python 依賴套件清單
└── README.md           # 專案說明文件
```

---

## ⚙️ Render 環境變數設定（Environment Variables）

在 Render Dashboard 的 **Environment** 分頁設定以下變數：

| 變數名稱 | 說明 |
| :--- | :--- |
| `GENIE_GAS_URL` | Genie 專用 Google Apps Script Web App 網址（`/exec`） |
| `GENIE_PIN` | Genie 登入驗證 PIN 碼 |
| `OPS_GAS_URL` | Ops 專用 Google Apps Script Web App 網址（`/exec`） |
| `OPS_PIN` | Ops 登入驗證 PIN 碼 |
| `GEMINI_API_KEY` | Google Gemini API Key（兩邊共用） |
| `GEMINI_MODEL` | 優先使用的 Gemini 模型名稱（選填，預設自動探索） |
| `GROQ_API_KEY` | Groq API Key（Gemini 超時或限流時自動備援） |
| `OPENROUTER_API_KEY` | OpenRouter API Key（選填備用） |

---

## 🚀 Render 部署指令

* **Build Command**：`pip install -r requirements.txt`
* **Start Command**：`gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 120`
