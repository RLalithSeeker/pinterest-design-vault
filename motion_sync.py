#!/usr/bin/env python3
"""
Pinterest Motion Vault — analyzes VIDEO pins without storing the video.
For each video pin: ffmpeg samples a few frames straight from Pinterest's
own video URL -> Groq vision describes the motion/animation/design ->
store the TEXT + a palette in vault.json["motion"] -> nothing heavy kept.

Incremental: remembers which pins were already checked (motion_checked).
Run:  PYTHONIOENCODING=utf-8 python motion_sync.py
"""

import os, sys, re, json, time, base64, tempfile, subprocess, shutil
from datetime import datetime
from pathlib import Path
import xml.etree.ElementTree as ET
import requests, yaml
from bs4 import BeautifulSoup
try:
    from colorthief import ColorThief
except Exception:
    ColorThief = None
from groq import Groq

BASE = Path(__file__).parent.resolve()
DB   = BASE / "vault.json"
CFG  = BASE / "config.yaml"
MOTION_MD = BASE / "MOTION-REFERENCES.md"
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
GROQ_VISION = "meta-llama/llama-4-scout-17b-16e-instruct"
N_FRAMES = 4

def hx(rgb): return "#{:02x}{:02x}{:02x}".format(*rgb)

def rss_pids(uname, board):
    url = f"https://www.pinterest.com/{uname}/{board}.rss"
    try:
        r = requests.get(url, headers=H, timeout=15); r.raise_for_status()
        root = ET.fromstring(r.content)
    except Exception as e:
        print(f"   RSS fail {board}: {e}"); return []
    out = []
    for it in root.findall(".//item"):
        link = it.findtext("link", "")
        m = re.search(r"/pin/(\d+)", link)
        if m: out.append((m.group(1), (it.findtext("title","") or "").strip()))
    return out

def pin_data(pid):
    """Return (title, desc, video_url|None) from the pin page."""
    try:
        r = requests.get(f"https://www.pinterest.com/pin/{pid}/", headers=H, timeout=15)
        r.raise_for_status()
        raw = r.text
        title = desc = ""
        try:
            soup = BeautifulSoup(raw, "html.parser")
            tag = soup.find("script", id="__PWS_INITIAL_PROPS__")
            if tag:
                data = json.loads(tag.get_text().strip())
                pins = data.get("initialReduxState", {}).get("pins", {})
                pd = pins.get(pid) or {}
                if not pd:
                    for v in pins.values():
                        if isinstance(v, dict) and str(v.get("id")) == pid: pd = v; break
                title = (pd.get("title") or pd.get("grid_title") or "").strip()
                desc  = (pd.get("description") or "").strip()
        except Exception:
            pass
        # video url: regex the raw page (structure-independent), prefer mp4 720p, then any mp4, then m3u8
        mp4 = list(dict.fromkeys(re.findall(r'https://[^"\\\s]+?\.mp4', raw)))
        vurl = None
        if mp4:
            vurl = next((u for u in mp4 if "720p" in u), mp4[0])
        else:
            m3u8 = list(dict.fromkeys(re.findall(r'https://[^"\\\s]+?\.m3u8', raw)))
            vurl = m3u8[0] if m3u8 else None
        return (title, desc, vurl)
    except Exception:
        return ("", "", None)

def _video_url(pd):
    def from_list(vl):
        if not isinstance(vl, dict): return None
        for key in ("V_720P","V_480P","V_EXP7","V_EXP6","V_EXP5","V_EXP4","V_EXP3","V_HLSV4"):
            u = (vl.get(key) or {}).get("url") if isinstance(vl.get(key), dict) else None
            if u and u.endswith(".mp4"): return u
        for v in vl.values():
            u = (v or {}).get("url","") if isinstance(v, dict) else ""
            if u.endswith(".mp4"): return u
        for v in vl.values():
            u = (v or {}).get("url","") if isinstance(v, dict) else ""
            if ".m3u8" in u: return u
        return None
    # standard video pin
    vids = pd.get("videos")
    if isinstance(vids, dict):
        u = from_list(vids.get("video_list"));
        if u: return u
    # story/idea pins
    spd = pd.get("story_pin_data") or {}
    for page in spd.get("pages", []) or []:
        for blk in page.get("blocks", []) or []:
            v = blk.get("video") or {}
            u = from_list(v.get("video_list"))
            if u: return u
    return None

def duration(url):
    try:
        out = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration",
                              "-of","csv=p=0", url], capture_output=True, text=True, timeout=40)
        return float(out.stdout.strip())
    except Exception:
        return 0.0

def grab_frames(url, outdir):
    dur = duration(url)
    frames = []
    if dur <= 0: dur = 4.0
    for i in range(N_FRAMES):
        ts = max(0.1, dur * (i + 0.5) / N_FRAMES)
        fp = outdir / f"f{i}.jpg"
        try:
            subprocess.run(["ffmpeg","-y","-loglevel","error","-ss",f"{ts:.2f}","-i",url,
                            "-frames:v","1","-vf","scale=512:-1", str(fp)],
                           capture_output=True, timeout=60)
            if fp.exists() and fp.stat().st_size > 800: frames.append(fp)
        except Exception:
            pass
    return frames, dur

