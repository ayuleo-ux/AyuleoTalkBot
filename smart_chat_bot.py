import base64
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
BOT_USERNAME = os.environ.get("BOT_USERNAME", "AyuleoTalkBot").lstrip("@").lower()
OWNER_USER_ID = int(os.environ.get("OWNER_USER_ID", "5292059620"))

TG_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"
GEMINI_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"
)

BASE_SYSTEM_INSTRUCTION = (
    "አንተ ስማርት፣ ቀለል ያልክና በቀጥታ የምታወራ ረዳት ነህ። ስምህ Smart ነው። "
    "በአንድ መልዕክት አንድ ቀጥተኛ፣ አጭርና ተፈጥሯዊ ምላሽ ብቻ ስጥ። "
    "መልስህን አታራዝም፣ በቅንፍ ውስጥ የእንግሊዝኛ ትርጉም ወይም ተጨማሪ ሐሳብ አትጨምር፣ እና ለአንድ ጥያቄ ሁለት ጊዜ አትመልስ። "
    "ተጠቃሚው በሚያወራው ቋንቋ (በአማርኛ ወይም በእንግሊዝኛ) ቀጥተኛና ግልጽ ሁን።"
)

REMOVE_KEYBOARD = {"remove_keyboard": True, "selective": False}

COMMANDS = [
    {"command": "start", "description": "ቦቱን ጀምር"},
    {"command": "chat", "description": "ከ Smart ጋር አውራ"},
    {"command": "reset", "description": "የውይይት ታሪክ አጽዳ"},
    {"command": "about", "description": "ስለ Smart ባህሪ እይ"},
]

user_histories = {}
last_group_reply_at = {}
processed_updates = set()


def get_system_instruction(user_id: int) -> str:
    if user_id == OWNER_USER_ID:
        return (
            BASE_SYSTEM_INSTRUCTION
            + " ፈጣሪህና ባለቤትህ Ayuleo ነው። Ayuleo ሲያናግርህ ፈጣሪህ/ባለቤትህ መሆኑን አውቀህ "
            "በአክብሮት፣ በቀላል ወግና በአጭር አንድ ምላሽ ብቻ መልስ ስጥ።"
        )
    return BASE_SYSTEM_INSTRUCTION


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


def clean_single_reply(raw: str, max_lines: int = 3) -> str:
    no_parens = re.sub(r"\s*\([^)]*\)", "", raw)
    lines = [line.strip() for line in no_parens.splitlines() if line.strip()]
    if not lines:
        return ""
    if len(lines) > max_lines:
        return " ".join(lines[:max_lines])
    return "\n".join(lines)


def call_gemini(contents, system_text=BASE_SYSTEM_INSTRUCTION, temperature=0.75, max_lines=3):
    payload = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": contents,
        "generationConfig": {"temperature": temperature},
    }
    for attempt in range(3):
        try:
            res = requests.post(GEMINI_URL, json=payload, timeout=35)
            data = res.json()
            if "candidates" in data and data["candidates"]:
                raw = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                cleaned = clean_single_reply(raw, max_lines=max_lines)
                return cleaned or None

            err_msg = str(data.get("error", {}).get("message", ""))
            if any(k in err_msg.lower() for k in ("high demand", "overloaded", "unavailable")):
                if attempt < 2:
                    time.sleep(2 * (attempt + 1))
                    continue
                return None
            return None
        except Exception:
            if attempt < 2:
                time.sleep(2)
                continue
            return None
    return None


def ask_gemini(user_id: int, user_text: str) -> str:
    history = user_histories.setdefault(user_id, [])
    history.append({"role": "user", "parts": [{"text": user_text}]})
    history[:] = history[-8:]

    reply = call_gemini(history, get_system_instruction(user_id), temperature=0.75, max_lines=3)
    if reply:
        history.append({"role": "model", "parts": [{"text": reply}]})
        return reply

    if history and history[-1]["role"] == "user":
        history.pop()
    return "አሁን ትንሽ ዘግይቷል — ትንሽ ቆይተህ ድጋሚ ሞክረው።"


