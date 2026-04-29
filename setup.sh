#!/bin/bash
# ==============================================
#  Twitter 推文管理后台 - 一键安装 & 启动
# ==============================================
set -e

echo ""
echo "╔══════════════════════════════════════╗"
echo "║   Twitter 推文管理后台 一键安装      ║"
echo "╚══════════════════════════════════════╝"
echo ""

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

# ---- 1. 安装依赖 ----
echo "[1/3] 安装 Python 依赖..."
pip3 install flask tweepy python-dotenv 2>&1 | tail -1

# ---- 2. 配置密钥 ----
echo "[2/3] 配置 Twitter API..."
if [ ! -f .env ]; then
    cp .env.example .env
    echo ""
    echo "  需要 Twitter API 密钥（免费，2分钟）："
    echo "  1. 打开 https://developer.twitter.com/en/portal/dashboard"
    echo "  2. 创建 Project → 获取 4 个密钥"
    echo "  3. 填到 $(pwd)/.env"
    echo ""
    read -p "  填好了按回车继续... " dummy
else
    echo "  .env 已存在，跳过"
fi

# ---- 3. 启动 ----
echo "[3/3] 启动后台服务..."
pkill -f "python3.*app.py" 2>/dev/null || true
sleep 1
nohup python3 -u app.py > app.log 2>&1 &
sleep 2
echo ""
echo "╔══════════════════════════════════════╗"
echo "║   浏览器打开: http://localhost:5050  ║"
echo "╚══════════════════════════════════════╝"
echo ""
echo "  关闭: pkill -f app.py"
echo "  日志: tail -f $DIR/app.log"
echo ""
