#!/usr/bin/env python3
"""
Pinterest Design Vault — Sync Engine
Syncs multiple Pinterest boards, downloads images, extracts colors,
generates ONE .claude.md file organized by board.
"""

import os, sys, json, re, time, yaml, requests
from datetime import datetime
from pathlib import Path
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
from colorthief import ColorThief
from bs4 import BeautifulSoup

BASE = Path(__file__).parent.resolve()
ASSETS = BASE / "design-assets"
DB = BASE / "vault.json"
CTX = BASE / ".claude.md"
OBSIDIAN = BASE / "Design-Vault.md"  # visible twin so Obsidian shows it (it hides dotfiles)
CFG = BASE / "config.yaml"
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
ASSETS.mkdir(exist_ok=True)


class ImgParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.src = None
    def handle_starttag(self,t,a):
        if t=="img":
            for k,v in a:
                if k=="src": self.src=v


def hx(rgb): return "#{:02x}{:02x}{:02x}".format(*rgb)


def extract(img_path):
    try:
        ct = ColorThief(str(img_path))
        dom = ct.get_color(quality=1); pal = ct.get_palette(color_count=6, quality=1)
        return [hx(c) for c in pal], hx(dom)
    except: return [], None


def classify(c):
    r,g,b = tuple(int(c[i:i+2],16) for i in (1,3,5))
    if r>200 and g<100 and b<100: return "passionate","energetic"
    if r>200 and g>150 and b<100: return "warm","cheerful"
    if r<100 and g<100 and b>180: return "calm","trustworthy"
    if r<80 and g<80 and b<80: return "sophisticated","dark"
    if r>200 and g>200 and b>200: return "clean","minimal"
    if g>150 and r<150 and b<150: return "natural","fresh"
    bri=r/255*0.299+g/255*0.587+b/255*0.114
    if bri>.7: return "bright","airy"
    if bri<.3: return "dark","moody"
    sat=max(r/255,g/255,b/255)-min(r/255,g/255,b/255)
    if sat<.2: return "muted","neutral"
    return "vibrant","colorful"


STYLE = {"minimal":["minimal","clean","simple","white space"],"modern":["modern","sleek","contemporary","creative","online"],"dark":["dark mode","dark theme","night","low light","dark"],"light":["light mode","bright","airy","white"],"vintage":["vintage","retro","nostalgic"],"japanese":["japanese","zen","japandi","cherry blossom","pagoda","japan","anime","80s"],"nature":["nature","organic","earthy","green","botanical","garden","tree","landscape"],"tech":["tech","futuristic","digital","ai","saas","cyber","wordpress","plugin"],"corporate":["corporate","business","professional","financial"],"playful":["playful","fun","whimsical","colorful","cute","neon"],"luxury":["luxury","premium","elegant","high-end","sophisticated"],"artistic":["artistic","abstract","experimental","print","art","poster"]}
MOOD = {"calm":["calm","peaceful","serene","relaxed","tranquil","zen","quiet","grounding"],"energetic":["energetic","vibrant","dynamic","lively","bold","high-impact","powerful","neon"],"professional":["professional","trustworthy","reliable","formal","financial"],"elegant":["elegant","sophisticated","refined","classy","chic","premium"],"warm":["warm","cozy","inviting","friendly","grounding","sunset"],"dramatic":["dramatic","moody","dark","intense","mysterious","edgy","bold","80s","cyber"],"playful2":["playful","cheerful","happy","fun","delight","kawaii","cute"]}


def label(title,desc,colors):
    t = f"{title} {desc}".lower()
    ss,ms = {},{}
    for s,kws in STYLE.items():
        sc = sum(1 for kw in kws if kw in t)
        if sc: ss[s]=sc
    for m,kws in MOOD.items():
        sc = sum(1 for kw in kws if kw in t)
        if sc: ms[m]=sc
    for c in colors[:4]:
        cm,cs = classify(c)
        ms[cm]=ms.get(cm,0)+1; ss[cs]=ss.get(cs,0)+1
    style = max(ss,key=ss.get) if ss else "modern"
    mood = max(ms,key=ms.get) if ms else "neutral"
    tags = set()
    if any(kw in t for kw in ["mobile","app","ios","android"]): tags.add("mobile-design")
    if any(kw in t for kw in ["dashboard","admin","data","chart"]): tags.add("dashboard")
    if any(kw in t for kw in ["landing","homepage","hero"]): tags.add("landing-page")
    if any(kw in t for kw in ["ecommerce","shop","store","product"]): tags.add("ecommerce")
    if any(kw in t for kw in ["color","palette","scheme","swatch"]): tags.add("color-palette")
    if any(kw in t for kw in ["typography","font","typeface"]): tags.add("typography")
    if any(kw in t for kw in ["ui","ux","interface","web","website"]): tags.add("ui-design")
    if any(kw in t for kw in ["brand","branding","logo"]): tags.add("branding")
    if any(kw in t for kw in ["social","smm","marketing","agency"]): tags.add("social-media")
    if any(kw in t for kw in ["poster","print"]): tags.add("print-design")
    if any(kw in t for kw in ["portfolio","architecture"]): tags.add("portfolio")
    if any(kw in t for kw in ["japanese","japan","zen","cherry","pagoda","chinese","anime"]): tags.add("japanese-aesthetic")
    if any(kw in t for kw in ["wordpress","plugin","seo"]): tags.add("wordpress")
    if any(kw in t for kw in ["photo","photograph","wallpaper","background","texture","pattern","nature","landscape","sky","ocean","car"]): tags.add("visual-asset")
    if any(kw in t for kw in ["texture","pattern","marble","wood","fabric","paper","grain"]): tags.add("texture")
    return {"style":style,"mood":mood,"tags":sorted(tags)}