def download_photo_base64(file_id: str) -> tuple[str | None, str]:
    try:
        info = requests.get(f"{TG_URL}/getFile", params={"file_id": file_id}, timeout=15).json()
        file_path = (info.get("result") or {}).get("file_path")
        if not file_path:
            return None, "image/jpeg"
        mime = "image/png" if file_path.lower().endswith(".png") else "image/jpeg"
        img_res = requests.get(f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}", timeout=20)
        if img_res.status_code == 200 and img_res.content:
            return base64.b64encode(img_res.content).decode("utf-8"), mime
    except Exception:
        pass
    return None, "image/jpeg"


def analyze_photo_message(user_id: int, file_id: str, caption: str, is_private: bool) -> str | None:
    b64_img, mime = download_photo_base64(file_id)
    if not b64_img:
        return None

    if is_private:
        prompt = caption if caption else "በዚህ ምስል ላይ ያለውን ነገር በአንድ አጭርና ግልጽ መልስ አብራራ ወይም መልስ ስጥ።"
    else:
        prompt = (
            "ይህ በግሩፕ የተላከ ምስል ነው። የትምህርት ጥያቄ፣ የፈተና/የመጽሐፍ ገጽ፣ ወይም ጠቃሚ እውቀት የሚጠይቅ ነገር ከሆነ "
            "መልሱንና አንድ አጭር ማብራሪያ ብቻ ስጥ። ተራ meme፣ ቀልድ ወይም ትርጉም የሌለው ምስል ከሆነ SKIP ብቻ በ።"
            + (f"\nተጨማሪ ጽሑፍ፦ {caption}" if caption else "")
        )

    contents = [
        {
            "role": "user",
            "parts": [
                {"inline_data": {"mime_type": mime, "data": b64_img}},
                {"text": prompt},
            ],
        }
    ]
    ans = call_gemini(contents, get_system_instruction(user_id), temperature=0.45, max_lines=4)
    if not ans:
        return None
    if not is_private and (ans.strip().upper().startswith("SKIP") or len(ans.strip()) < 4):
        return None
    return ans.strip()


def is_bot_called(msg: dict, text: str, bot_id: int | None) -> bool:
    lower_text = text.lower()
    if BOT_USERNAME and f"@{BOT_USERNAME}" in lower_text:
        return True
    if re.search(r"(^|\W)(smart|ስማርት)(\W|$)", lower_text):
        return True

    reply_to = msg.get("reply_to_message") or {}
    reply_from = reply_to.get("from") or {}
    if bot_id and reply_from.get("id") == bot_id:
        return True
    if BOT_USERNAME and (reply_from.get("username") or "").lower() == BOT_USERNAME:
        return True

    return False


def is_channel_like_post(msg: dict, text: str) -> bool:
    if msg.get("forward_origin") or msg.get("forward_from_chat") or msg.get("sender_chat"):
        return True
    if len(text) >= 160 and ("\n" in text or "http" in text.lower() or "t.me/" in text.lower()):
        return True
    return False


def should_comment_on_channel_post(text: str) -> str | None:
    judge_prompt = (
        "ከዚህ በታች ያለው ከቻናል የመጣ ወይም ትኩረት የሚስብ ጽሑፍ ነው። "
        "በግልጽ የሚያስገርም ነገር፣ ጥልቅ ትንታኔ የሚፈልግ ሐሳብ፣ ወይም ግራ የሚያጋባ ነጥብ ካለ "
        "አንድ አጭርና ቀጥተኛ ትንታኔ ብቻ ጻፍ። ካልሆነ SKIP ብቻ በ።\n\n"
        f"ጽሑፍ፦\n{text[:1500]}"
    )
    ans = call_gemini(
        [{"role": "user", "parts": [{"text": judge_prompt}]}],
        system_text="አንተ Smart የተባልክ አስተዋይ ረዳት ነህ። አስፈላጊ ሲሆን ብቻ አንድ አጭር ትንታኔ ትሰጣለህ፤ ካልሆነ SKIP ብቻ ትላለህ።",
        temperature=0.35,
        max_lines=3,
    )
    if not ans:
        return None
    cleaned = ans.strip()
    if cleaned.upper().startswith("SKIP") or len(cleaned) < 4:
        return None
    return cleaned


def send_reply(chat_id: int, message_id: int, text: str, is_private: bool):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "reply_to_message_id": message_id,
    }
    if not is_private:
        payload["reply_markup"] = REMOVE_KEYBOARD
    requests.post(f"{TG_URL}/sendMessage", json=payload, timeout=15)


def get_bot_id() -> int | None:
    try:
        r = requests.get(f"{TG_URL}/getMe", timeout=15).json()
        if r.get("ok"):
            return (r.get("result") or {}).get("id")
    except Exception:
        pass
    return None


