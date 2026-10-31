"""下載 VLOG CQL 預訓練權重到 data/models/，並以 SHA-256 驗證。

來源為 pymahjong 的 GitHub release（論文 Variational Oracle Guiding，ICLR 2022）。
已存在且雜湊正確時直接略過。用法：python3 scripts/download_weights.py
"""

import hashlib
import sys
import urllib.request
from pathlib import Path

URL = "https://github.com/Agony5757/mahjong/releases/download/v1.0.2/mahjong_VLOG_CQL.pth"
SHA256 = "ee9ba3ce20dbf6420b977b858d816aeaf34db6efe16658507fe7460866fd705b"
DEST = Path(__file__).resolve().parent.parent / "data" / "models" / "mahjong_VLOG_CQL.pth"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    DEST.parent.mkdir(parents=True, exist_ok=True)
    if DEST.exists() and sha256(DEST) == SHA256:
        print(f"已存在且驗證通過：{DEST}")
        return 0
    partial = DEST.with_suffix(".part")
    print(f"下載 {URL}")
    urllib.request.urlretrieve(URL, partial)
    if sha256(partial) != SHA256:
        partial.unlink()
        print("SHA-256 不符，已刪除下載檔", file=sys.stderr)
        return 1
    partial.replace(DEST)
    print(f"完成：{DEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
