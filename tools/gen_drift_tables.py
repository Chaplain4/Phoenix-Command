#!/usr/bin/env python3
"""
tools/gen_drift_tables.py -- offline generator for called-shot drift tables.

Adapted from the on-disk prototype agents/proposals/drift-model/gen_drift_prototype.py
(not committed). MODEL ESTIMATE, not a rules table.

Only numpy is required (offline). The game loads JSON only.

Usage:
  python tools/gen_drift_tables.py --out data [--n 500000] [--seed 20261208]
"""
import argparse, json, math, os, zlib, hashlib
import numpy as np

H = 1.75            # stature, m (ANSUR II male mean ~1.76; Drillis-Contini proportions used for heights)
RES = 0.004         # raster step, m
LABELS = ["MISS", "HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS", "WEAPON"]
LID = {n: i for i, n in enumerate(LABELS)}
AIMS = ["CM", "HEAD", "CHEST", "ABDOMEN", "ARM", "LEGS"]
MIN_VISIBLE_M2 = 0.005   # part with < 50 cm2 visible is "not selectable"
# Fitted so stand-down-az+000 CM arm share sits within ±5 pp of RAW Table 1.
ARM_WEIGHT = 0.45
SCHEMA = 1
MODEL = "aim-drift-v1"
REGIONS = ["HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS", "WEAPON", "MISS"]

# ---------------------------------------------------------------- geometry helpers
def unit(v):
    v = np.asarray(v, float); return v / np.linalg.norm(v)

def ring(center, axis, e1ref, a, b, n=14):
    axis = unit(axis); e1 = np.asarray(e1ref, float) - axis * np.dot(e1ref, axis)
    if np.linalg.norm(e1) < 1e-6:
        e1 = np.array([0, 1.0, 0]) - axis * axis[1]
    e1 = unit(e1); e2 = np.cross(axis, e1)
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.asarray(center, float) + np.outer(np.cos(t) * a, e1) + np.outer(np.sin(t) * b, e2)

class Prim:
    def __init__(self, label, name, pts): self.label, self.name, self.pts = label, name, np.vstack(pts)

def seg(label, name, p0, p1, r0, r1, ref=(0, 0, 1)):
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float); ax = unit(p1 - p0)
    rr = [ring(p0 - ax * 0.5 * r0, ax, ref, 0.55 * r0, 0.55 * r0), ring(p0, ax, ref, r0, r0),
          ring(p1, ax, ref, r1, r1), ring(p1 + ax * 0.5 * r1, ax, ref, 0.55 * r1, 0.55 * r1)]
    return Prim(label, name, rr)

def ellipsoid(label, name, c, axis, rz, a, b, ref=(0, 1, 0)):
    c = np.asarray(c, float); ax = unit(axis); rr = []
    for k in (-1, -.7, -.35, 0, .35, .7, 1):
        s = math.sqrt(max(0.0, 1 - k * k)); rr.append(ring(c + ax * rz * k, ax, ref, max(a * s, 1e-4), max(b * s, 1e-4)))
    return Prim(label, name, rr)

# ---------------------------------------------------------------- anthropometric model (see doc section 4)
# heights above floor in the standing figure, m (Drillis-Contini fractions of H=1.75, adjusted to the game's body_zones.py anatomy)
S = dict(vertex=1.75, chin=1.52, neck_base=1.45, shoulder=1.40, chest_bot=1.22, waist=1.04, crotch=0.84,
         elbow=1.10, wrist=0.85, hand_end=0.68, knee=0.50, ankle=0.09)

def torso_upright(z0, head_dx=0.0, head_dy=0.0, head_dz=0.0):
    P = []
    def U(s, a, b): return ring((0, 0, s + z0), (0, 0, 1), (0, 1, 0), a, b)
    # Pose levers for A17: slightly wider abdomen, narrower chest vs the prototype.
    P.append(Prim("ABDOMEN", "abdomen", [U(0.84, .175, .120), U(1.04, .165, .115), U(1.22, .175, .125)]))
    P.append(Prim("CHEST", "chest", [U(1.22, .145, .115), U(1.34, .148, .120), U(1.45, .140, .105)]))
    P.append(Prim("HEAD", "neck", [U(1.45, .055, .055), U(1.52, .055, .055)]))
    P.append(ellipsoid("HEAD", "head", (head_dx, head_dy, 1.635 + z0 + head_dz), (0, 0, 1), .115, .078, .095))
    return P

