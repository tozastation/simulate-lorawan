#!/usr/bin/env python3
"""
Extract real building footprints for Higashiura Town from GSI Vector Tiles
(https://cyberjapandata.gsi.go.jp/xyz/experimental_bvmap/{z}/{x}/{y}.pbf)
around garbage stations and export them as a lightweight CSV for ns-3 BuildingsHelper.

No third-party protobuf/MVT package required (pure Python MVT decoder).
Source: Geospatial Information Authority of Japan (GSI) Vector Tiles (Basis: Fundamental Geospatial Data).
"""
import argparse
import csv
import math
import os
import subprocess
from collections import Counter


# --- Minimal Protobuf / Mapbox Vector Tile (MVT) decoder ---

def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7


def _iter_fields(buf: bytes):
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _read_varint(buf, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if wire_type == 0:
            val, pos = _read_varint(buf, pos)
            yield field_num, wire_type, val
        elif wire_type == 1:
            val = buf[pos:pos + 8]
            pos += 8
            yield field_num, wire_type, val
        elif wire_type == 2:
            length, pos = _read_varint(buf, pos)
            val = buf[pos:pos + length]
            pos += length
            yield field_num, wire_type, val
        elif wire_type == 5:
            val = buf[pos:pos + 4]
            pos += 4
            yield field_num, wire_type, val
        else:
            break


def _decode_packed_uint32(buf: bytes) -> list[int]:
    out = []
    pos = 0
    n = len(buf)
    while pos < n:
        v, pos = _read_varint(buf, pos)
        out.append(v)
    return out


def _zigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _decode_value(buf: bytes):
    for fnum, wtype, val in _iter_fields(buf):
        if fnum == 1 and wtype == 2:
            return val.decode("utf-8", errors="replace")
        if fnum == 4 and wtype == 0:
            return val
        if fnum == 5 and wtype == 0:
            return val
        if fnum == 6 and wtype == 0:
            return _zigzag(val)
    return None


def _decode_polygon_bbox(geom_ints: list[int]) -> tuple[int, int, int, int] | None:
    x = y = 0
    xs, ys = [], []
    i = 0
    n = len(geom_ints)
    while i < n:
        cmd_int = geom_ints[i]
        i += 1
        cmd = cmd_int & 0x07
        count = cmd_int >> 3
        if cmd in (1, 2):  # MoveTo / LineTo
            for _ in range(count):
                if i + 1 >= n:
                    break
                x += _zigzag(geom_ints[i])
                y += _zigzag(geom_ints[i + 1])
                i += 2
                xs.append(x)
                ys.append(y)
        elif cmd == 7:  # ClosePath
            pass
    if not xs:
        return None
    return min(xs), max(xs), min(ys), max(ys)


def decode_mvt_buildings(pbf_bytes: bytes, z: int, tx: int, ty: int) -> list[dict]:
    """Extract building polygons from the 'building' layer of a GSI MVT tile."""
    buildings = []
    n_tiles = 2 ** z

    def tile_xy_to_lonlat(px: float, py: float, extent: int) -> tuple[float, float]:
        lon = (tx + px / extent) / n_tiles * 360.0 - 180.0
        lat_rad = math.atan(math.sinh(math.pi * (1.0 - 2.0 * (ty + py / extent) / n_tiles)))
        return lon, math.degrees(lat_rad)

    for fnum, wtype, layer_buf in _iter_fields(pbf_bytes):
        if fnum != 3 or wtype != 2:
            continue
        name = ""
        extent = 4096
        keys = []
        values = []
        raw_features = []
        for lf, lw, lv in _iter_fields(layer_buf):
            if lf == 1 and lw == 2:
                name = lv.decode("utf-8", errors="replace")
            elif lf == 5 and lw == 0:
                extent = lv
            elif lf == 3 and lw == 2:
                keys.append(lv.decode("utf-8", errors="replace"))
            elif lf == 4 and lw == 2:
                values.append(_decode_value(lv))
            elif lf == 2 and lw == 2:
                raw_features.append(lv)
        if name != "building":
            continue

        for fbuf in raw_features:
            geom_type = 0
            tags = []
            geom = []
            for ff, fw, fv in _iter_fields(fbuf):
                if ff == 3 and fw == 0:
                    geom_type = fv
                elif ff == 2 and fw == 2:
                    tags = _decode_packed_uint32(fv)
                elif ff == 4 and fw == 2:
                    geom = _decode_packed_uint32(fv)
            if geom_type != 3:  # 3 = POLYGON
                continue
            bbox = _decode_polygon_bbox(geom)
            if bbox is None:
                continue
            props = {}
            for ti in range(0, len(tags) - 1, 2):
                k_idx, v_idx = tags[ti], tags[ti + 1]
                if k_idx < len(keys) and v_idx < len(values):
                    props[keys[k_idx]] = values[v_idx]

            min_px, max_px, min_py, max_py = bbox
            min_lon, max_lat = tile_xy_to_lonlat(min_px, min_py, extent)
            max_lon, min_lat = tile_xy_to_lonlat(max_px, max_py, extent)
            ft_code = int(props.get("ftCode", 3101) or 3101)

            # Map GSI ftCode to building type & typical Japanese suburban height (m)
            # 3101: 普通建物 (wooden/low-rise residential, ~6m)
            # 3102: 堅ろう建物 (RC/steel mid-rise commercial/school, ~12m)
            # 3103: 普通無壁舎 (~4m), 3104: 堅ろう無壁舎 (~9m)
            if ft_code == 3102:
                btype, height_m = "commercial", 12.0
            elif ft_code == 3104:
                btype, height_m = "commercial", 9.0
            elif ft_code == 3103:
                btype, height_m = "residential", 4.0
            else:
                btype, height_m = "residential", 6.0

            buildings.append({
                "min_lat": min_lat,
                "max_lat": max_lat,
                "min_lon": min_lon,
                "max_lon": max_lon,
                "height_m": height_m,
                "type": btype,
                "ft_code": ft_code,
            })
    return buildings


def lonlat_to_tile(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 2 ** z
    tx = int((lon + 180.0) / 360.0 * n)
    ty = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return tx, ty


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stations", required=True, help="Path to garbage_station.csv")
    parser.add_argument("--out", required=True, help="Output buildings CSV path")
    parser.add_argument("--radius", type=float, default=60.0,
                        help="Keep buildings within this radius (m) of any station")
    parser.add_argument("--zoom", type=int, default=16, help="GSI vector tile zoom level (default 16)")
    args = parser.parse_args()

    stations = []
    with open(args.stations, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            stations.append((float(r["緯度"]), float(r["経度"])))
    lat0 = sum(s[0] for s in stations) / len(stations)
    cos_lat0 = math.cos(math.radians(lat0))

    # Determine unique z=16 tiles covering all stations (plus 1-tile margin if near border)
    tiles = set()
    for lat, lon in stations:
        tx, ty = lonlat_to_tile(lon, lat, args.zoom)
        tiles.add((tx, ty))

    cache_dir = os.path.join("/tmp/gsi_tile_cache", "experimental_bvmap", str(args.zoom))
    os.makedirs(cache_dir, exist_ok=True)
    print(f"Fetching {len(tiles)} GSI vector tiles (z={args.zoom}) for {len(stations)} stations...")

    all_buildings = []
    for tx, ty in sorted(tiles):
        local_path = os.path.join(cache_dir, f"{tx}_{ty}.pbf")
        if not os.path.exists(local_path) or os.path.getsize(local_path) == 0:
            url = f"https://cyberjapandata.gsi.go.jp/xyz/experimental_bvmap/{args.zoom}/{tx}/{ty}.pbf"
            subprocess.run(
                ["curl", "-fsSL", "--max-time", "15", "-o", local_path, url],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
            with open(local_path, "rb") as f:
                pbf = f.read()
            all_buildings.extend(decode_mvt_buildings(pbf, args.zoom, tx, ty))

    print(f"Decoded {len(all_buildings)} raw building polygons from GSI tiles.")

    # Filter buildings within args.radius meters of at least one station & deduplicate tiny slivers
    kept = []
    seen_keys = set()
    r2 = args.radius ** 2
    for b in all_buildings:
        clat = 0.5 * (b["min_lat"] + b["max_lat"])
        clon = 0.5 * (b["min_lon"] + b["max_lon"])
        # Quick bounding check against stations
        near = False
        for slat, slon in stations:
            dy = (clat - slat) * 111320.0
            if abs(dy) > args.radius:
                continue
            dx = (clon - slon) * 111320.0 * cos_lat0
            if dx * dx + dy * dy <= r2:
                near = True
                break
        if not near:
            continue
        # Ensure non-degenerate footprint (>= 2m x 2m)
        w_m = (b["max_lon"] - b["min_lon"]) * 111320.0 * cos_lat0
        h_m = (b["max_lat"] - b["min_lat"]) * 111320.0
        if w_m < 2.0 or h_m < 2.0:
            continue
        key = (round(clat, 6), round(clon, 6))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        kept.append(b)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["min_lat", "max_lat", "min_lon", "max_lon", "height_m", "type"])
        for b in kept:
            w.writerow([
                f"{b['min_lat']:.7f}",
                f"{b['max_lat']:.7f}",
                f"{b['min_lon']:.7f}",
                f"{b['max_lon']:.7f}",
                f"{b['height_m']:.1f}",
                b["type"],
            ])

    counts = Counter(b["type"] for b in kept)
    print(f"Saved {len(kept)} near-station buildings (radius={args.radius}m) to {args.out}")
    print("Building types:", dict(counts))


if __name__ == "__main__":
    main()
