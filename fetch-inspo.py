#!/usr/bin/env python3
"""
fetch-inspo.py — keyword -> download N design-inspo images locally + write a COMPACT manifest.

WHY: lets the agent grab fresh inspiration by keyword WITHOUT burning vision tokens.
The agent reads the tiny text manifest (palette + dims per image), then opens only the
1-2 finalists. Source: Pinterest search (best taste, fragile) with Openverse fallback
(free, no key, CC-licensed, reliable).

This writes to  fetched/<slug>/  — an EPHEMERAL search cache. It does NOT touch the
curated vault (Design-Vault.md / vault.json / design-assets/). Inspiration + palette use
only; not for literal hero art (others' work).

Usage:
  python fetch-inspo.py "dark saas dashboard" -n 8
  python fetch-inspo.py "japandi portfolio" -n 5 --source openverse
  python fetch-inspo.py "neon fintech" --min-width 600 --source auto
  # promote a finalist into a persistent local board bucket:
  python fetch-inspo.py --promote fetched/dark-saas/03_ab12.jpg --board web-ideas --note "hero ref"

Deps: requests, colorthief, Pillow  (all already installed for sync.py)
"""
import sys, os, re, json, argparse, hashlib, io
from pathlib import Path
import requests
from PIL import Image
from colorthief import ColorThief

BASE = Path(__file__).resolve().parent
OUT_ROOT = BASE / "fetched"
CURATED_ROOT = BASE / "curated"   # persistent kept finalists (mirrors a board bucket)
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# ---- reuse the vault's palette + taste classifiers (kept local so script is standalone)
def hx(rgb): return "#{:02x}{:02x}{:02x}".format(*rgb)

def palette_of(img_path):
    try:
        ct = ColorThief(str(img_path))
        dom = ct.get_color(quality=1)
        pal = ct.get_palette(color_count=6, quality=1)
        return [hx(c) for c in pal], hx(dom)
    except Exception:
        return [], None

def classify(c):
    if not c: return "—", "—"
    r, g, b = tuple(int(c[i:i+2], 16) for i in (1, 3, 5))
    if r > 200 and g < 100 and b < 100: return "passionate", "energetic"
    if r > 200 and g > 150 and b < 100: return "warm", "cheerful"
    if r < 100 and g < 100 and b > 180: return "calm", "trustworthy"
    if r < 80 and g < 80 and b < 80:   return "sophisticated", "dark"
    if r > 200 and g > 200 and b > 200: return "clean", "minimal"
    if g > 150 and r < 150 and b < 150: return "natural", "fresh"
    bri = r/255*0.299 + g/255*0.587 + b/255*0.114
    if bri > .7: return "bright", "airy"
    if bri < .3: return "dark", "moody"
    sat = max(r/255, g/255, b/255) - min(r/255, g/255, b/255)
    if sat < .2: return "muted", "neutral"
    return "vibrant", "colorful"

def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:50] or "inspo"

# ---------------------------------------------------------------- sources
def from_pinterest(query, n):
    """Pinterest unauth search resource. Fragile — may 403/empty; caller falls back."""
    url = "https://www.pinterest.com/resource/BaseSearchResource/get/"
    data = {"options": {"query": query, "scope": "pins", "page_size": max(n, 12),
                        "bookmarks": [""]}, "context": {}}
    params = {"source_url": f"/search/pins/?q={query}", "data": json.dumps(data)}
    h = {"User-Agent": UA, "Accept": "application/json",
         "X-Requested-With": "XMLHttpRequest",
         "X-APP-VERSION": "9c5f5d8", "X-Pinterest-PWS-Handler": "www/search/[scope].js",
         "Referer": f"https://www.pinterest.com/search/pins/?q={query}"}
    out = []
    try:
        r = requests.get(url, params=params, headers=h, timeout=20)
        r.raise_for_status()
        results = r.json()["resource_response"]["data"]["results"]
        for p in results:
            imgs = p.get("images", {})
            src = (imgs.get("orig") or imgs.get("736x") or {}).get("url")
            if not src: continue
            out.append({"src": src, "title": (p.get("grid_title") or "").strip(),
                        "page": f"https://www.pinterest.com/pin/{p.get('id','')}/",
                        "source": "pinterest"})
            if len(out) >= n: break
    except Exception as e:
        print(f"   pinterest: {type(e).__name__} -> falling back")
    return out