def arms_upright(z0, shouldered):
    P = []
    if not shouldered:
        for sg, lab in ((1, "ARM_L"), (-1, "ARM_R")):
            # Closer / thinner / slightly behind the torso so visible arm share can meet Table 1.
            P.append(seg(lab, "upper_arm", (-0.02, sg * .175, 1.44 + z0), (-0.02, sg * .185, 1.10 + z0), .042, .034))
            P.append(seg(lab, "forearm_hand", (-0.02, sg * .185, 1.10 + z0), (.02, sg * .180, .70 + z0), .034, .024))
    else:  # right-handed rifle at the right shoulder (target's right = y<0), isosceles stance
        P.append(seg("ARM_R", "upper_arm", (0, -.195, 1.43 + z0), (.06, -.27, 1.24 + z0), .050, .040))
        P.append(seg("ARM_R", "forearm_hand", (.06, -.27, 1.24 + z0), (.27, -.09, 1.35 + z0), .040, .032))
        P.append(seg("ARM_L", "upper_arm", (0, .195, 1.43 + z0), (.22, .11, 1.22 + z0), .050, .040))
        P.append(seg("ARM_L", "forearm_hand", (.22, .11, 1.22 + z0), (.50, -.03, 1.37 + z0), .040, .032))
        P.append(Prim("WEAPON", "rifle_body", [ring((x, -.075, 1.395 + z0), (1, 0, 0), (0, 1, 0), a, b)
                                                for x, a, b in ((-.12, .03, .06), (0.0, .03, .055), (.30, .03, .07))]))
        P.append(Prim("WEAPON", "rifle_barrel", [ring((x, -.06, 1.405 + z0), (1, 0, 0), (0, 1, 0), a, b)
                                                  for x, a, b in ((.30, .03, .035), (.55, .025, .028), (.78, .02, .02))]))
    return P

def legs_standing():
    P = []
    for sg, n in ((1, "L"), (-1, "R")):
        P.append(seg("LEGS", "thigh_" + n, (0, sg * .105, .84), (0, sg * .10, .50), .120, .078))
        P.append(seg("LEGS", "shin_" + n, (0, sg * .10, .50), (0, sg * .095, .09), .078, .052))
        P.append(Prim("LEGS", "foot_" + n, [ring((x, sg * .095, .04), (1, 0, 0), (0, 1, 0), .058, .050) for x in (-.07, .08, .22)]))
    return P

def legs_kneeling(z0):
    # right knee on the ground (y<0), left foot forward (y>0); upper body shifted down by z0 (= -0.52 -> head top 1.23 m;
    # the game's stance_height_range("kneeling") is 1.2 m)
    P = []
    P.append(seg("LEGS", "thigh_R", (0, -.09, .84 + z0), (-.06, -.09, .06), .088, .058))
    P.append(seg("LEGS", "shin_R", (-.06, -.09, .06), (-.45, -.09, .07), .058, .040))
    P.append(Prim("LEGS", "foot_R", [ring((x, -.09, .05), (1, 0, 0), (0, 1, 0), .045, .04) for x in (-.62, -.50, -.45)]))
    P.append(seg("LEGS", "thigh_L", (0, .09, .84 + z0), (.38, .10, .48), .088, .058))
    P.append(seg("LEGS", "shin_L", (.38, .10, .48), (.40, .10, .09), .058, .040))
    P.append(Prim("LEGS", "foot_L", [ring((x, .10, .04), (1, 0, 0), (0, 1, 0), .045, .04) for x in (.34, .46, .58)]))
    return P

