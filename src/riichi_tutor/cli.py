"""Command line entry point.

Usage:
    riichi-tutor status      # 顯示系統狀態
    riichi-tutor analyze     # 分析一份牌譜
    riichi-tutor practice    # 開始自適應練習
"""


def main() -> None:
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    if cmd == "status":
        print("riichi-tutor v0.1.0 — 尚未實作，Phase 1 中")
    elif cmd == "analyze":
        print("待實作：分析牌譜")
    elif cmd == "practice":
        print("待實作：自適應練習")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
