#!/usr/bin/env bash
# 下載並編譯 akochan（攻守評估器），產生 external/akochan/system.exe。
# Boost 以 apt-get download 取得 Ubuntu 官方套件後解壓到本地，不需要 root。
# 授權僅限非營利研究（見 external/akochan/LICENSE）。用法：bash scripts/build_akochan.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIR="$ROOT/external/akochan"
COMMIT=53188a0b926fbab38177f88c3cd87d554cf412af   # 已驗證的版本

if [ ! -e "$DIR/.git" ]; then   # submodule 的 .git 是檔案，用 -e 判斷
  git clone https://github.com/critter-mj/akochan.git "$DIR"
fi
git -C "$DIR" fetch --quiet --depth 1 origin "$COMMIT" 2>/dev/null || true
git -C "$DIR" checkout --quiet "$COMMIT"

if [ ! -f "$DIR/.deps/root/usr/include/boost/version.hpp" ]; then
  mkdir -p "$DIR/.deps/debs"
  (cd "$DIR/.deps/debs" && apt-get download libboost1.74-dev libboost-system1.74-dev libboost-system1.74.0)
  for deb in "$DIR"/.deps/debs/*.deb; do dpkg -x "$deb" "$DIR/.deps/root"; done
fi

export CPATH="$DIR/.deps/root/usr/include"
export LIBRARY_PATH="$DIR/.deps/root/usr/lib/x86_64-linux-gnu"
JOBS="$(nproc)"
(cd "$DIR/ai_src" && make -f Makefile_Linux -j"$JOBS")
(cd "$DIR" && make -f Makefile_Linux -j"$JOBS")

# akochan 以工作目錄讀取 setup_mjai.json 與 params/
(cd "$DIR" && LD_LIBRARY_PATH="$DIR" ./system.exe mjai_log haifu_log_sample.json 0 10 > /dev/null)
echo "akochan 編譯完成並通過範例牌譜檢查：$DIR/system.exe"