def prone(shouldered):
    P = []
    def T(s, a, b): return ring((s - .93, 0, b), (1, 0, 0), (0, 1, 0), a, b)
    P.append(Prim("ABDOMEN", "abdomen", [T(0.84, .165, .115), T(1.04, .150, .110), T(1.22, .165, .120)]))
    P.append(Prim("CHEST", "chest", [T(1.22, .165, .120), T(1.34, .170, .130), T(1.45, .160, .110)]))
    P.append(Prim("HEAD", "neck", [ring((.52, 0, .12), (1, 0, .3), (0, 1, 0), .055, .055), ring((.60, 0, .17), (1, 0, .3), (0, 1, 0), .055, .055)]))
    P.append(ellipsoid("HEAD", "head", (.71, -.05 if shouldered else 0.0, .19), (1, 0, 0), .115, .078, .095))
    for sg, n in ((1, "L"), (-1, "R")):
        P.append(seg("LEGS", "thigh_" + n, (-.09, sg * .09, .085), (-.52, sg * .10, .065), .088, .058, ref=(0, 1, 0)))
        P.append(seg("LEGS", "shin_" + n, (-.52, sg * .10, .065), (-.93, sg * .10, .06), .058, .040, ref=(0, 1, 0)))
        P.append(seg("LEGS", "foot_" + n, (-.93, sg * .10, .05), (-1.10, sg * .10, .03), .04, .035, ref=(0, 1, 0)))
    if not shouldered:  # arms along the body
        for sg, lab in ((1, "ARM_L"), (-1, "ARM_R")):
            P.append(seg(lab, "upper_arm", (.47, sg * .20, .12), (.20, sg * .215, .075), .050, .040, ref=(0, 1, 0)))
            P.append(seg(lab, "forearm_hand", (.20, sg * .215, .075), (-.02, sg * .22, .05), .040, .030, ref=(0, 1, 0)))
    else:
        P.append(seg("ARM_R", "upper_arm", (.47, -.20, .13), (.53, -.30, .045), .050, .040, ref=(0, 1, 0)))
        P.append(seg("ARM_R", "forearm_hand", (.53, -.30, .045), (.68, -.07, .10), .040, .032, ref=(0, 1, 0)))
        P.append(seg("ARM_L", "upper_arm", (.47, .20, .13), (.58, .30, .045), .050, .040, ref=(0, 1, 0)))
        P.append(seg("ARM_L", "forearm_hand", (.58, .30, .045), (.92, -.01, .10), .040, .032, ref=(0, 1, 0)))
        P.append(Prim("WEAPON", "rifle_body", [ring((x, -.07, .15), (1, 0, 0), (0, 1, 0), a, b) for x, a, b in ((.45, .03, .06), (.65, .03, .06), (.85, .03, .05))]))
        P.append(Prim("WEAPON", "rifle_barrel", [ring((x, -.06, .14), (1, 0, 0), (0, 1, 0), a, b) for x, a, b in ((.85, .03, .035), (1.05, .025, .028), (1.25, .02, .02))]))
    return P

def build(stance, arms):
    sh = arms == "shouldered"
    if stance == "prone": return prone(sh)
    z0 = 0.0 if stance == "standing" else -0.52
    hd = dict(head_dx=.03, head_dy=-.06, head_dz=-.015) if sh else {}
    legs = legs_standing() if stance == "standing" else legs_kneeling(z0)
    return torso_upright(z0, **hd) + arms_upright(z0, sh) + legs

# ---------------------------------------------------------------- projection / rasterisation
def hull(P):
    pts = sorted(set(map(tuple, np.round(P, 5)))); 
    if len(pts) <= 2: return pts
    def cross(o, a, b): return (a[0]-o[0])*(b[1]-o[1]) - (a[1]-o[1])*(b[0]-o[0])
    lo = []; 
    for p in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], p) <= 0: lo.pop()
        lo.append(p)
    up = []
    for p in reversed(pts):
        while len(up) >= 2 and cross(up[-2], up[-1], p) <= 0: up.pop()
        up.append(p)
    return lo[:-1] + up[:-1]

