"""Generate the SYNTHETIC DEMONSTRATION DATA set (reproducible, fixed seeds).

Usage:  python scripts/generate_synthetic_data.py [--out ../data/synthetic]
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.synthetic.generator import generate_all  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parents[2] / "data" / "synthetic"))
    args = ap.parse_args()
    t0 = time.time()
    generate_all(Path(args.out))
    print(f"done in {time.time() - t0:.1f} s -> {args.out}")