def run_bot():
    setup_menu()
    bot_id = get_bot_id()
    print("🤖 Smart Bot is running on Render...")
    offset = 0

    while True:
        try:
            r = requests.get(
                f"{TG_URL}/getUpdates",
                params={"offset": offset, "timeout": 25},
                timeout=35,
            ).json()

            for item in r.get("result", []):
                update_id = item.get("update_id")
                if update_id in processed_updates:
                    continue
                processed_updates.add(update_id)
                if len(processed_updates) > 2000:
                    processed_updates.clear()

                offset = update_id + 1
                msg = item.get("message") or {}
                photos = msg.get("photo") or []
                text = (msg.get("text") or msg.get("caption") or "").strip()
                message_id = msg.get("message_id")
                chat = msg.get("chat") or {}
                chat_id = chat.get("id")
                chat_type = chat.get("type", "private")
                is_private = chat_type == "private"
                sender = msg.get("from") or {}
                user_id = sender.get("id", chat_id)

                if sender.get("is_bot") and not is_channel_like_post(msg, text):
                    continue
                if not chat_id or not message_id or (not text and not photos):
                    continue

                if is_private:
                    if photos:
                        photo_reply = analyze_photo_message(user_id, photos[-1]["file_id"], text, True)
                        send_reply(chat_id, message_id, photo_reply or "ምስሉን ማንበብ አልቻልኩም — ድጋሚ ሞክረው።", True)
                    elif text == "/start":
                        greeting = (
                            "ሰላም Ayuleo! ምን ልርዳህ?"
                            if user_id == OWNER_USER_ID
                            else "ሰላም! እኔ Smart ነኝ — ምን ልርዳህ?"
                        )
                        send_reply(chat_id, message_id, greeting, True)
                    elif text in ("/reset", "🔄 አዲስ ንግግር"):
                        user_histories.pop(user_id, None)
                        send_reply(chat_id, message_id, "የቀድሞ ውይይት ተጸድቷል። ምን አለ?", True)
                    elif text in ("/about", "ℹ️ ስለ ቦቱ"):
                        send_reply(chat_id, message_id, "እኔ Smart ነኝ — በቀጥታ ስትፈልገኝና ጥያቄ ስትጠይቀኝ የምመልስ AI ረዳት ነኝ።", True)
                    else:
                        reply = ask_gemini(user_id, text)
                        send_reply(chat_id, message_id, reply, True)
                    continue

                # በግሩፕ ውስጥ
                if text in ("/reset", f"/reset@{BOT_USERNAME}"):
                    user_histories.pop(user_id, None)
                    send_reply(chat_id, message_id, "የውይይት ታሪክህ ተጸድቷል።", False)
                    continue

                if text in ("/about", f"/about@{BOT_USERNAME}"):
                    send_reply(chat_id, message_id, "እኔ Smart ነኝ — ስሜ ሲጠራ፣ ስጠየቅ ወይም ልዩ የቻናል ፖስት/የትምህርት ጥያቄ ሲመጣ ጣልቃ እገባለሁ።", False)
                    continue

                if photos and (is_bot_called(msg, text, bot_id) or not text):
                    now = time.time()
                    if not is_bot_called(msg, text, bot_id) and now - last_group_reply_at.get(chat_id, 0) < 20:
                        continue
                    photo_reply = analyze_photo_message(user_id, photos[-1]["file_id"], text, False)
                    if photo_reply:
                        send_reply(chat_id, message_id, photo_reply, False)
                        last_group_reply_at[chat_id] = now
                    continue

                if is_bot_called(msg, text, bot_id):
                    reply = ask_gemini(user_id, text)
                    send_reply(chat_id, message_id, reply, False)
                    last_group_reply_at[chat_id] = time.time()
                    continue

                if is_channel_like_post(msg, text):
                    now = time.time()
                    if now - last_group_reply_at.get(chat_id, 0) < 25:
                        continue
                    analysis = should_comment_on_channel_post(text)
                    if analysis:
                        send_reply(chat_id, message_id, analysis, False)
                        last_group_reply_at[chat_id] = now

        except Exception as e:
            print("Error:", e)
            time.sleep(3)


if __name__ == "__main__":
    threading.Thread(target=start_health_server, daemon=True).start()
    run_bot()