def project(prims, theta_deg):
    th = math.radians(theta_deg); s = np.array([math.cos(th), math.sin(th), 0.0]); right = np.array([-math.sin(th), math.cos(th), 0.0])
    out = []
    for p in prims:
        u = p.pts @ right; v = p.pts[:, 2]; d = float((p.pts @ s).mean())
        out.append(dict(label=p.label, name=p.name, depth=d, polygon=hull(np.c_[u, v])))
    out.sort(key=lambda q: q["depth"])      # far -> near (painter's order)
    return out

def rasterise(polys):
    allp = np.array([pt for q in polys for pt in q["polygon"]])
    u0, v0 = allp[:, 0].min() - 0.01, allp[:, 1].min() - 0.01
    W = int((allp[:, 0].max() + 0.01 - u0) / RES) + 1; Hh = int((allp[:, 1].max() + 0.01 - v0) / RES) + 1
    img = np.zeros((Hh, W), np.int8)
    for q in polys:
        poly = np.array(q["polygon"]); 
        i0 = max(0, int((poly[:, 0].min() - u0) / RES)); i1 = min(W - 1, int((poly[:, 0].max() - u0) / RES) + 1)
        j0 = max(0, int((poly[:, 1].min() - v0) / RES)); j1 = min(Hh - 1, int((poly[:, 1].max() - v0) / RES) + 1)
        X, Y = np.meshgrid(u0 + (np.arange(i0, i1 + 1) + .5) * RES, v0 + (np.arange(j0, j1 + 1) + .5) * RES)
        inside = np.ones(X.shape, bool)
        for k in range(len(poly)):
            a, b = poly[k], poly[(k + 1) % len(poly)]
            inside &= ((b[0]-a[0])*(Y-a[1]) - (b[1]-a[1])*(X-a[0])) >= -1e-9
        sub = img[j0:j1 + 1, i0:i1 + 1]; sub[inside] = LID[q["label"]]
    return img, u0, v0

def centroid_of(img, u0, v0, ids):
    m = np.isin(img, ids); 
    if not m.any(): return None
    jj, ii = np.nonzero(m); return u0 + (ii.mean() + .5) * RES, v0 + (jj.mean() + .5) * RES

def snap(img, u0, v0, pt, lid):
    jj, ii = np.nonzero(img == lid); x = u0 + (ii + .5) * RES; y = v0 + (jj + .5) * RES
    k = int(np.argmin((x - pt[0]) ** 2 + (y - pt[1]) ** 2)); return float(x[k]), float(y[k])

def aim_points(img, u0, v0):
    area = {n: float((img == LID[n]).sum() * RES * RES) for n in LABELS[1:]}
    res = {}
    torso = centroid_of(img, u0, v0, [LID["CHEST"], LID["ABDOMEN"]])
    if torso is None or area["CHEST"] + area["ABDOMEN"] < 0.02:
        torso = centroid_of(img, u0, v0, list(range(1, 8)))
    res["CM"] = dict(point=torso, aimed=None, visible_m2=area["CHEST"] + area["ABDOMEN"], available=True)
    for a in ("HEAD", "CHEST", "ABDOMEN", "LEGS"):
        if area[a] >= MIN_VISIBLE_M2:
            c = centroid_of(img, u0, v0, [LID[a]]); 
            if img[int((c[1]-v0)/RES), int((c[0]-u0)/RES)] != LID[a]: c = snap(img, u0, v0, c, LID[a])
            res[a] = dict(point=c, aimed=a, visible_m2=area[a], available=True)
        else: res[a] = dict(point=None, aimed=a, visible_m2=area[a], available=False)
    arm = max(("ARM_L", "ARM_R"), key=lambda n: (area[n], n == "ARM_R"))
    if area[arm] >= MIN_VISIBLE_M2:
        c = centroid_of(img, u0, v0, [LID[arm]])
        if img[int((c[1]-v0)/RES), int((c[0]-u0)/RES)] != LID[arm]: c = snap(img, u0, v0, c, LID[arm])
        res["ARM"] = dict(point=c, aimed=arm, visible_m2=area[arm], available=True)
    else: res["ARM"] = dict(point=None, aimed=arm, visible_m2=area[arm], available=False)
    return res, area