def palette(frame):
    if not ColorThief: return []
    try:
        return [hx(c) for c in ColorThief(str(frame)).get_palette(color_count=6, quality=1)]
    except Exception:
        return []

def b64(fp):
    return "data:image/jpeg;base64," + base64.b64encode(fp.read_bytes()).decode()

PROMPT = ("These are frames sampled in order from a short design/animation clip saved as "
          "design inspiration. In <=110 words, describe it as a MOTION reference: the animation "
          "techniques, transitions and pacing, the visual/UI style, the color & lighting feel, the "
          "overall mood, and what kind of project this would inspire. Be concrete and reusable. "
          "No preamble, no markdown headers.")

def describe(client, frames):
    content = [{"type":"text","text":PROMPT}]
    for fp in frames:
        content.append({"type":"image_url","image_url":{"url":b64(fp)}})
    for attempt in range(3):
        try:
            resp = client.chat.completions.create(
                model=GROQ_VISION,
                messages=[{"role":"user","content":content}],
                max_tokens=320, temperature=0.4)
            return resp.choices[0].message.content.strip()
        except Exception as e:
            if attempt == 2: return f"[analysis failed: {e}]"
            time.sleep(2 * (attempt + 1))

def gen_md(vault):
    mo = vault.get("motion", {})
    L = ["# 🎬 Motion References",
         f"\nAnimation / video design inspiration analyzed by Groq vision — **no video stored**, only the takeaways.",
         f"\nSynced: **{datetime.now().isoformat(timespec='seconds')}** — **{len(mo)} clips**\n",
         "Use these for animation style, transitions, pacing and motion-feel when building interactive/animated UI.\n","---\n"]
    for p in sorted(mo.values(), key=lambda x: x.get("analyzed_at",""), reverse=True):
        L.append(f"### {p.get('title') or 'Untitled clip'}")
        if p.get("duration"): L.append(f"*~{p['duration']:.1f}s clip*  ")
        L.append(f"\n{p.get('description','')}\n")
        pal = p.get("palette", [])
        if pal:
            L.append("**Palette:** " + " · ".join(f"`{c}`" for c in pal))
            L.append("\n```css\n:root {")
            for i,c in enumerate(pal): L.append(f"  --motion-{i+1}: {c};")
            L.append("}\n```")
        L.append(f"\n[View on Pinterest]({p.get('url','#')})\n\n---\n")
    MOTION_MD.write_text("\n".join(L), encoding="utf-8")

def main():
    if not os.environ.get("GROQ_API_KEY"):
        print("❌ GROQ_API_KEY not set"); sys.exit(1)
    cfg = yaml.safe_load(CFG.read_text()) if CFG.exists() else {}
    uname = cfg.get("pinterest_username","")
    boards = list((cfg.get("boards") or {"web-ideas":"references","design-assets":"assets"}).keys())
    if not uname: print("❌ no username"); sys.exit(1)

    vault = json.loads(DB.read_text()) if DB.exists() else {"pins":{}}
    vault.setdefault("motion", {})
    checked = set(vault.setdefault("motion_checked", []))
    client = Groq()

    pids = []
    for b in boards: pids += rss_pids(uname, b)
    seen = set()
    print(f"\n🎬 Motion scan — {len(pids)} pins from {boards}")

    new = 0
    for pid, rtitle in pids:
        if pid in seen: continue
        seen.add(pid)
        if pid in vault["motion"]:
            continue
        if pid in checked:
            continue
        title, desc, vurl = pin_data(pid)
        time.sleep(0.4)
        checked.add(pid)
        if not vurl:
            continue  # image pin — handled by sync.py
        print(f"  🎞  {(title or rtitle or pid)[:42]} ...", end=" ", flush=True)
        tmp = Path(tempfile.mkdtemp(prefix="motion_"))
        try:
            frames, dur = grab_frames(vurl, tmp)
            if not frames:
                print("no frames, skip"); continue
            pal = palette(frames[len(frames)//2])
            text = describe(client, frames)
            vault["motion"][pid] = {
                "id": pid, "title": title or rtitle or "Untitled clip",
                "description": text, "palette": pal, "duration": round(dur,1),
                "url": f"https://www.pinterest.com/pin/{pid}/",
                "analyzed_at": datetime.now().isoformat(),
            }
            new += 1
            print(f"✅ ({len(frames)} frames, {len(text)} chars)")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)  # delete frames/video data

    vault["motion_checked"] = sorted(checked)
    DB.write_text(json.dumps(vault, indent=2))
    gen_md(vault)
    print(f"\n💾 vault.json updated — {len(vault['motion'])} motion clips ({new} new)")
    print(f"📄 {MOTION_MD}\n✅ Done (no video files kept).")

if __name__ == "__main__":
    main()