def fetch_details(pid):
    try:
        url = f"https://www.pinterest.com/pin/{pid}/"
        r = requests.get(url, headers=H, timeout=15)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        tag = soup.find("script", id="__PWS_INITIAL_PROPS__")
        if not tag: return {}
        data = json.loads(tag.get_text().strip())
        redux = data.get("initialReduxState", {})
        pd = redux.get("pins", {}).get(pid, {})
        if not pd:
            for k,v in redux.get("pins",{}).items():
                if isinstance(v,dict) and str(v.get("id"))==pid: pd=v; break
        if not pd: return {}
        return {"title": (pd.get("title") or pd.get("grid_title") or "").strip(),"description": (pd.get("description") or "").strip()}
    except: return {}


def sync_board(uname, board_slug, board_category, vault):
    """Sync pins from a single board RSS feed."""
    rss_url = f"https://www.pinterest.com/{uname}/{board_slug}.rss"
    print(f"\n📡 Syncing board: '{board_slug}' ({board_category})")
    print(f"   RSS: {rss_url}")
    
    try:
        r = requests.get(rss_url, headers=H, timeout=15)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        items = root.findall(".//item")
    except Exception as e:
        print(f"   ❌ Failed: {e}")
        return 0
    
    print(f"   Found {len(items)} pins")
    
    rss_pins = []
    for item in items:
        link = item.findtext("link","")
        m = re.search(r"/pin/(\d+)", link)
        if not m: continue
        pid = m.group(1)
        title = (item.findtext("title","") or "").strip()
        desc_html = item.findtext("description","")
        p = ImgParser(); p.feed(desc_html)
        if not p.src: continue
        rss_pins.append({"id":pid,"title":title,"img_url":p.src.replace("/236x/","/736x/"),"pin_url":f"https://www.pinterest.com/pin/{pid}/"})
    
    new_count = 0
    for i, pin in enumerate(rss_pins):
        pid = pin["id"]
        if pid in vault["pins"]:
            print(f"   [{i+1}/{len(rss_pins)}] ⏭ {pin['title'][:30] or pid[:12]}... (cached)")
            continue
        
        print(f"   [{i+1}/{len(rss_pins)}] 📌 {pin['title'][:30] or pid[:12]}...", end=" ")
        
        details = fetch_details(pid)
        time.sleep(0.3)
        title = details.get("title") or pin["title"] or "Untitled"
        desc = details.get("description") or ""
        
        fname = f"{pid}.jpg"
        path = ASSETS / fname
        if not path.exists() or path.stat().st_size < 1000:
            try:
                ir = requests.get(pin["img_url"], headers=H, timeout=20)
                ir.raise_for_status()
                path.write_bytes(ir.content)
                print("📸", end=" ")
            except:
                print("❌ img fail"); continue
        else:
            print("📸", end=" ")
        
        pal, dom = extract(str(path))
        if pal: print("🎨", end=" ")
        
        lbl = label(title, desc, pal)
        print(f"({lbl['style']}, {lbl['mood']})")
        
        vault["pins"][pid] = {
            "id": pid, "title": title,
            "description": desc[:2000] if board_category == "knowledge" else desc[:300],
            "url": pin["pin_url"], "image": str(path.relative_to(BASE)),
            "palette": pal, "dominant": dom, "labels": lbl,
            "board": board_slug, "board_category": board_category,
            "synced_at": datetime.now().isoformat(),
        }
        new_count += 1
    
    return new_count