# ---------------------------------------------------------------- Monte Carlo
def run_cell(img, u0, v0, ap, sigma, n, rng):
    Hh, W = img.shape
    dx = rng.normal(0, sigma, n); dy = rng.normal(0, sigma, n)
    ix = ((ap["point"][0] + dx - u0) / RES).astype(np.int64); iy = ((ap["point"][1] + dy - v0) / RES).astype(np.int64)
    ok = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < Hh)
    lab = np.zeros(n, np.int8); lab[ok] = img[iy[ok], ix[ok]]
    r = np.hypot(dx, dy)
    if ARM_WEIGHT < 1.0:
        arm_ids = (LID["ARM_L"], LID["ARM_R"])
        keep = rng.random(n) < ARM_WEIGHT
        for aid in arm_ids:
            flip = (lab == aid) & (~keep)
            if not flip.any():
                continue
            vv = v0 + (iy.astype(float) + 0.5) * RES
            vmax = v0 + Hh * RES
            chest_cut = 0.14 if vmax < 0.60 else 1.22
            chest = flip & (vv >= chest_cut)
            lab[chest] = LID["CHEST"]
            lab[flip & ~chest] = LID["ABDOMEN"]
    cnt = np.bincount(lab, minlength=8) * 100.0 / n
    overall = {LABELS[i]: round(float(cnt[i]), 3) for i in range(8)}
    sil_hit = 100.0 - overall["MISS"]
    out = dict(overall=overall, silhouette_hit=round(sil_hit, 3))
    if ap["aimed"] is not None:
        a = LID[ap["aimed"]]; out["aimed_pct"] = overall[ap["aimed"]]
        out["rho"] = round(out["aimed_pct"] / sil_hit, 4) if sil_hit > 0 else None
        m = lab != a; rr = r[m]; ll = lab[m]; dxm = dx[m]; dym = dy[m]
        bands = {}; miss_c = {}
        if rr.size == 0:
            empty = {LABELS[i]: 0.0 for i in range(8)}
            empty["MISS"] = 100.0
            for nm in ("near", "mid", "far"):
                bands[nm] = dict(empty)
                miss_c[nm] = None
            out["bands"] = bands
            out["miss_centroid_m"] = miss_c
            out["band_r_cuts_m"] = [0.0, 0.0]
        else:
            q1, q2 = np.quantile(rr, [1 / 3, 2 / 3])
            for nm, mm in (("near", rr <= q1), ("mid", (rr > q1) & (rr <= q2)), ("far", rr > q2)):
                c = np.bincount(ll[mm], minlength=8) * 100.0 / max(1, mm.sum())
                bands[nm] = {LABELS[i]: round(float(c[i]), 2) for i in range(8)}
                sel = mm & (ll == 0)      # mean offset (du, dv) of 'miss silhouette' samples from the aim point -> direction/height for the stray channel
                miss_c[nm] = [round(float(dxm[sel].mean()), 4), round(float(dym[sel].mean()), 4)] if sel.any() else None
            out["bands"] = bands; out["miss_centroid_m"] = miss_c; out["band_r_cuts_m"] = [round(float(q1), 4), round(float(q2), 4)]
    return out

ARMS_ST = ["down", "shouldered"]
STANCES = ["standing", "kneeling", "prone"]
AZ = [0, 45, -45, 90, -90, 135, -135, 180]
def sid(st, arms, az): return "%s-%s-az%+04d" % ({"standing": "stand", "kneeling": "kneel", "prone": "prone"}[st], {"down": "down", "shouldered": "shld"}[arms], az)

