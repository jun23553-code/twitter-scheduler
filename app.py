#!/usr/bin/env python3
"""
Twitter 推文管理后台 - 可部署到 Render/Railway 公开发布
本地: python3 app.py  →  http://localhost:5050
"""
import json, os, sys, time, threading, secrets
from datetime import datetime
from pathlib import Path
from functools import wraps
from urllib.request import Request, urlopen
from urllib.error import URLError

from flask import Flask, request, jsonify, send_from_directory, session, redirect
from dotenv import load_dotenv

DIR = Path(__file__).parent
load_dotenv(DIR / ".env")

app = Flask(__name__)
app.secret_key = os.getenv("APP_SECRET") or secrets.token_hex(32)

ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")

# ============================================================
#  登录验证
# ============================================================

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not ADMIN_PASSWORD:
            return f(*args, **kwargs)
        if session.get("logged_in"):
            return f(*args, **kwargs)
        return jsonify({"error": "请先登录", "need_login": True}), 401
    return decorated

@app.route("/login")
def login_page():
    return send_from_directory(str(DIR), "login.html")

@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json()
    if data.get("password") == ADMIN_PASSWORD:
        session["logged_in"] = True
        return jsonify({"ok": True})
    return jsonify({"error": "密码错误"}), 403

@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})

# ============================================================
#  Twitter 发布核心
# ============================================================

class Poster:
    def __init__(self):
        self.client = None
        self._init_client()

    def _init_client(self):
        try:
            import tweepy
            keys = {
                "consumer_key": os.getenv("TWITTER_API_KEY", ""),
                "consumer_secret": os.getenv("TWITTER_API_KEY_SECRET", ""),
                "access_token": os.getenv("TWITTER_ACCESS_TOKEN", ""),
                "access_token_secret": os.getenv("TWITTER_ACCESS_TOKEN_SECRET", ""),
            }
            if not all(keys.values()):
                return False
            self.client = tweepy.Client(**keys)
            return True
        except Exception:
            return False

    def post(self, text):
        if not self.client:
            self._init_client()
        if not self.client:
            return None, "Twitter 未配置（检查 .env）"
        if isinstance(text, list):
            return self._post_thread(text)
        return self._post_one(text)

    def _post_one(self, text):
        try:
            resp = self.client.create_tweet(text=text)
            return resp.data["id"], None
        except Exception as e:
            return None, str(e)

    def _post_thread(self, texts):
        tids, last = [], None
        for t in texts:
            try:
                resp = self.client.create_tweet(
                    text=t,
                    **( {"in_reply_to_tweet_id": last} if last else {} )
                )
                last = resp.data["id"]
                tids.append(last)
                time.sleep(2)
            except Exception as e:
                return tids, str(e)
        return tids, None

poster = Poster()

# ============================================================
#  文件操作
# ============================================================

POSTS_FILE = DIR / "posts.json"
LOG_FILE = DIR / "posted_log.json"

def read_posts():
    if not POSTS_FILE.exists():
        return []
    with open(POSTS_FILE) as f:
        return json.load(f)

def write_posts(posts):
    with open(POSTS_FILE, "w") as f:
        json.dump(posts, f, indent=2, ensure_ascii=False)

def read_log():
    if not LOG_FILE.exists():
        return []
    with open(LOG_FILE) as f:
        return json.load(f)

def write_log(entry):
    log = read_log()
    log.append(entry)
    with open(LOG_FILE, "w") as f:
        json.dump(log, f, indent=2, ensure_ascii=False)

# ============================================================
#  后台调度
# ============================================================