def sync(uname=None):
    if not uname:
        if CFG.exists():
            cfg = yaml.safe_load(CFG.read_text()) or {}
            uname = cfg.get("pinterest_username","")
    if not uname:
        print("❌ No Pinterest username."); sys.exit(1)
    
    # Boards config: slug -> category
    # "references" = design inspo (palettes, UI, branding, typography)
    # "assets" = usable images for websites (textures, photos, backgrounds)
    # "knowledge" = written frontend/design lessons (text pins, no palette use)
    boards_config = {
        "web-ideas": "references",   # Design references
        "design-assets": "assets",   # Usable images (user creates this board)
        "info": "knowledge",         # Written design rules & frontend tips
    }
    
    if CFG.exists():
        cfg = yaml.safe_load(CFG.read_text()) or {}
        custom_boards = cfg.get("boards", {})
        if custom_boards:
            boards_config = custom_boards
    
    print(f"\n{'='*60}")
    print(f"  🎨 Design Vault Sync")
    print(f"  User: @{uname}")
    print(f"  Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}")
    
    vault = {"pins":{},"meta":{"username":uname,"boards":list(boards_config.keys()),"last_synced":None,"total_pins":0}}
    if DB.exists(): vault = json.loads(DB.read_text())
    
    total_new = 0
    for board_slug, category in boards_config.items():
        n = sync_board(uname, board_slug, category, vault)
        total_new += n
    
    vault["meta"]["last_synced"] = datetime.now().isoformat()
    vault["meta"]["total_pins"] = len(vault["pins"])
    DB.write_text(json.dumps(vault, indent=2))
    print(f"\n  💾 Saved: {DB} ({len(vault['pins'])} pins, {total_new} new)")
    
    gen_context(vault)
    print(f"  📄 Generated: {CTX}")
    print(f"\n{'='*60}\n  ✅ Done! Claude Code reads .claude.md\n{'='*60}\n")