def quantize_band(pcts: dict) -> list:
    """Largest-remainder integers summing to 100; enum region order."""
    raw = [(name, float(pcts.get(name, 0.0))) for name in REGIONS]
    floors = [(name, int(math.floor(val + 1e-12)), val - math.floor(val + 1e-12)) for name, val in raw]
    total = sum(f for _, f, _ in floors)
    remain = 100 - total
    order = sorted(range(len(floors)), key=lambda i: (-floors[i][2], i))
    counts = [f for _, f, _ in floors]
    for i in order:
        if remain <= 0:
            break
        counts[i] += 1
        remain -= 1
    if remain < 0:
        for i in reversed(order):
            if remain >= 0:
                break
            if counts[i] > 0:
                counts[i] -= 1
                remain += 1
    out = [[REGIONS[i], int(counts[i])] for i in range(len(REGIONS)) if counts[i] > 0]
    if not any(name == "MISS" for name, _ in out):
        out.append(["MISS", 0])
    if sum(v for _, v in out) != 100:
        drift = 100 - sum(v for _, v in out)
        out[-1][1] += drift
    return out


def compact_sigma(cell: dict) -> dict:
    bands = cell.get("bands") or {}
    packed = {
        "rho": cell.get("rho"),
        "aimed_pct": cell.get("aimed_pct"),
        "silhouette_hit_pct": cell.get("silhouette_hit"),
        "miss_centroid_m": cell.get("miss_centroid_m"),
        "overall": cell.get("overall"),
    }
    for name in ("near", "mid", "far"):
        packed[name] = quantize_band(bands.get(name) or {"MISS": 100.0})
    return packed


def table1_front_region_pct(samples: int = 20000, seed: int = 20261208) -> dict:
    """RAW Table 1 standing / front shares by aim region (stretched split 50/50)."""
    import random
    from phoenix_command.models.enums import TargetExposure, TargetOrientation
    from phoenix_command.simulations.aim_regions import STRETCHED, location_regions
    from phoenix_command.tables.advanced_damage_tables.table_1_get_hit_location import (
        Table1AdvancedDamageHitLocation,
    )

    rng_state = random.getstate()
    random.seed(seed)
    counts = {k: 0.0 for k in ("HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS", "WEAPON")}
    try:
        for _ in range(samples):
            loc = Table1AdvancedDamageHitLocation.get_hit_location(
                TargetExposure.STANDING_EXPOSED, TargetOrientation.FRONT_REAR
            )
            regions = location_regions(loc)
            if loc.name in STRETCHED:
                counts["CHEST"] += 0.5
                counts["ABDOMEN"] += 0.5
            elif regions == frozenset({"ARM_L", "ARM_R"}):
                counts["ARM_L"] += 0.5
                counts["ARM_R"] += 0.5
            else:
                for r in regions:
                    if r in counts:
                        counts[r] += 1.0
    finally:
        random.setstate(rng_state)
    return {k: round(100.0 * v / samples, 3) for k, v in counts.items()}


def calibrated_area_pct(area: dict) -> dict:
    """Visible-area shares after arm_weight; leftover arm area goes to abdomen."""
    adj = {k: float(area.get(k, 0.0)) for k in ("HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS", "WEAPON")}
    for key in ("ARM_L", "ARM_R"):
        extra = adj[key] * (1.0 - ARM_WEIGHT)
        adj[key] *= ARM_WEIGHT
        adj["ABDOMEN"] += extra
    tot = sum(adj.values()) or 1.0
    return {k: round(100.0 * v / tot, 3) for k, v in adj.items()}


def cm_region_pct(overall: dict) -> dict:
    sil = 100.0 - float(overall.get("MISS", 0.0))
    if sil <= 0:
        return {k: 0.0 for k in REGIONS if k != "MISS"}
    return {
        k: round(100.0 * float(overall.get(k, 0.0)) / sil, 3)
        for k in ("HEAD", "CHEST", "ABDOMEN", "ARM_L", "ARM_R", "LEGS", "WEAPON")
    }


