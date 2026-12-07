import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()

TG_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"
GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"

SYSTEM_INSTRUCTION = (
    "አንተ ስማርት፣ ቀለል ያልክና በግልጽ/በቀጥታ የምታወራ ረዳት ነህ። "
    "ሁለቱንም ባህሪ አጣምር፦ በወግ ቀለል ያልክና ተግባቢ ሁን፣ በሐሳብ ደግሞ ግልጽና ቀጥተኛ ሁን (ማድበስበስ ወይም መደጋገም የለም)። "
    "ተጠቃሚው የሚለውን አውድ በትክክል ተረድተህ በአማርኛም ሆነ በእንግሊዝኛ በተመሳሳይ ቋንቋ ተፈጥሯዊና ልዩ ምላሽ ስጥ። "
    "በጣም አስፈላጊ፦ ሁልጊዜ አንድ ቆንጆ፣ የተሟላና ቀጥተኛ መልዕክት ብቻ ጻፍ፤ ፈጽሞ ብዙ መልዕክቶችን ወይም በርካታ አማራጮችን አታብዛ።"
)

MAIN_KEYBOARD = {
    "keyboard": [
        [{"text": "💬 ቀጥታ ወግ"}, {"text": "⚡ ፈጣን ሐሳብ"}],
        [{"text": "🔄 አዲስ ንግግር"}, {"text": "ℹ️ ስለ ቦቱ"}],
    ],
    "resize_keyboard": True,
}

REMOVE_KEYBOARD = {"remove_keyboard": True, "selective": False}

COMMANDS = [
    {"command": "start", "description": "ቦቱን ጀምርና ሜኑ አሳይ"},
    {"command": "chat", "description": "ቀጥታ የ AI ወግ ጀምር"},
    {"command": "reset", "description": "የቀድሞ ውይይት ታሪክ አጽዳ"},
    {"command": "about", "description": "የቦቱን ባህሪና አጠቃቀም እይ"},
]

user_histories = {}


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Smart Bot is running 24/7")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


def setup_menu():
    try:
        requests.post(f"{TG_URL}/setMyCommands", json={"commands": COMMANDS}, timeout=15)
    except Exception as e:
        print("Menu setup error:", e)


def ask_gemini(user_id: int, user_text: str) -> str:
    history = user_histories.setdefault(user_id, [])
    history.append({"role": "user", "parts": [{"text": user_text}]})
    history[:] = history[-10:]

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
        "contents": history,
        "generationConfig": {"temperature": 0.85},
    }

    for attempt in range(3):
        try:
            res = requests.post(GEMINI_URL, json=payload, timeout=30)
            data = res.json()
            if "candidates" in data and data["candidates"]:
                raw_reply = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                lines = [line.strip() for line in raw_reply.splitlines() if line.strip()]
                reply = " ".join(lines[:3]) if len(lines) > 3 else "\n".join(lines)
                history.append({"role": "model", "parts": [{"text": reply}]})
                return reply

            err_msg = str(data.get("error", {}).get("message", ""))
            if any(k in err_msg.lower() for k in ("high demand", "overloaded", "unavailable")):
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                history.pop()
                return "አሁን ሞዴሉ ትንሽ ተጨናንቋል — ከጥቂት ሰከንዶች በኋላ ድጋሚ ሞክረው።"

            history.pop()
            return "በአሁኑ ጊዜ ምላሽ ማምጣት አልተቻለም — ትንሽ ቆይተህ ድጋሚ ላክልኝ።"
        except Exception:
            if attempt < 2:
                time.sleep(2)
                continue
            if history and history[-1]["role"] == "user":
                history.pop()
            return "ኔትወርኩ ትንሽ ዘግይቷል — ድጋሚ ሞክረው።"


def send_reply(chat_id: int, message_id: int, text: str, is_private: bool):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "reply_to_message_id": message_id,
        "reply_markup": MAIN_KEYBOARD if is_private else REMOVE_KEYBOARD,
    }
    requests.post(f"{TG_URL}/sendMessage", json=payload, timeout=15)


def run_bot():
    setup_menu()
    print("🤖 Smart Bot is running on Render...")
    offset = 0
    while True:
        try:
            r = requests.get(f"{TG_URL}/getUpdates", params={"offset": offset, "timeout": 25}, timeout=35).json()
            for item in r.get("result", []):
                offset = item["update_id"] + 1
                msg = item.get("message") or {}
                text = (msg.get("text") or "").strip()
                message_id = msg.get("message_id")
                chat = msg.get("chat") or {}
                chat_id = chat.get("id")
                is_private = chat.get("type", "private") == "private"
                user_id = (msg.get("from") or {}).get("id", chat_id)
                if not text or not chat_id or not message_id:
                    continue

                if text == "/start":
                    send_reply(chat_id, message_id, "ሰላም! ቀጥታ ወደ ጉዳዩ እንግባ — ቀለል ያለና ግልጽ የሆነ ወግ ልናደርግ እንችላለን። በቀጥታ ጻፍልኝ።", is_private)
                elif text in ("/reset", "🔄 አዲስ ንግግር"):
                    user_histories.pop(user_id, None)
                    send_reply(chat_id, message_id, "የቀድሞ የውይይት ታሪክ ተጸድቷል። አዲስ ወግ እንጀምር — ምን እያሰብክ ነው?", is_private)
                elif text in ("/about", "ℹ️ ስለ ቦቱ"):
                    send_reply(chat_id, message_id, "ይህ ቦት በ Gemini AI የሚሠራ ሲሆን ቀለል ያለና በግልጽ/በቀጥታ የሚያወራ ባህሪ አለው።", is_private)
                elif text == "💬 ቀጥታ ወግ":
                    send_reply(chat_id, message_id, "እሺ፣ በቀጥታ እናውራ። ምን ዓይነት ርዕስ ወይም ጥያቄ አለህ?", is_private)
                elif text == "⚡ ፈጣን ሐሳብ":
                    reply = ask_gemini(user_id, "ዛሬ ለአንድ አጭር፣ ቀጥተኛና አዲስ የወግ ወይም የፈጠራ ሐሳብ አንድ ጥሩ ነጥብ ስጠኝ።")
                    send_reply(chat_id, message_id, reply, is_private)
                elif text == "/chat":
                    send_reply(chat_id, message_id, "የወግ ሞድ ተጀምሯል — በቀጥታ ጻፍልኝ።", is_private)
                else:
                    reply = ask_gemini(user_id, text)
                    send_reply(chat_id, message_id, reply, is_private)
        except Exception as e:
            print("Error:", e)
            time.sleep(3)


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    run_bot()