def gen_context(vault):
    pins = vault.get("pins", {})
    meta = vault.get("meta", {})
    uname = meta.get("username","")
    
    # Separate by category
    ref_pins = {pid:p for pid,p in pins.items() if p.get("board_category") == "references"}
    asset_pins = {pid:p for pid,p in pins.items() if p.get("board_category") == "assets"}
    know_pins = {pid:p for pid,p in pins.items() if p.get("board_category") == "knowledge"}
    
    all_s,all_m,all_tags = set(),set(),set()
    for p in pins.values():
        l=p.get("labels",{})
        if l.get("style"): all_s.add(l["style"])
        if l.get("mood"): all_m.add(l["mood"])
        for t in l.get("tags",[]): all_tags.add(t)
    
    L=[]; A=L.append
    
    A("# 🎨 Design Vault\n")
    A(f"Personal design library from **@{uname}**")
    A(f"\nSynced: **{meta.get('last_synced','unknown')}** — **{len(pins)} pins** total")
    A(f"\n- **📖 Design References:** {len(ref_pins)} pins (palettes, UI, branding, typography)")
    A(f"- **🖼️ Design Assets:** {len(asset_pins)} pins (usable images, textures, backgrounds)")
    A(f"- **🧠 Design Knowledge:** {len(know_pins)} notes (written frontend/design rules)")
    A("\n---\n")
    
    A("## 🤖 Claude Code Instructions\n")
    A("\n")
    A("When designing any website, app, or UI:\n")
    A("\n")
    A("1. **Scan the Color Palette Index** below first for quick palette lookup\n")
    A("2. **Browse Design References** for style direction, mood, and color schemes — each pin has CSS `:root {}` ready to copy\n")
    A("3. **Use local images** at `design-assets/<id>.jpg` directly in `<img>` tags — they are already downloaded\n")
    A("4. **Read 🧠 Design Knowledge** before layout/type/color decisions — rules the user saved; apply them, and do NOT sample those screenshots for palettes\n")
    A("5. **Prefer these personal references** over generic defaults — this is the user's actual design taste\n")
    A("6. **Read `~/pinterest-design-vault/README.md`** for full setup and sync guide\n")
    A("\n")
    A("---\n")
    A("## 📋 How to Use\n")
    A("1. **Design References** → Inspo for style, mood, color palettes, layouts")
    A("2. **Design Assets** → Usable images for backgrounds, textures, hero sections")
    A("3. Each pin has local image at `design-assets/<id>.jpg` — use `<img>` directly")
    A("4. Color palettes come with ready-to-copy CSS variables")
    A("5. Check `## 🎯 Color Palette Index` for quick palette lookup\n")
    
    A("---\n## 🏷️ Index\n")
    if all_s: A(f"**Styles:** {', '.join(sorted(all_s))}")
    if all_m: A(f"**Moods:** {', '.join(sorted(all_m))}")
    if all_tags: A(f"**Tags:** {', '.join(sorted(all_tags))}")
    A("")
    
    # === DESIGN REFERENCES SECTION ===
    A("\n---\n# 📖 Design References")
    A("\nInspiration board: color palettes, UI designs, branding, typography examples.\n")
    
    if not ref_pins:
        A("*No pins synced yet. Save design pins to your Pinterest board.*\n")
    else:
        sp_ref = sorted(ref_pins.values(), key=lambda p: p.get("synced_at",""), reverse=True)
        for p in sp_ref:
            t=p.get("title","Untitled") or "Untitled"
            d=(p.get("description") or "")[:250]
            l=p.get("labels",{}); pal=p.get("palette",[]); img=p.get("image","")
            A(f"### {t}\n")
            A(f"**Style:** {l.get('style','—')} | **Mood:** {l.get('mood','—')} | **Board:** {p.get('board','')}")
            if l.get("tags"): A(f"  \n**Tags:** `{'`, `'.join(l['tags'])}`")
            A("")
            if d: A(f"> {d}\n")
            if pal:
                A("**Palette:**")
                for c in pal: A(f"- `{c}`")
                A("\n```css")
                A(":root {")
                for i,c in enumerate(pal): A(f"  --color-{i+1}: {c};")
                A("}")
                A("```\n")
            if img: A(f"![{t}]({img})\n")
            A(f"[View on Pinterest]({p.get('url','#')})\n---\n")
    
    # === DESIGN ASSETS SECTION ===
    A("\n# 🖼️ Design Assets")
    A("\nUsable images for websites: textures, backgrounds, photos, patterns.\n")
    
    if not asset_pins:
        A("*No assets synced yet. Create a 'Design Assets' board on Pinterest and save images there.*\n")
    else:
        sp_asset = sorted(asset_pins.values(), key=lambda p: p.get("synced_at",""), reverse=True)
        for p in sp_asset:
            t=p.get("title","Untitled") or "Untitled"
            d=(p.get("description") or "")[:200]
            l=p.get("labels",{}); img=p.get("image","")
            A(f"### {t}\n")
            A(f"**Style:** {l.get('style','—')} | **Mood:** {l.get('mood','—')}")
            A("")
            if d: A(f"> {d}\n")
            if img: A(f"![{t}]({img})\n")
            A(f"**File:** `{img}`  |  [View on Pinterest]({p.get('url','#')})")
            A("\n---\n")
    
    # === DESIGN KNOWLEDGE SECTION ===
    A("\n# 🧠 Design Knowledge")
    A("\nWritten frontend/design rules from the `info` board. The TEXT is the payload — apply the rule; ignore the screenshot colors.\n")

    if not know_pins:
        A("*No notes synced yet. Save text/tip pins to your `info` board.*\n")
    else:
        sp_know = sorted(know_pins.values(), key=lambda p: p.get("synced_at",""), reverse=True)
        for p in sp_know:
            t=(p.get("title") or "Untitled").strip()
            d=(p.get("description") or "").strip()
            first, _, rest = t.partition("\n")
            first = first.strip(); rest = rest.strip()
            headline = first if len(first) <= 80 else first[:77].rsplit(" ",1)[0] + "…"
            body = t if not rest else (d if len(d) > len(t) else t)
            A(f"### {headline}\n")
            A(f"{body}\n")
            A(f"[View on Pinterest]({p.get('url','#')})\n---\n")

    # === COLOR PALETTE INDEX ===
    A("\n## 🎯 Color Palette Index\n")
    A("| # | Pin | Colors | Style / Mood | Source |")
    A("|---|---|---|---|---|")
    all_p = sorted([p for p in pins.values() if p.get("board_category") != "knowledge"],
                   key=lambda p: p.get("synced_at",""), reverse=True)
    for i,p in enumerate(all_p):
        pal=p.get("palette",[])
        if not pal: continue
        cs=" · ".join(pal[:5])
        l=p.get("labels",{}); sm=f"{l.get('style','—')}/{l.get('mood','—')}"
        ts=(p.get("title") or "Untitled")[:40]
        src="📖" if p.get("board_category")=="references" else "🖼️"
        A(f"| {i+1} | {ts} | {cs} | {sm} | {src} |")
    A("")
    
    # CSV
    A("\n---\n## 📊 Data Export\n")
    A("```csv")
    A("Title,Style,Mood,Colors,Image,Category")
    for p in all_p:
        pal=p.get("palette",[])
        if not pal: continue
        l=p.get("labels",{}); cs=";".join(pal[:5])
        ts=(p.get("title") or "Untitled").replace(","," ")[:40]
        A(f"{ts},{l.get('style','')},{l.get('mood','')},{cs},{p.get('image','')},{p.get('board_category','')}")
    A("```\n")
    A(f"---\n*Update: `cd ~/pinterest-design-vault && python3 sync.py`*  |  *Setup: `~/pinterest-design-vault/README.md`*\n")
    
    content = "\n".join(L)
    CTX.write_text(content, encoding="utf-8")       # for Claude Code
    OBSIDIAN.write_text(content, encoding="utf-8")  # visible twin for Obsidian
    return str(CTX)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--username","-u")
    args = parser.parse_args()
    sync(uname=args.username)