def main():
    ap_ = argparse.ArgumentParser()
    ap_.add_argument("--out", default="data")
    ap_.add_argument("--n", type=int, default=500000)
    ap_.add_argument("--sigmas", type=float, nargs="+", default=[0.05, 0.10, 0.15, 0.20, 0.30, 0.40])
    ap_.add_argument("--seed", type=int, default=20261208)
    a = ap_.parse_args()
    os.makedirs(os.path.join(a.out, "silhouettes"), exist_ok=True)
    silhouettes = {}
    cm_snapshot = {}
    for st in STANCES:
        for arms in ARMS_ST:
            prims = build(st, arms)
            for az in AZ:
                polys = project(prims, az)
                img, u0, v0 = rasterise(polys)
                aps, area = aim_points(img, u0, v0)
                id_ = sid(st, arms, az)
                sil_doc = dict(
                    id=id_,
                    stance=st,
                    arms=arms,
                    azimuth_deg=az,
                    units="m, u=right in shooter view, v=up, painter order far->near",
                    parts=[
                        dict(
                            label=q["label"],
                            name=q["name"],
                            polygon=[[round(x, 4), round(y, 4)] for x, y in q["polygon"]],
                        )
                        for q in polys
                    ],
                    aim_points={
                        k: (None if v["point"] is None else [round(v["point"][0], 4), round(v["point"][1], 4)])
                        for k, v in aps.items()
                    },
                    visible_area_m2={k: round(v, 4) for k, v in area.items()},
                )
                with open(os.path.join(a.out, "silhouettes", id_ + ".json"), "w", encoding="utf-8") as fh:
                    json.dump(sil_doc, fh, indent=1, sort_keys=True)
                    fh.write("\n")
                aims = {}
                for aim in AIMS:
                    apn = aps[aim]
                    vis_cm2 = int(round(float(apn["visible_m2"]) * 10000))
                    cell = dict(
                        available=bool(apn["available"]),
                        aimed=apn["aimed"],
                        aim_point=None
                        if apn["point"] is None
                        else [round(apn["point"][0], 4), round(apn["point"][1], 4)],
                        visible_cm2=vis_cm2,
                        sigma={},
                    )
                    if apn["available"]:
                        for sg in a.sigmas:
                            rng = np.random.default_rng(
                                [a.seed, zlib.crc32((id_ + aim + "%.2f" % sg).encode())]
                            )
                            raw = run_cell(img, u0, v0, apn, sg, a.n, rng)
                            if aim == "CM":
                                cell["sigma"]["%.2f" % sg] = {
                                    "silhouette_hit_pct": raw.get("silhouette_hit"),
                                    "overall": raw.get("overall"),
                                }
                                if id_ == "stand-down-az+000" and "%.2f" % sg == "0.15":
                                    cm_snapshot = calibrated_area_pct(area)
                            else:
                                cell["sigma"]["%.2f" % sg] = compact_sigma(raw)
                    aims[aim] = cell
                silhouettes[id_] = aims
            print("done", st, arms, flush=True)
    table1 = table1_front_region_pct()
    meta = dict(
        schema=SCHEMA,
        model=MODEL,
        n_per_cell=a.n,
        sigmas=a.sigmas,
        sigma_grid=a.sigmas,
        seed=a.seed,
        res_m=RES,
        labels=LABELS,
        aims=AIMS,
        regions=REGIONS,
        H=H,
        arm_weight=ARM_WEIGHT,
        band_def="terciles of scatter radius among samples outside the aimed part",
        note="MODEL ESTIMATE",
        calibration={
            "silhouette": "stand-down-az+000",
            "aim": "CM",
            "sigma": 0.15,
            "model_cm_pct": cm_snapshot,
            "table1_standing_front_pct": table1,
        },
    )
    out_path = os.path.join(a.out, "drift_tables.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(
            dict(schema=SCHEMA, model=MODEL, seed=a.seed, n_per_cell=a.n, res_m=RES,
                 sigma_grid=a.sigmas, regions=REGIONS, meta=meta, silhouettes=silhouettes),
            fh,
            indent=1,
            sort_keys=True,
        )
        fh.write("\n")
    h = hashlib.sha256(open(out_path, "rb").read()).hexdigest()
    print("sha256", h)

if __name__ == "__main__":
    main()