def from_openverse(query, n):
    """Openverse — fully free, no key, CC-licensed. Reliable fallback."""
    url = "https://api.openverse.org/v1/images/"
    h = {"User-Agent": UA, "Accept": "application/json"}
    out = []
    try:
        r = requests.get(url, params={"q": query, "page_size": max(n, 12)},
                         headers=h, timeout=20)
        r.raise_for_status()
        for it in r.json().get("results", []):
            src = it.get("url")
            if not src: continue
            out.append({"src": src, "title": (it.get("title") or "").strip(),
                        "page": it.get("foreign_landing_url", ""),
                        "license": it.get("license", ""), "source": "openverse"})
            if len(out) >= n: break
    except Exception as e:
        print(f"   openverse: {type(e).__name__}")
    return out

# ---------------------------------------------------------------- promote mode
def promote(src_path, board, note):
    """Copy a finalist jpg into a persistent local board bucket + append to its manifest.
    Does NOT touch the auto-generated vault (vault.json / Design-Vault.md) or hit Pinterest
    (RSS sync is read-only). curated/<board>/ is the agent-managed keep list."""
    src = Path(src_path)
    if not src.exists():
        print(f"promote: file not found -> {src}"); sys.exit(1)
    bucket = CURATED_ROOT / slugify(board)
    bucket.mkdir(parents=True, exist_ok=True)
    uid = hashlib.md5(src.read_bytes()).hexdigest()[:12]
    dst = bucket / f"{uid}.jpg"
    Image.open(src).convert("RGB").save(dst, "JPEG", quality=90)
    pal, dom = palette_of(dst)
    style, mood = classify(dom)
    rec = {"file": dst.name, "path": str(dst), "dominant": dom, "palette": pal,
           "style": style, "mood": mood, "note": note or "", "from": str(src)}
    jp = bucket / "curated.json"
    recs = json.loads(jp.read_text()) if jp.exists() else []
    if any(r["file"] == rec["file"] for r in recs):
        print(f"promote: already in '{board}' -> {dst.name}"); return
    recs.append(rec)
    jp.write_text(json.dumps(recs, indent=2))
    # rebuild compact board manifest the agent reads
    md = [f"# Board: {board}  ({len(recs)} kept refs)", "",
          "Persistent finalists promoted from fetch-inspo. Read this; open jpgs only if needed.", "",
          "| file | dominant | palette | style/mood | note |",
          "|------|----------|---------|-----------|------|"]
    for r in recs:
        md.append(f"| {r['file']} | `{r['dominant']}` | "
                  f"{' '.join('`'+p+'`' for p in r['palette'])} | "
                  f"{r['style']}/{r['mood']} | {r.get('note','') or '—'} |")
    (bucket / "manifest.md").write_text("\n".join(md), encoding="utf-8")
    print(f"promoted -> {dst}\nboard manifest: {bucket / 'manifest.md'}  ({len(recs)} refs)")

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?", help="search keywords (omit when using --promote)")
    ap.add_argument("-n", type=int, default=6, help="how many images (default 6)")
    ap.add_argument("--source", choices=["auto", "pinterest", "openverse"], default="auto")
    ap.add_argument("--min-width", type=int, default=400, help="skip images narrower than this")
    ap.add_argument("--promote", metavar="JPG", help="copy a finalist jpg into a persistent board bucket")
    ap.add_argument("--board", default="web-ideas", help="board bucket name for --promote (default web-ideas)")
    ap.add_argument("--note", default="", help="optional note saved with a promoted ref")
    args = ap.parse_args()

    if args.promote:
        promote(args.promote, args.board, args.note); return
    if not args.query:
        ap.error("provide a search query (or use --promote <jpg>)")

    slug = slugify(args.query)
    out_dir = OUT_ROOT / slug
    out_dir.mkdir(parents=True, exist_ok=True)
    seen_path = OUT_ROOT / ".fetch-seen.json"
    seen = json.loads(seen_path.read_text()) if seen_path.exists() else {}

    # gather candidate urls
    cands = []
    if args.source in ("auto", "pinterest"):
        cands = from_pinterest(args.query, args.n * 2)
    if args.source == "openverse" or (args.source == "auto" and len(cands) < args.n):
        cands += from_openverse(args.query, args.n * 2)
    if not cands:
        print("No images found (both sources empty/blocked). Try --source openverse or a simpler keyword.")
        sys.exit(1)

    rows, kept = [], 0
    for c in cands:
        if kept >= args.n: break
        uid = hashlib.md5(c["src"].encode()).hexdigest()[:12]
        if uid in seen:  # dedup across runs
            continue
        try:
            resp = requests.get(c["src"], headers={"User-Agent": UA}, timeout=25)
            resp.raise_for_status()
            img = Image.open(io.BytesIO(resp.content))
            w, h = img.size
            if w < args.min_width:
                continue
            fp = out_dir / f"{kept+1:02d}_{uid}.jpg"
            img.convert("RGB").save(fp, "JPEG", quality=88)
        except Exception:
            continue
        pal, dom = palette_of(fp)
        style, mood = classify(dom)
        seen[uid] = c["src"]
        rows.append({"file": fp.name, "path": str(fp), "w": w, "h": h,
                     "dominant": dom, "palette": pal, "style": style, "mood": mood,
                     "source": c["source"], "title": c.get("title", "")[:80],
                     "page": c.get("page", ""), "license": c.get("license", "")})
        kept += 1

    if not rows:
        print("Downloaded 0 (all filtered/dupes). Loosen --min-width or change keyword.")
        sys.exit(1)

    seen_path.write_text(json.dumps(seen))
    (out_dir / "manifest.json").write_text(json.dumps(rows, indent=2))

    # COMPACT markdown manifest = what the agent READS (cheap tokens, no vision)
    md = [f"# Inspo: \"{args.query}\"  ({kept} images, source(s): "
          f"{', '.join(sorted({r['source'] for r in rows}))})", "",
          "Read THIS, not the images. Open only the 1-2 finalists you pick.", "",
          "| # | file | size | dominant | palette | style/mood | title |",
          "|---|------|------|----------|---------|-----------|-------|"]
    for i, r in enumerate(rows, 1):
        md.append(f"| {i} | {r['file']} | {r['w']}x{r['h']} | `{r['dominant']}` | "
                  f"{' '.join('`'+p+'`' for p in r['palette'])} | "
                  f"{r['style']}/{r['mood']} | {r['title'] or '—'} |")
    md += ["", "## CSS palette per image", ""]
    for i, r in enumerate(rows, 1):
        css = "  " + "\n  ".join(f"--c{j+1}: {p};" for j, p in enumerate(r['palette']))
        md.append(f"**#{i} {r['file']}** ({r['style']}/{r['mood']})\n```css\n:root {{\n{css}\n}}\n```")
    man = out_dir / "manifest.md"
    man.write_text("\n".join(md), encoding="utf-8")

    print(f"\nOK: {kept} images -> {out_dir}")
    print(f"manifest (READ THIS): {man}")
    for i, r in enumerate(rows, 1):
        print(f"  #{i} {r['file']} {r['w']}x{r['h']} {r['dominant']} {r['style']}/{r['mood']} {r['source']}")

if __name__ == "__main__":
    main()
