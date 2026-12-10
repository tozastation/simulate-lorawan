#!/usr/bin/env python3
"""
Generate an interactive HTML animation of LoRaWAN + BLE topology, GL rotation,
and BLE packet collisions from ns-3 tarako simulation CSV logs.

Usage:
  .venv/bin/python scripts/animate_topology.py \
      --dir output/animation \
      --out output/animation/topology_animation.html
"""
import argparse
import glob
import json
import math
import os
import pandas as pd


def find_latest(directory: str, pattern: str) -> str:
    files = sorted(glob.glob(os.path.join(directory, pattern)), key=os.path.getmtime)
    if not files:
        raise FileNotFoundError(f"No files matching {pattern} in {directory}")
    return files[-1]


def build_dataset(
    log_csv: str,
    events_csv: str,
    pair_csv: str | None,
    multi_gw: bool = False,
    frame_bucket_s: float = 0.2,
) -> dict:
    nodes_df = pd.read_csv(log_csv).sort_values("id")
    ev_df = pd.read_csv(events_csv)

    # Initial roles from INIT_* events
    init_roles = {}
    init_belong = {}
    for _, r in ev_df[ev_df["type"].str.startswith("INIT_")].iterrows():
        role = r["type"].replace("INIT_", "")
        init_roles[r["src_ble"]] = role
        init_belong[r["src_ble"]] = str(r["detail"])

    # Spread overlapping coordinates slightly so co-located nodes at a station are clearly visible
    nodes = []
    coord_counts: dict[tuple[float, float], int] = {}
    for _, r in nodes_df.iterrows():
        lat = float(r["pos_x"])
        lon = float(r["pos_y"])
        key = (round(lat, 5), round(lon, 5))
        idx = coord_counts.get(key, 0)
        coord_counts[key] = idx + 1
        ble = str(r["ble_network_addr"])
        nodes.append({
            "id": int(r["id"]),
            "lora": int(r["lora_network_addr"]),
            "ble": ble,
            "lat": lat,
            "lon": lon,
            "belong": init_belong.get(ble, ""),
            "init_role": init_roles.get(ble, "LORA"),
            "total_e": round(float(r["total_energy_consumption"]), 5),
            "lora_e": round(float(r["lora_energy_consumption"]), 5),
            "ble_e": round(float(r["ble_energy_consumption"]), 5),
        })

    lora_to_ble = {n["lora"]: n["ble"] for n in nodes}

    # Group edges from pair_csv (undirected unique pairs)
    edges = []
    seen_edges = set()
    if pair_csv and os.path.exists(pair_csv):
        with open(pair_csv, "r", encoding="utf-8") as f:
            for line in f:
                parts = line.strip().split(",")
                if len(parts) >= 3:
                    a = lora_to_ble.get(int(parts[1]))
                    b = lora_to_ble.get(int(parts[2]))
                    if a and b and a != b:
                        e = tuple(sorted((a, b)))
                        if e not in seen_edges:
                            seen_edges.add(e)
                            edges.append([e[0], e[1]])

    # Match BLE TX -> BLE RX within 0.5s to detect collisions/drops
    tx_rows = ev_df[ev_df["type"].isin(["BLE_GM_TX", "BLE_DL_TX"])]
    rx_rows = ev_df[ev_df["type"] == "BLE_RX"]
    rx_by_pair: dict[tuple[str, str], list[tuple[int, float]]] = {}
    for idx, r in rx_rows.iterrows():
        rx_by_pair.setdefault((str(r["src_ble"]), str(r["dst_ble"])), []).append((idx, float(r["time_s"])))

    rx_used: set[int] = set()
    tx_status: dict[int, bool] = {}
    for idx, r in tx_rows.iterrows():
        key = (str(r["src_ble"]), str(r["dst_ble"]))
        t = float(r["time_s"])
        matched = False
        for r_idx, rt in rx_by_pair.get(key, []):
            if r_idx not in rx_used and t <= rt <= t + 0.5:
                rx_used.add(r_idx)
                matched = True
                break
        tx_status[idx] = matched

    # Build timeline events grouped into logical animation frames (time buckets of 0.25s)
    timeline = []
    for idx, r in ev_df.iterrows():
        etype = str(r["type"])
        if etype.startswith("INIT_") or etype == "BLE_RX":
            continue
        item = {
            "t": round(float(r["time_s"]), 4),
            "type": etype,
            "node_id": int(r["node_id"]),
            "src": str(r["src_ble"]),
            "dst": str(r["dst_ble"]),
            "detail": "" if pd.isna(r["detail"]) else str(r["detail"]),
            "ok": True,
        }
        if etype in ("BLE_GM_TX", "BLE_DL_TX"):
            item["ok"] = bool(tx_status.get(idx, False))
            if not item["ok"]:
                item["type"] = etype + "_DROP"
        timeline.append(item)

    timeline.sort(key=lambda x: (x["t"], 0 if "TX" in x["type"] else 1))

    # Group events into frames (0.2s burst window for small runs, or e.g. 600s round window for large runs)
    frames = []
    for ev in timeline:
        if not frames or (ev["t"] - frames[-1]["t"] > frame_bucket_s):
            frames.append({"t": ev["t"], "events": [ev]})
        else:
            frames[-1]["events"].append(ev)

    gateways = [{"lat": 34.984811, "lon": 136.962978, "label": "GW1 (北部中)"}]
    if multi_gw:
        gateways.extend([
            {"lat": 34.969392, "lon": 136.924615, "label": "GW2"},
            {"lat": 34.953981, "lon": 136.962864, "label": "GW3"},
            {"lat": 34.973183, "lon": 136.967018, "label": "GW4"},
        ])

    return {
        "gateway": gateways[0],
        "gateways": gateways,
        "nodes": nodes,
        "edges": edges,
        "frames": frames,
        "summary": {
            "total_events": len(timeline),
            "total_frames": len(frames),
            "ble_tx_ok": sum(1 for e in timeline if e["type"] in ("BLE_GM_TX", "BLE_DL_TX")),
            "ble_tx_drop": sum(1 for e in timeline if e["type"].endswith("_DROP")),
            "lora_tx": sum(1 for e in timeline if e["type"] == "LORA_TX"),
            "role_gl": sum(1 for e in timeline if e["type"] == "ROLE_GL"),
            "role_gm": sum(1 for e in timeline if e["type"] == "ROLE_GM"),
        },
    }


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>LoRaWAN + BLE Topology & Collision Animation</title>
<style>
  :root {
    --bg: #0f172a; --panel: #1e293b; --border: #334155; --text: #e2e8f0; --muted: #94a3b8;
    --gl: #f59e0b; --gm: #38bdf8; --gw: #a855f7; --drop: #ef4444; --dl: #22c55e; --lora: #c084fc;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", sans-serif; background: var(--bg); color: var(--text); display: flex; flex-direction: column; height: 100vh; }
  header { padding: 10px 16px; background: var(--panel); border-bottom: 1px solid var(--border); display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
  header h1 { margin: 0; font-size: 16px; font-weight: 600; }
  .stats { display: flex; gap: 14px; font-size: 12px; color: var(--muted); flex-wrap: wrap; }
  .stats b { color: var(--text); font-variant-numeric: tabular-nums; }
  .stats .danger b { color: var(--drop); }
  .main { flex: 1; display: grid; grid-template-columns: 1fr 330px; min-height: 0; }
  .canvas-wrap { position: relative; overflow: hidden; }
  canvas { width: 100%; height: 100%; display: block; }
  .sidebar { background: var(--panel); border-left: 1px solid var(--border); display: flex; flex-direction: column; min-height: 0; }
  .legend { padding: 10px 12px; border-bottom: 1px solid var(--border); font-size: 12px; display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .leg-item { display: flex; align-items: center; gap: 6px; }
  .dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; flex-shrink: 0; }
  .log-head { padding: 8px 12px; font-size: 12px; font-weight: 600; color: var(--muted); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; }
  .log-list { flex: 1; overflow-y: auto; padding: 8px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; line-height: 1.5; }
  .ev { padding: 3px 6px; border-radius: 4px; margin-bottom: 3px; background: rgba(15,23,42,0.5); }
  .ev.drop { background: rgba(239,68,68,0.18); border-left: 3px solid var(--drop); color: #fecaca; }
  .ev.lora { border-left: 3px solid var(--lora); }
  .ev.dl { border-left: 3px solid var(--dl); }
  .ev.role { border-left: 3px solid var(--gl); background: rgba(245,158,11,0.14); }
  .controls { padding: 10px 16px; background: var(--panel); border-top: 1px solid var(--border); display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  button { background: #334155; color: var(--text); border: 1px solid #475569; border-radius: 6px; padding: 6px 12px; font-size: 12px; cursor: pointer; }
  button:hover { background: #475569; }
  button.primary { background: #2563eb; border-color: #3b82f6; }
  input[type=range] { flex: 1; min-width: 180px; }
  select { background: #334155; color: var(--text); border: 1px solid #475569; border-radius: 6px; padding: 5px 8px; font-size: 12px; }
  .tooltip { position: absolute; pointer-events: none; background: rgba(15,23,42,0.95); border: 1px solid var(--border); border-radius: 6px; padding: 8px 10px; font-size: 12px; display: none; line-height: 1.5; }
</style>
</head>
<body>
<header>
  <h1>LoRaWAN + BLE トポロジ & コリジョン可視化</h1>
  <div class="stats">
    <span>時刻: <b id="st-time">0.0s</b></span>
    <span>フレーム: <b id="st-frame">0 / 0</b></span>
    <span>稼働 GL: <b id="st-gl">0</b></span>
    <span>BLE 成功: <b id="st-ok">0</b></span>
    <span class="danger">BLE 衝突/損失: <b id="st-drop">0</b></span>
    <span>LoRa 送信: <b id="st-lora">0</b></span>
  </div>
</header>

<div class="main">
  <div class="canvas-wrap">
    <canvas id="cv"></canvas>
    <div id="tip" class="tooltip"></div>
  </div>
  <div class="sidebar">
    <div class="legend">
      <div class="leg-item"><span class="dot" style="background:var(--gl)"></span>Group Leader (GL)</div>
      <div class="leg-item"><span class="dot" style="background:var(--gm)"></span>Group Member (GM)</div>
      <div class="leg-item"><span class="dot" style="background:var(--gw)"></span>LoRaWAN Gateway</div>
      <div class="leg-item"><span class="dot" style="background:var(--dl)"></span>BLE 交代通知 (成功)</div>
      <div class="leg-item"><span class="dot" style="background:var(--drop)"></span>BLE 衝突 / 損失</div>
      <div class="leg-item"><span class="dot" style="background:var(--lora)"></span>LoRaWAN 代理送信</div>
    </div>
    <div class="log-head">
      <span>このフレームのイベント</span>
      <span id="frame-count">0 件</span>
    </div>
    <div class="log-list" id="log-list"></div>
  </div>
</div>

<div class="controls">
  <button id="btn-play" class="primary">▶ 再生</button>
  <button id="btn-prev">◀ 前</button>
  <button id="btn-next">次 ▶</button>
  <button id="btn-reset">↺ 最初へ</button>
  <input id="slider" type="range" min="0" max="0" value="0" />
  <label style="font-size:12px;color:var(--muted)">速度:
    <select id="speed">
      <option value="1800">0.5x (じっくり)</option>
      <option value="1000" selected>1.0x</option>
      <option value="500">2.0x</option>
      <option value="200">5.0x</option>
    </select>
  </label>
  <label style="font-size:12px;color:var(--muted)">背景:
    <select id="basemap-sel">
      <option value="aerial" selected>航空写真 (国土地理院)</option>
      <option value="pale">淡色地図 (国土地理院)</option>
      <option value="dark">ダーク</option>
    </select>
  </label>
  <label style="font-size:12px;color:var(--muted)">
    <input type="checkbox" id="only-drops" /> 衝突フレームのみ表示
  </label>
</div>

<script>
const DATA = __DATA_JSON__;

const cv = document.getElementById('cv');
const ctx = cv.getContext('2d');
const tip = document.getElementById('tip');
const slider = document.getElementById('slider');
const logList = document.getElementById('log-list');
const btnPlay = document.getElementById('btn-play');
const speedSel = document.getElementById('speed');
const basemapSel = document.getElementById('basemap-sel');
const onlyDropsChk = document.getElementById('only-drops');

// Web Mercator projection helpers for exact alignment with GSI map tiles
function lonToMercX(lon) { return (lon + 180.0) / 360.0; }
function latToMercY(lat) {
  const rad = lat * Math.PI / 180.0;
  return (1.0 - Math.log(Math.tan(rad) + 1.0 / Math.cos(rad)) / Math.PI) / 2.0;
}

const tileCache = {};
function getTileImg(mode, z, x, y) {
  const key = `${mode}/${z}/${x}/${y}`;
  if (tileCache[key]) return tileCache[key];
  const img = new Image();
  img.crossOrigin = 'anonymous';
  const ext = mode === 'aerial' ? 'jpg' : 'png';
  const layer = mode === 'aerial' ? 'seamlessphoto' : 'pale';
  img.src = `https://cyberjapandata.gsi.go.jp/xyz/${layer}/${z}/${x}/${y}.${ext}`;
  img.onload = () => draw();
  tileCache[key] = img;
  return img;
}

let frameIdx = 0;
let playing = false;
let animPhase = 0; // 0..1 within current frame
let lastTs = 0;

// Precompute cumulative role state & counters at each frame
const nodeByBle = {};
DATA.nodes.forEach(n => { nodeByBle[n.ble] = n; });

const stateSnapshots = [];
{
  const roles = {};
  DATA.nodes.forEach(n => { roles[n.ble] = n.init_role; });
  let ok = 0, drop = 0, lora = 0;
  stateSnapshots.push({ roles: {...roles}, ok, drop, lora });
  for (const fr of DATA.frames) {
    for (const ev of fr.events) {
      if (ev.type === 'BLE_GM_TX' || ev.type === 'BLE_DL_TX') ok++;
      else if (ev.type.endsWith('_DROP')) drop++;
      else if (ev.type === 'LORA_TX') lora++;
      else if (ev.type === 'ROLE_GL') roles[ev.src] = 'GL';
      else if (ev.type === 'ROLE_GM') roles[ev.src] = 'GM';
    }
    stateSnapshots.push({ roles: {...roles}, ok, drop, lora });
  }
}

slider.max = Math.max(0, DATA.frames.length - 1);

// Coordinate projection in Web Mercator (preserves true aspect ratio & aligns with GSI tiles)
const allPts = [...DATA.nodes, DATA.gateway];
const mercXs = allPts.map(p => lonToMercX(p.lon));
const mercYs = allPts.map(p => latToMercY(p.lat));
const minMX = Math.min(...mercXs);
const maxMX = Math.max(...mercXs);
const minMY = Math.min(...mercYs);
const maxMY = Math.max(...mercYs);

function getViewport() {
  const pad = 56;
  const w = Math.max(cv.clientWidth - pad * 2, 100);
  const h = Math.max(cv.clientHeight - pad * 2, 100);
  const spanX = Math.max(maxMX - minMX, 1e-6);
  const spanY = Math.max(maxMY - minMY, 1e-6);
  const scale = Math.min(w / spanX, h / spanY);
  const cx = (minMX + maxMX) / 2;
  const cy = (minMY + maxMY) / 2;
  return { scale, cx, cy, cw: cv.clientWidth, ch: cv.clientHeight };
}

function project(lat, lon) {
  const vp = getViewport();
  const x = vp.cw / 2 + (lonToMercX(lon) - vp.cx) * vp.scale;
  const y = vp.ch / 2 + (latToMercY(lat) - vp.cy) * vp.scale;
  return { x, y };
}

function drawBasemap() {
  const mode = basemapSel.value;
  const vp = getViewport();
  ctx.fillStyle = '#0f172a';
  ctx.fillRect(0, 0, vp.cw, vp.ch);
  if (mode === 'dark') return;

  const z = Math.max(12, Math.min(17, Math.round(Math.log2(vp.scale / 256))));
  const n = Math.pow(2, z);
  const leftMX = vp.cx - (vp.cw / 2) / vp.scale;
  const rightMX = vp.cx + (vp.cw / 2) / vp.scale;
  const topMY = vp.cy - (vp.ch / 2) / vp.scale;
  const bottomMY = vp.cy + (vp.ch / 2) / vp.scale;

  const x0 = Math.max(0, Math.floor(leftMX * n));
  const x1 = Math.min(n - 1, Math.floor(rightMX * n));
  const y0 = Math.max(0, Math.floor(topMY * n));
  const y1 = Math.min(n - 1, Math.floor(bottomMY * n));

  for (let tx = x0; tx <= x1; tx++) {
    for (let ty = y0; ty <= y1; ty++) {
      const img = getTileImg(mode, z, tx, ty);
      if (img.complete && img.naturalWidth > 0) {
        const px = vp.cw / 2 + (tx / n - vp.cx) * vp.scale;
        const py = vp.ch / 2 + (ty / n - vp.cy) * vp.scale;
        const pw = (1 / n) * vp.scale;
        ctx.drawImage(img, px, py, pw + 0.5, pw + 0.5);
      }
    }
  }
  // Subtle dark scrim so wireless links and markers stand out over aerial imagery
  ctx.fillStyle = mode === 'aerial' ? 'rgba(15, 23, 42, 0.32)' : 'rgba(15, 23, 42, 0.14)';
  ctx.fillRect(0, 0, vp.cw, vp.ch);

  ctx.save();
  ctx.font = '11px -apple-system, sans-serif';
  ctx.fillStyle = 'rgba(241, 245, 249, 0.85)';
  ctx.textAlign = 'right';
  const credit = mode === 'aerial' ? '出典：国土地理院（シームレス空中写真）' : '出典：国土地理院（淡色地図）';
  ctx.fillText(credit, vp.cw - 10, vp.ch - 10);
  ctx.restore();
}
basemapSel.addEventListener('change', () => draw());

function resize() {
  const dpr = window.devicePixelRatio || 1;
  cv.width = cv.clientWidth * dpr;
  cv.height = cv.clientHeight * dpr;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  draw();
}
window.addEventListener('resize', resize);

function updateSidebar() {
  const fr = DATA.frames[frameIdx];
  const snap = stateSnapshots[frameIdx + 1] || stateSnapshots[0];
  const glCount = Object.values(snap.roles).filter(r => r === 'GL').length;

  document.getElementById('st-time').textContent = fr ? `${fr.t.toFixed(2)}s (${(fr.t/60).toFixed(1)}m)` : '0.0s';
  document.getElementById('st-frame').textContent = `${frameIdx + 1} / ${DATA.frames.length}`;
  document.getElementById('st-gl').textContent = glCount;
  document.getElementById('st-ok').textContent = snap.ok;
  document.getElementById('st-drop').textContent = snap.drop;
  document.getElementById('st-lora').textContent = snap.lora;
  slider.value = frameIdx;

  if (!fr) return;
  document.getElementById('frame-count').textContent = `${fr.events.length} 件`;
  logList.innerHTML = fr.events.map(ev => {
    let cls = 'ev';
    let label = ev.type;
    if (ev.type.endsWith('_DROP')) { cls += ' drop'; label = ev.type === 'BLE_DL_TX_DROP' ? '💥 DL衝突' : '💥 GM衝突'; }
    else if (ev.type === 'LORA_TX') { cls += ' lora'; label = '📡 LoRa送信'; }
    else if (ev.type === 'BLE_DL_TX') { cls += ' dl'; label = '🔁 交代通知'; }
    else if (ev.type === 'ROLE_GL') { cls += ' role'; label = '⭐ GL昇格'; }
    else if (ev.type === 'ROLE_GM') { cls += ' role'; label = '↓ GL降格'; }
    else if (ev.type === 'BLE_GM_TX') { label = '📶 BLE送信'; }
    return `<div class="${cls}"><b>${label}</b> ${ev.src} → ${ev.dst} <span style="color:#94a3b8">${ev.detail}</span></div>`;
  }).join('');
}

function drawArrow(p1, p2, color, phase, dashed = false, curved = false) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.lineWidth = curved ? 2.2 : 1.6;
  if (dashed) ctx.setLineDash([5, 4]);
  ctx.beginPath();
  if (curved) {
    const mx = (p1.x + p2.x) / 2 - (p2.y - p1.y) * 0.12;
    const my = (p1.y + p2.y) / 2 + (p2.x - p1.x) * 0.12;
    ctx.moveTo(p1.x, p1.y);
    ctx.quadraticCurveTo(mx, my, p2.x, p2.y);
    ctx.stroke();
    // Moving dot along curve
    const t = phase;
    const bx = (1-t)*(1-t)*p1.x + 2*(1-t)*t*mx + t*t*p2.x;
    const by = (1-t)*(1-t)*p1.y + 2*(1-t)*t*my + t*t*p2.y;
    ctx.setLineDash([]);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(bx, by, 4.5, 0, Math.PI * 2);
    ctx.fill();
  } else {
    ctx.moveTo(p1.x, p1.y);
    ctx.lineTo(p2.x, p2.y);
    ctx.stroke();
    const px = p1.x + (p2.x - p1.x) * phase;
    const py = p1.y + (p2.y - p1.y) * phase;
    ctx.setLineDash([]);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(px, py, 3.8, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.restore();
}

function draw() {
  drawBasemap();
  const snap = stateSnapshots[frameIdx + 1] || stateSnapshots[0];
  const fr = DATA.frames[frameIdx];

  // 1. Group topology edges
  ctx.save();
  ctx.strokeStyle = 'rgba(148, 163, 184, 0.22)';
  ctx.lineWidth = 1;
  for (const [a, b] of DATA.edges) {
    const pa = project(nodeByBle[a].lat, nodeByBle[a].lon);
    const pb = project(nodeByBle[b].lat, nodeByBle[b].lon);
    ctx.beginPath();
    ctx.moveTo(pa.x, pa.y);
    ctx.lineTo(pb.x, pb.y);
    ctx.stroke();
  }
  ctx.restore();

  const gwP = project(DATA.gateway.lat, DATA.gateway.lon);

  // 2. Active events in current frame
  if (fr) {
    for (const ev of fr.events) {
      const srcN = nodeByBle[ev.src];
      if (!srcN) continue;
      const p1 = project(srcN.lat, srcN.lon);
      if (ev.type === 'LORA_TX') {
        drawArrow(p1, gwP, '#c084fc', animPhase, false, true);
      } else if (ev.type === 'BLE_GM_TX') {
        const dstN = nodeByBle[ev.dst];
        if (dstN) drawArrow(p1, project(dstN.lat, dstN.lon), '#38bdf8', animPhase);
      } else if (ev.type === 'BLE_DL_TX') {
        const dstN = nodeByBle[ev.dst];
        if (dstN) drawArrow(p1, project(dstN.lat, dstN.lon), '#22c55e', animPhase);
      } else if (ev.type.endsWith('_DROP')) {
        const dstN = nodeByBle[ev.dst];
        if (dstN) {
          const p2 = project(dstN.lat, dstN.lon);
          const mid = { x: (p1.x + p2.x) / 2, y: (p1.y + p2.y) / 2 };
          drawArrow(p1, mid, '#ef4444', Math.min(1, animPhase * 1.4), true);
          // Red collision burst ring + X
          ctx.save();
          ctx.strokeStyle = `rgba(239, 68, 68, ${1 - animPhase * 0.6})`;
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(mid.x, mid.y, 6 + animPhase * 14, 0, Math.PI * 2);
          ctx.stroke();
          ctx.beginPath();
          ctx.moveTo(mid.x - 5, mid.y - 5); ctx.lineTo(mid.x + 5, mid.y + 5);
          ctx.moveTo(mid.x + 5, mid.y - 5); ctx.lineTo(mid.x - 5, mid.y + 5);
          ctx.stroke();
          ctx.restore();
        }
      }
    }
  }

  // 3. Draw Gateway
  ctx.save();
  ctx.translate(gwP.x, gwP.y);
  ctx.fillStyle = '#a855f7';
  ctx.strokeStyle = '#f3e8ff';
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(0, -11); ctx.lineTo(11, 0); ctx.lineTo(0, 11); ctx.lineTo(-11, 0); ctx.closePath();
  ctx.fill(); ctx.stroke();
  ctx.fillStyle = '#f3e8ff';
  ctx.font = 'bold 11px sans-serif';
  ctx.fillText('GW', 14, 4);
  ctx.restore();

  // 4. Draw Nodes
  for (const n of DATA.nodes) {
    const p = project(n.lat, n.lon);
    const role = snap.roles[n.ble] || n.init_role;
    const isGL = role === 'GL';
    const r = isGL ? 8 : 5.5;

    ctx.save();
    if (isGL) {
      ctx.beginPath();
      ctx.arc(p.x, p.y, r + 5, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(245, 158, 11, 0.22)';
      ctx.fill();
    }
    ctx.beginPath();
    ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
    ctx.fillStyle = isGL ? '#f59e0b' : (role === 'GM' ? '#38bdf8' : '#94a3b8');
    ctx.fill();
    ctx.strokeStyle = '#0f172a';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    ctx.fillStyle = '#cbd5e1';
    ctx.font = '10px ui-monospace, monospace';
    ctx.fillText(n.ble, p.x + 9, p.y + 3);
    ctx.restore();
  }
}

function stepFrame(delta) {
  let next = frameIdx + delta;
  if (onlyDropsChk.checked) {
    while (next >= 0 && next < DATA.frames.length && !DATA.frames[next].events.some(e => e.type.endsWith('_DROP'))) {
      next += delta;
    }
  }
  if (next >= 0 && next < DATA.frames.length) {
    frameIdx = next;
    animPhase = 0;
    updateSidebar();
    draw();
  } else if (playing) {
    playing = false;
    btnPlay.textContent = '▶ 再生';
  }
}

function loop(ts) {
  if (playing) {
    if (!lastTs) lastTs = ts;
    const dt = ts - lastTs;
    lastTs = ts;
    const dur = Number(speedSel.value);
    animPhase += dt / dur;
    if (animPhase >= 1) {
      stepFrame(1);
    } else {
      draw();
    }
  } else {
    lastTs = 0;
  }
  requestAnimationFrame(loop);
}

btnPlay.onclick = () => {
  playing = !playing;
  btnPlay.textContent = playing ? '⏸ 一時停止' : '▶ 再生';
};
document.getElementById('btn-prev').onclick = () => { playing = false; btnPlay.textContent = '▶ 再生'; stepFrame(-1); };
document.getElementById('btn-next').onclick = () => { playing = false; btnPlay.textContent = '▶ 再生'; stepFrame(1); };
document.getElementById('btn-reset').onclick = () => { playing = false; btnPlay.textContent = '▶ 再生'; frameIdx = 0; animPhase = 0; updateSidebar(); draw(); };
slider.oninput = () => { frameIdx = Number(slider.value); animPhase = 0.5; updateSidebar(); draw(); };

cv.addEventListener('mousemove', e => {
  const rect = cv.getBoundingClientRect();
  const mx = e.clientX - rect.left;
  const my = e.clientY - rect.top;
  const snap = stateSnapshots[frameIdx + 1] || stateSnapshots[0];
  let hit = null;
  for (const n of DATA.nodes) {
    const p = project(n.lat, n.lon);
    if (Math.hypot(p.x - mx, p.y - my) < 12) { hit = n; break; }
  }
  if (hit) {
    tip.style.display = 'block';
    tip.style.left = (mx + 14) + 'px';
    tip.style.top = (my + 14) + 'px';
    tip.innerHTML = `<b>Node ${hit.id} (${hit.ble})</b><br/>` +
      `Station: ${hit.belong}<br/>Role: ${snap.roles[hit.ble]}<br/>` +
      `Total: ${hit.total_e} (LoRa: ${hit.lora_e}, BLE: ${hit.ble_e})`;
  } else {
    tip.style.display = 'none';
  }
});

resize();
updateSidebar();
requestAnimationFrame(loop);
</script>
</body>
</html>
"""


def _lon_to_merc_x(lon: float) -> float:
    return (lon + 180.0) / 360.0


def _lat_to_merc_y(lat: float) -> float:
    rad = math.radians(lat)
    return (1.0 - math.asinh(math.tan(rad)) / math.pi) / 2.0


def fetch_gsi_basemap(
    xlim: tuple[float, float],
    ylim: tuple[float, float],
    basemap: str = "aerial",
    target_px: int = 1000,
) -> tuple | None:
    """Fetch and stitch GSI map tiles (seamlessphoto or pale) in Web Mercator coordinates.

    Returns (PIL.Image, (left_mx, right_mx, bottom_my, top_my)) where my is inverted
    for matplotlib's y-up axis (we plot -merc_y so north is up).
    """
    import subprocess
    from PIL import Image

    if basemap not in ("aerial", "pale"):
        return None

    layer = "seamlessphoto" if basemap == "aerial" else "pale"
    ext = "jpg" if basemap == "aerial" else "png"
    span_x = max(xlim[1] - xlim[0], 1e-6)
    z = max(12, min(17, int(round(math.log2(target_px / (256.0 * span_x))))))
    n = 2 ** z

    # ylim is (-merc_y_max, -merc_y_min) -> merc_y_min = -ylim[1], merc_y_max = -ylim[0]
    my_min = -ylim[1]
    my_max = -ylim[0]
    x0 = max(0, int(math.floor(xlim[0] * n)))
    x1 = min(n - 1, int(math.floor(xlim[1] * n)))
    y0 = max(0, int(math.floor(my_min * n)))
    y1 = min(n - 1, int(math.floor(my_max * n)))

    cache_dir = os.path.join("/tmp/gsi_tile_cache", layer, str(z))
    os.makedirs(cache_dir, exist_ok=True)

    stitched = Image.new("RGB", ((x1 - x0 + 1) * 256, (y1 - y0 + 1) * 256), (15, 23, 42))
    fetched_any = False
    for tx in range(x0, x1 + 1):
        for ty in range(y0, y1 + 1):
            local_path = os.path.join(cache_dir, f"{tx}_{ty}.{ext}")
            if not os.path.exists(local_path) or os.path.getsize(local_path) == 0:
                url = f"https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{tx}/{ty}.{ext}"
                subprocess.run(
                    ["curl", "-fsSL", "--max-time", "15", "-o", local_path, url],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
                try:
                    tile_img = Image.open(local_path).convert("RGB")
                    stitched.paste(tile_img, ((tx - x0) * 256, (ty - y0) * 256))
                    fetched_any = True
                except Exception:
                    pass

    if not fetched_any:
        return None

    # Darken slightly so wireless links/markers pop cleanly on top of aerial imagery
    if basemap == "aerial":
        overlay = Image.new("RGB", stitched.size, (15, 23, 42))
        stitched = Image.blend(stitched, overlay, alpha=0.30)
    else:
        overlay = Image.new("RGB", stitched.size, (15, 23, 42))
        stitched = Image.blend(stitched, overlay, alpha=0.12)

    extent = (x0 / n, (x1 + 1) / n, -(y1 + 1) / n, -y0 / n)
    return stitched, extent


def render_gif(data: dict, gif_path: str, fps: int = 2, basemap: str = "aerial") -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch
    from PIL import Image
    import io

    nodes = data["nodes"]
    # Project coordinates to Web Mercator (x = merc_x, y = -merc_y so North is up)
    for n in nodes:
        n["mx"] = _lon_to_merc_x(n["lon"])
        n["my"] = -_lat_to_merc_y(n["lat"])
    node_by_ble = {n["ble"]: n for n in nodes}
    gateways = [dict(g) for g in data.get("gateways", [data["gateway"]])]
    for g in gateways:
        g["mx"] = _lon_to_merc_x(g["lon"])
        g["my"] = -_lat_to_merc_y(g["lat"])
    edges = data["edges"]
    frames = data["frames"]
    is_dense = len(nodes) > 100

    def nearest_gw(src_node):
        return min(
            gateways,
            key=lambda g: (src_node["mx"] - g["mx"]) ** 2 + (src_node["my"] - g["my"]) ** 2,
        )

    # Precompute cumulative snapshots
    roles = {n["ble"]: n["init_role"] for n in nodes}
    snapshots = []
    ok = drop = lora = 0
    for fr in frames:
        for ev in fr["events"]:
            et = ev["type"]
            if et in ("BLE_GM_TX", "BLE_DL_TX"):
                ok += 1
            elif et.endswith("_DROP"):
                drop += 1
            elif et == "LORA_TX":
                lora += 1
            elif et == "ROLE_GL":
                roles[ev["src"]] = "GL"
            elif et == "ROLE_GM":
                roles[ev["src"]] = "GM"
        snapshots.append((dict(roles), ok, drop, lora))

    all_mx = [n["mx"] for n in nodes] + [g["mx"] for g in gateways]
    all_my = [n["my"] for n in nodes] + [g["my"] for g in gateways]
    span_x = max(max(all_mx) - min(all_mx), 1e-6)
    span_y = max(max(all_my) - min(all_my), 1e-6)
    cx = (min(all_mx) + max(all_mx)) / 2.0
    cy = (min(all_my) + max(all_my)) / 2.0

    # Match figure aspect ratio (8.0 x 5.2 -> ~1.54) in Web Mercator so aerial tiles are undistorted
    target_aspect = 1.55
    half_x = span_x * 0.65
    half_y = span_y * 0.65
    if half_x / half_y < target_aspect:
        half_x = half_y * target_aspect
    else:
        half_y = half_x / target_aspect
    xlim = (cx - half_x, cx + half_x)
    ylim = (cy - half_y, cy + half_y)

    basemap_result = fetch_gsi_basemap(xlim, ylim, basemap=basemap)

    pil_frames = []
    for idx, fr in enumerate(frames):
        snap_roles, c_ok, c_drop, c_lora = snapshots[idx]
        gl_count = sum(1 for r in snap_roles.values() if r == "GL")

        fig, ax = plt.subplots(figsize=(8.0, 5.2), dpi=110)
        fig.patch.set_facecolor("#0f172a")
        ax.set_facecolor("#0f172a")
        if basemap_result is not None:
            bg_img, bg_extent = basemap_result
            ax.imshow(bg_img, extent=bg_extent, aspect="equal", zorder=0)
        ax.set_xlim(*xlim)
        ax.set_ylim(*ylim)
        ax.set_aspect("equal", adjustable="box")
        ax.set_xticks([])
        ax.set_yticks([])
        for sp in ax.spines.values():
            sp.set_color("#334155")

        # Topology edges
        for a, b in edges:
            na, nb = node_by_ble[a], node_by_ble[b]
            ax.plot([na["mx"], nb["mx"]], [na["my"], nb["my"]],
                    color="#e2e8f0", alpha=0.45, lw=1.0, zorder=1)

        # Active events
        for ev in fr["events"]:
            src = node_by_ble.get(ev["src"])
            if not src:
                continue
            et = ev["type"]
            if et == "LORA_TX":
                target_gw = nearest_gw(src)
                if is_dense:
                    ax.plot(
                        [src["mx"], target_gw["mx"]],
                        [src["my"], target_gw["my"]],
                        color="#d8b4fe",
                        lw=0.65,
                        alpha=0.28,
                        zorder=2,
                    )
                else:
                    arr = FancyArrowPatch(
                        (src["mx"], src["my"]), (target_gw["mx"], target_gw["my"]),
                        connectionstyle="arc3,rad=0.14", color="#d8b4fe",
                        arrowstyle="-|>", mutation_scale=10, lw=2.0, alpha=0.92, zorder=3
                    )
                    ax.add_patch(arr)
            elif et == "BLE_GM_TX":
                dst = node_by_ble.get(ev["dst"])
                if dst:
                    if is_dense:
                        ax.plot([src["mx"], dst["mx"]], [src["my"], dst["my"]],
                                color="#38bdf8", lw=0.8, alpha=0.55, zorder=3)
                    else:
                        ax.annotate("", xy=(dst["mx"], dst["my"]), xytext=(src["mx"], src["my"]),
                                    arrowprops=dict(arrowstyle="-|>", color="#38bdf8", lw=1.4, alpha=0.9), zorder=3)
            elif et == "BLE_DL_TX":
                dst = node_by_ble.get(ev["dst"])
                if dst:
                    if is_dense:
                        ax.plot([src["mx"], dst["mx"]], [src["my"], dst["my"]],
                                color="#4ade80", lw=1.0, alpha=0.75, zorder=3)
                    else:
                        ax.annotate("", xy=(dst["mx"], dst["my"]), xytext=(src["mx"], src["my"]),
                                    arrowprops=dict(arrowstyle="-|>", color="#4ade80", lw=1.6, alpha=0.95), zorder=3)
            elif et.endswith("_DROP"):
                dst = node_by_ble.get(ev["dst"])
                if dst:
                    mx = (src["mx"] + dst["mx"]) / 2
                    my = (src["my"] + dst["my"]) / 2
                    ax.plot([src["mx"], mx], [src["my"], my], color="#f87171", ls="--",
                            lw=0.9 if is_dense else 1.3, alpha=0.9, zorder=4)
                    ax.scatter([mx], [my], marker="x", s=26 if is_dense else 50,
                               color="#ef4444", linewidths=1.5 if is_dense else 2.0, zorder=5)
                    if not is_dense:
                        ax.scatter([mx], [my], marker="o", s=150, facecolors="none",
                                   edgecolors="#ef4444", alpha=0.6, lw=1.3, zorder=4)

        # Gateways
        for gi, g in enumerate(gateways):
            ax.scatter([g["mx"]], [g["my"]], marker="D", s=110 if is_dense else 130,
                       color="#a855f7", edgecolors="#ffffff", linewidths=1.5, zorder=7)
            gw_label = f"GW{gi+1}" if len(gateways) > 1 else "LoRaWAN GW"
            ax.text(g["mx"], g["my"] - (ylim[1] - ylim[0]) * 0.035, gw_label,
                    color="#ffffff", fontsize=7.5 if is_dense else 8.5, fontweight="bold",
                    ha="center", va="top", zorder=8,
                    bbox=dict(boxstyle="round,pad=0.18", facecolor="#0f172a", edgecolor="none", alpha=0.72))

        # Nodes (vectorized scatter for speed when dense)
        gl_x, gl_y, gm_x, gm_y, lo_x, lo_y = [], [], [], [], [], []
        for n in nodes:
            role = snap_roles.get(n["ble"], n["init_role"])
            if role == "GL":
                gl_x.append(n["mx"])
                gl_y.append(n["my"])
            elif role == "GM":
                gm_x.append(n["mx"])
                gm_y.append(n["my"])
            else:
                lo_x.append(n["mx"])
                lo_y.append(n["my"])

        if lo_x:
            ax.scatter(lo_x, lo_y, s=12 if is_dense else 40, color="#cbd5e1",
                       edgecolors="#0f172a", lw=0.4 if is_dense else 0.9, zorder=5)
        if gm_x:
            ax.scatter(gm_x, gm_y, s=12 if is_dense else 40, color="#38bdf8",
                       edgecolors="#0f172a", lw=0.4 if is_dense else 0.9, zorder=5)
        if gl_x:
            ax.scatter(gl_x, gl_y, s=48 if is_dense else 210, color="#f59e0b", alpha=0.30, zorder=5)
            ax.scatter(gl_x, gl_y, s=22 if is_dense else 72, color="#f59e0b",
                       edgecolors="#ffffff", lw=0.6 if is_dense else 1.1, zorder=6)

        if basemap_result is not None:
            credit = "Map: GSI Seamless Photo (cyberjapandata.gsi.go.jp)" if basemap == "aerial" else "Map: GSI Pale (cyberjapandata.gsi.go.jp)"
            ax.text(0.99, 0.015, credit, transform=ax.transAxes, color="#f1f5f9", fontsize=6.8,
                    ha="right", va="bottom", zorder=10,
                    bbox=dict(boxstyle="round,pad=0.18", facecolor="#0f172a", edgecolor="none", alpha=0.65))

        # Title & HUD (English labels to avoid CJK font fallback issues)
        ax.set_title(
            f"LoRaWAN + BLE Topology & Collision  |  t = {fr['t']/60:.1f} min  (Frame {idx+1}/{len(frames)})",
            color="#f8fafc", fontsize=11, fontweight="bold", pad=10
        )
        hud = (
            f"Active GL: {gl_count}   |   BLE OK: {c_ok}   |   "
            f"BLE Drop/Collision: {c_drop}   |   LoRa TX: {c_lora}"
        )
        fig.text(0.5, 0.025, hud, color="#e2e8f0", fontsize=9.5, ha="center",
                 bbox=dict(boxstyle="round,pad=0.35", facecolor="#1e293b", edgecolor="#334155"))

        # Compact legend
        from matplotlib.lines import Line2D
        handles = [
            Line2D([0], [0], marker="o", color="none", markerfacecolor="#f59e0b", markersize=7, label="GL"),
            Line2D([0], [0], marker="o", color="none", markerfacecolor="#38bdf8", markersize=6, label="GM"),
            Line2D([0], [0], color="#38bdf8", lw=1.5, label="BLE GM->GL"),
            Line2D([0], [0], color="#4ade80", lw=1.6, label="BLE GL Downlink"),
            Line2D([0], [0], color="#ef4444", ls="--", marker="x", lw=1.2, label="BLE Collision"),
            Line2D([0], [0], color="#d8b4fe", lw=2.0, label="LoRaWAN TX"),
        ]
        leg = ax.legend(handles=handles, loc="upper left", frameon=True, fontsize=7.5,
                        facecolor="#1e293b", edgecolor="#334155", labelcolor="#e2e8f0", ncol=2, framealpha=0.88)
        leg.set_zorder(10)

        plt.tight_layout(rect=[0, 0.06, 1, 1])
        buf = io.BytesIO()
        fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
        plt.close(fig)
        buf.seek(0)
        pil_frames.append(Image.open(buf).convert("P", palette=Image.ADAPTIVE, colors=128))

    os.makedirs(os.path.dirname(os.path.abspath(gif_path)), exist_ok=True)
    pil_frames[0].save(
        gif_path,
        save_all=True,
        append_images=pil_frames[1:],
        duration=int(1000 / fps),
        loop=0,
        optimize=True,
    )
    print(f"Generated GIF: {gif_path} ({os.path.getsize(gif_path) / 1024:.1f} KB)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True, help="Directory containing simulation CSV outputs")
    parser.add_argument("--out", required=True, help="Output HTML file path")
    parser.add_argument("--gif", default="", help="Optional output GIF file path for README embedding")
    parser.add_argument("--fps", type=int, default=2, help="GIF frames per second")
    parser.add_argument(
        "--basemap",
        choices=["aerial", "pale", "dark"],
        default="aerial",
        help="GIF background map (aerial: GSI seamlessphoto, pale: GSI pale, dark: solid dark)",
    )
    parser.add_argument("--multi-gw", action="store_true", help="Plot all 4 Higashiura gateways")
    parser.add_argument(
        "--frame-bucket",
        type=float,
        default=0.2,
        help="Time window in seconds to group events per frame (use e.g. 600 for 901-node jittered runs)",
    )
    args = parser.parse_args()

    log_candidates = [
        f for f in sorted(glob.glob(os.path.join(args.dir, "*_log.csv")), key=os.path.getmtime)
        if not f.endswith("_ec_log.csv")
    ]
    log_csv = log_candidates[-1]
    events_csv = find_latest(args.dir, "*_events.csv")
    pair_files = sorted(glob.glob(os.path.join(args.dir, "*_group_pair.csv")), key=os.path.getmtime)
    pair_csv = pair_files[-1] if pair_files else None

    data = build_dataset(
        log_csv,
        events_csv,
        pair_csv,
        multi_gw=args.multi_gw,
        frame_bucket_s=args.frame_bucket,
    )
    html = HTML_TEMPLATE.replace("__DATA_JSON__", json.dumps(data, ensure_ascii=False))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Generated: {args.out}")
    if args.gif:
        render_gif(data, args.gif, fps=args.fps, basemap=args.basemap)
    print("Summary:", json.dumps(data["summary"], ensure_ascii=False))


if __name__ == "__main__":
    main()
