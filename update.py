#!/usr/bin/env python3
"""
One-command Design Vault update. Auto-detects each pin's type and routes it:
  - IMAGE pins  -> sync.py        (downloads still, extracts palette/style/mood)
  - VIDEO pins  -> motion_sync.py (samples frames, Groq describes the motion,
                                   stores TEXT + palette, keeps NO video file)

Both passes are incremental (cached pins are skipped), so re-running is cheap.

Run:  PYTHONIOENCODING=utf-8 python update.py
  or: update.ps1   (Windows — sets the encoding for you)
"""
import sys

def main():
    print("\n" + "=" * 60)
    print("  Design Vault — full update (images + motion)")
    print("=" * 60)

    print("\n[1/2] IMAGE pins -> palettes & taste  (sync.py)")
    import sync
    sync.sync()

    print("\n[2/2] VIDEO pins -> motion analysis  (motion_sync.py)")
    import motion_sync
    motion_sync.main()

    print("\n" + "=" * 60)
    print("  Vault fully updated.")
    print("  Claude reads:  .claude.md  (stills/palettes)")
    print("                 MOTION-REFERENCES.md  (animation/motion)")
    print("=" * 60 + "\n")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(1)
