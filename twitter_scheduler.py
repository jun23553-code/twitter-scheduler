#!/usr/bin/env python3
"""
Twitter 定时发布器
- 从 posts.json 读取内容，按 scheduled_time 发推
- 发完记录到 posted_log.json
- 模式: --now (立即发) / --daemon (持续调度)
"""
import json, sys, os, time, signal
from datetime import datetime
from pathlib import Path

import tweepy
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.date import DateTrigger
from dotenv import load_dotenv

DIR = Path(__file__).parent
ENV_FILE = DIR / ".env"
POSTS_FILE = DIR / "posts.json"
LOG_FILE = DIR / "posted_log.json"

load_dotenv(ENV_FILE)


class TwitterBot:
    def __init__(self):
        self.client = tweepy.Client(
            consumer_key=os.getenv("TWITTER_API_KEY"),
            consumer_secret=os.getenv("TWITTER_API_KEY_SECRET"),
            access_token=os.getenv("TWITTER_ACCESS_TOKEN"),
            access_token_secret=os.getenv("TWITTER_ACCESS_TOKEN_SECRET"),
        )
        self.scheduler = BackgroundScheduler()
        signal.signal(signal.SIGINT, lambda s, f: self.shutdown())
        signal.signal(signal.SIGTERM, lambda s, f: self.shutdown())

    def shutdown(self):
        print("\n正在关闭...")
        self.scheduler.shutdown(wait=False)
        sys.exit(0)

    # ── 文件读写 ──────────────────────────

    def load_posts(self):
        if not POSTS_FILE.exists():
            return []
        with open(POSTS_FILE) as f:
            return json.load(f)

    def save_posts(self, posts):
        with open(POSTS_FILE, "w") as f:
            json.dump(posts, f, indent=2, ensure_ascii=False)

    def load_log(self):
        if not LOG_FILE.exists():
            return []
        with open(LOG_FILE) as f:
            return json.load(f)

    def log_post(self, entry):
        log = self.load_log()
        log.append(entry)
        with open(LOG_FILE, "w") as f:
            json.dump(log, f, indent=2, ensure_ascii=False)

    # ── 发推 ──────────────────────────────

    def post_tweet(self, post):
        """发单条推文，返回 tweet_id 或 None"""
        try:
            resp = self.client.create_tweet(text=post["text"])
            tid = resp.data["id"]
            print(f"  已发布: {post['text'][:50]}...  id={tid}")
            return tid
        except tweepy.TooManyRequests:
            print("  ⚠ 频率限制，等 15 分钟后重试")
            time.sleep(900)
            return self.post_tweet(post)
        except tweepy.Forbidden as e:
            print(f"  ✗ 权限错误: {e}")
            return None
        except Exception as e:
            print(f"  ✗ 发布失败: {e}")
            return None

    def post_thread(self, posts, thread_id=None):
        """发 thread（多条推文链式回复）"""
        last_tid = thread_id
        for p in posts:
            try:
                if last_tid:
                    resp = self.client.create_tweet(
                        text=p["text"], in_reply_to_tweet_id=last_tid
                    )
                else:
                    resp = self.client.create_tweet(text=p["text"])
                last_tid = resp.data["id"]
                print(f"  已发布: {p['text'][:50]}...  id={last_tid}")
                time.sleep(2)  # 间隔防限流
            except Exception as e:
                print(f"  ✗ thread 中断: {e}")
                break
        return last_tid

    # ── 发布入口 ──────────────────────────

    def publish(self, post):
        """发布单条或 thread"""
        tid = None
        if isinstance(post.get("text"), list):
            tid = self.post_thread(
                [{"text": t} for t in post["text"]]
            )
        else:
            tid = self.post_tweet(post)
        return tid

    # ── 立即模式 ──────────────────────────

    def run_now(self):
        posts = self.load_posts()
        now_posts = [p for p in posts if p.get("status") == "now"]
        if not now_posts:
            print("没有待立即发布的推文 (status=now)")
            return

        print(f"立即发布 {len(now_posts)} 条:\n")
        for p in now_posts:
            print(f"  → {p['text'] if isinstance(p['text'], str) else p['text'][0][:50]}")
            tid = self.publish(p)
            if tid:
                p["status"] = "posted"
                p["posted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                p["tweet_id"] = tid
                self.log_post(p)

        self.save_posts(posts)
        print("\n全部完成")

    # ── 常驻模式 ──────────────────────────

    def run_daemon(self):
        posts = self.load_posts()
        pending = [p for p in posts if p.get("status") == "pending"]

        if not pending:
            print("没有待发布的定时推文")
        else:
            print(f"已加载 {len(pending)} 条待发推文:")
            for p in pending:
                print(f"  [{p.get('scheduled_time')}] {p.get('text')[:60]}")

        self._schedule_posts()
        print(f"\n调度器已启动，每分钟检查一次...")
        print("按 Ctrl+C 退出\n")

        self.scheduler.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            self.shutdown()

    def _schedule_posts(self):
        """将所有 pending 推文加入调度"""
        posts = self.load_posts()

        for p in posts:
            if p.get("status") != "pending":
                continue
            st = p.get("scheduled_time", "")
            if not st:
                continue
            try:
                run_at = datetime.strptime(st, "%Y-%m-%d %H:%M")
                if run_at <= datetime.now():
                    # 已过时间，立即发
                    self._fire(p)
                else:
                    self.scheduler.add_job(
                        self._fire,
                        trigger=DateTrigger(run_at),
                        args=[p],
                        id=p.get("id", st),
                    )
            except ValueError as e:
                print(f"  ✗ 时间格式错误: {st} ({e})")

        # 每分钟扫描是否有新任务
        self.scheduler.add_job(
            self._scan_new, "interval", minutes=1, id="scanner"
        )

    def _fire(self, post):
        """触发发布"""
        print(f"\n[{datetime.now():%H:%M:%S}] 定时发布: {post.get('text')[:50]}")
        tid = self.publish(post)
        if tid:
            post["status"] = "posted"
            post["posted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            post["tweet_id"] = tid
            self.log_post(post)
            self._update_post_file(post)

    def _update_post_file(self, post):
        posts = self.load_posts()
        for p in posts:
            if p.get("id") == post.get("id"):
                p.update(post)
        self.save_posts(posts)

    def _scan_new(self):
        """扫描 posts.json 中新增的 pending"""
        posts = self.load_posts()
        for p in posts:
            if p.get("status") != "pending":
                continue
            st = p.get("scheduled_time", "")
            if not st:
                continue
            try:
                run_at = datetime.strptime(st, "%Y-%m-%d %H:%M")
                jid = p.get("id", st)
                if jid in [j.id for j in self.scheduler.get_jobs()]:
                    continue
                if run_at <= datetime.now():
                    self._fire(p)
                else:
                    self.scheduler.add_job(
                        self._fire,
                        trigger=DateTrigger(run_at),
                        args=[p],
                        id=jid,
                    )
                    print(f"  + 新增调度: [{st}] {p.get('text')[:40]}")
            except ValueError:
                pass


def main():
    if "--now" in sys.argv:
        mode = "now"
    elif "--daemon" in sys.argv or "-d" in sys.argv:
        mode = "daemon"
    else:
        print("用法:")
        print("  python3 twitter_scheduler.py --now      立即发布 status=now 的推文")
        print("  python3 twitter_scheduler.py --daemon   常驻模式，定时发布")
        sys.exit(1)

    bot = TwitterBot()
    if mode == "now":
        bot.run_now()
    else:
        bot.run_daemon()


if __name__ == "__main__":
    main()