def scheduler_loop():
    while True:
        try:
            posts = read_posts()
            now = datetime.now()
            changed = False
            for p in posts:
                if p.get("status") != "pending":
                    continue
                st = p.get("scheduled_time", "")
                if not st:
                    continue
                try:
                    if datetime.strptime(st, "%Y-%m-%d %H:%M") <= now:
                        print(f"[{now:%H:%M:%S}] 定时发布: {str(p.get('text'))[:40]}")
                        tid, err = poster.post(p["text"])
                        if tid:
                            p["status"] = "posted"
                            p["posted_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
                            p["tweet_id"] = tid
                            p.pop("error_msg", None)
                            write_log(dict(p))
                        else:
                            p["status"] = "failed"
                            p["error_msg"] = err
                            print(f"  失败: {err}")
                        changed = True
                except ValueError:
                    pass
            if changed:
                write_posts(posts)
        except Exception as e:
            print(f"调度错误: {e}")
        time.sleep(1)

# ============================================================
#  API
# ============================================================

@app.route("/")
def index():
    if ADMIN_PASSWORD and not session.get("logged_in"):
        return redirect("/login")
    return send_from_directory(str(DIR), "index.html")

@app.route("/api/status")
@login_required
def api_status():
    return jsonify({
        "configured": bool(
            os.getenv("TWITTER_API_KEY") and os.getenv("TWITTER_API_KEY_SECRET")
            and os.getenv("TWITTER_ACCESS_TOKEN") and os.getenv("TWITTER_ACCESS_TOKEN_SECRET")
        ),
        "has_password": bool(ADMIN_PASSWORD),
        "ai_configured": bool(os.getenv("DEEPSEEK_API_KEY")),
    })

@app.route("/api/posts", methods=["GET", "POST", "DELETE", "PUT"])
@login_required
def api_posts():
    if request.method == "GET":
        posts = read_posts()
        log = read_log()
        return jsonify({"posts": posts, "log": log[-30:]})

    if request.method == "POST":
        data = request.get_json()
        text = data.get("text", "").strip()
        scheduled = data.get("scheduled_time", "")
        action = data.get("action", "schedule")
        if not text:
            return jsonify({"error": "内容不能为空"}), 400
        post_id = f"p_{datetime.now().strftime('%Y%m%d%H%M%S')}"

        if action == "now":
            tid, err = poster.post(text)
            if err:
                return jsonify({"error": err}), 500
            entry = {
                "id": post_id, "text": text, "status": "posted",
                "posted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "tweet_id": tid,
            }
            posts = read_posts(); posts.append(entry)
            write_posts(posts); write_log(entry)
            return jsonify({"ok": True, "id": post_id, "tweet_id": tid})

        posts = read_posts()
        posts.append({
            "id": post_id, "text": text,
            "scheduled_time": scheduled or datetime.now().strftime("%Y-%m-%d %H:%M"),
            "status": "pending",
        })
        write_posts(posts)
        return jsonify({"ok": True, "id": post_id})

    if request.method == "PUT":
        data = request.get_json()
        pid = data.get("id")
        text = data.get("text", "").strip()
        if not text:
            return jsonify({"error": "内容不能为空"}), 400
        posts = read_posts()
        for p in posts:
            if p.get("id") == pid:
                p["text"] = text
                p["scheduled_time"] = data.get("scheduled_time", p.get("scheduled_time", ""))
                p["status"] = "pending"
                p.pop("error_msg", None)
                write_posts(posts)
                return jsonify({"ok": True})
        return jsonify({"error": "找不到"}), 404

    if request.method == "DELETE":
        pid = request.get_json().get("id")
        posts = [p for p in read_posts() if p.get("id") != pid]
        write_posts(posts)
        return jsonify({"ok": True})

@app.route("/api/publish", methods=["POST"])
@login_required
def api_publish():
    pid = request.get_json().get("id")
    posts = read_posts()
    for p in posts:
        if p.get("id") == pid:
            tid, err = poster.post(p["text"])
            if err:
                p["status"] = "failed"
                p["error_msg"] = err
                write_posts(posts)
                return jsonify({"error": err}), 500
            p["status"] = "posted"
            p["posted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            p["tweet_id"] = tid
            p.pop("error_msg", None)
            write_posts(posts)
            write_log(dict(p))
            return jsonify({"ok": True, "tweet_id": tid})
    return jsonify({"error": "找不到"}), 404

@app.route("/api/retry", methods=["POST"])
@login_required
def api_retry():
    """重试所有失败的推文"""
    posts = read_posts()
    failed = [p for p in posts if p.get("status") == "failed"]
    if not failed:
        return jsonify({"ok": True, "count": 0, "msg": "没有失败的推文"})
    results = []
    for p in failed:
        tid, err = poster.post(p["text"])
        if tid:
            p["status"] = "posted"
            p["posted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            p["tweet_id"] = tid
            p.pop("error_msg", None)
            write_log(dict(p))
            results.append({"id": p["id"], "ok": True})
        else:
            p["error_msg"] = err
            results.append({"id": p["id"], "ok": False, "error": err})
    write_posts(posts)
    return jsonify({"ok": True, "count": len(failed), "results": results})

@app.route("/api/generate", methods=["POST"])
@login_required
def api_generate():
    """AI 生成推文内容"""
    api_key = os.getenv("DEEPSEEK_API_KEY", "")
    if not api_key:
        return jsonify({"error": "请先在 .env 中配置 DEEPSEEK_API_KEY"}), 400

    data = request.get_json()
    topic = data.get("topic", "").strip()
    style = data.get("style", "professional")
    count = data.get("count", 1)

    if not topic:
        return jsonify({"error": "请输入主题"}), 400

    style_prompts = {
        "professional": "专业、有深度，适合知识分享类账号",
        "casual": "轻松、口语化，像在和朋友聊天",
        "thread": f"用中文生成一个 {count} 条的 Twitter Thread（用 ---- 分隔每条），每条不超过 280 字。风格：有洞察、有节奏感，前两条抓眼球，后面展开分析。",
        "viral": "钩子感强、适合病毒传播，前几个字就要抓住注意力",
    }

    if style == "thread":
        system_prompt = style_prompts["thread"]
        user_prompt = f"主题：{topic}"
    else:
        system_prompt = f"你是 Twitter 推文写手。用中文写推文，风格：{style_prompts.get(style, style_prompts['professional'])}。只输出推文正文，别加引号或说明。"
        user_prompt = f"写 {count} 条关于「{topic}」的推文，每条用数字序号分隔。每条不超过 280 字。"

    try:
        req = Request(
            "https://api.deepseek.com/v1/chat/completions",
            data=json.dumps({
                "model": "deepseek-chat",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "max_tokens": 1024,
                "temperature": 0.8,
            }).encode(),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
        )
        resp = json.loads(urlopen(req, timeout=30).read())
        content = resp["choices"][0]["message"]["content"].strip()
        return jsonify({"ok": True, "content": content, "style": style})
    except URLError as e:
        return jsonify({"error": f"API 请求失败: {str(e)}"}), 500
    except Exception as e:
        return jsonify({"error": f"生成失败: {str(e)}"}), 500

# ============================================================
#  启动
# ============================================================

def main():
    threading.Thread(target=scheduler_loop, daemon=True).start()

    port = int(os.getenv("PORT", 5050))
    print("=" * 50)
    print("  Twitter 推文管理后台")
    print(f"  http://localhost:{port}")
    if ADMIN_PASSWORD:
        print(f"  管理员密码已设置")
    print("=" * 50)
    app.run(host="0.0.0.0", port=port, debug=False)

if __name__ == "__main__":
    main()
