"""
Граф путей депо по выгрузке OpenStreetMap: участки между стрелками, стрелки, ворота.

Запуск (из этой папки):  python3 build_graph.py
Читает osm/пути_парк8.json и парк8.json, пишет граф.json.

Участок - кусок пути от стрелки (или тупика) до стрелки. Стоянкой считается
почти прямой участок длиннее 60 м; остальные - соединения (горловины, кольца),
по ним только ездят. Это наше правило, депо его не подтверждало.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARK_MIN_STRAIGHT = 60      # м: короче - не стоянка
PARK_MIN_SHARE = 0.8        # доля прямого куска: кривые участки - кольца и съезды
STRAIGHT_TOLERANCE = 4      # градусов: насколько может гулять курс на «прямом» куске


def build(osm: dict, depot: dict, known: dict) -> dict:
    """known - {имя пути: точки линии} из геометрия.json, чтобы сохранить имена 14 путей."""
    nodes = {e["id"]: e for e in osm["elements"] if e["type"] == "node"}
    ways = [e for e in osm["elements"] if e["type"] == "way" and e.get("tags", {}).get("railway") == "tram"]
    yard = [w for w in ways if w["tags"].get("service")]
    main_nodes = {n for w in ways if not w["tags"].get("service") for n in w["nodes"]}

    # Та же проекция, что в геометрия.json: метры от северо-западного угла депо.
    yard_nodes = {n for w in yard for n in w["nodes"]}
    lat0 = max(nodes[n]["lat"] for n in yard_nodes)
    lon0 = min(nodes[n]["lon"] for n in yard_nodes)
    k = math.cos(math.radians(59.857))

    def xy(n):
        return [round((nodes[n]["lon"] - lon0) * 111320 * k, 1), round((lat0 - nodes[n]["lat"]) * 111320, 1)]

    edges = defaultdict(list)           # узел -> [(сосед, линия OSM)]
    for w in yard:
        for a, b in zip(w["nodes"], w["nodes"][1:]):
            edges[a].append((b, w))
            edges[b].append((a, w))
    junction = {n for n in edges if len(edges[n]) != 2 or n in main_nodes}

    seen, chains = set(), []
    for start in sorted(junction):
        for first, way in edges[start]:
            if (start, first) in seen:
                continue
            path, used = [start, first], [way]
            seen.update({(start, first), (first, start)})
            while path[-1] not in junction:
                here, before = path[-1], path[-2]
                nxt, w = next((n, w) for n, w in edges[here] if n != before)
                seen.update({(here, nxt), (nxt, here)})
                path.append(nxt)
                used.append(w)
            chains.append((path, used))

    def dist(a, b):
        return math.dist(xy(a), xy(b))

    def straight(path):
        best = run = 0.0
        ref = None
        for a, b in zip(path, path[1:]):
            pa, pb = xy(a), xy(b)
            head = math.degrees(math.atan2(pb[1] - pa[1], pb[0] - pa[0]))
            if ref is None or abs((head - ref + 180) % 360 - 180) > STRAIGHT_TOLERANCE:
                ref, run = head, 0.0
            run += math.dist(pa, pb)
            best = max(best, run)
        return best

    out = []
    for path, used in chains:
        length = sum(dist(a, b) for a, b in zip(path, path[1:]))
        flow = set()
        for (a, b), w in zip(zip(path, path[1:]), used):
            if w["tags"].get("oneway") == "yes":
                i = w["nodes"].index(a)
                flow.add("AB" if i + 1 < len(w["nodes"]) and w["nodes"][i + 1] == b else "BA")
        s = straight(path)
        out.append({
            "name": None,
            "a": path[0], "b": path[-1],
            "length_m": round(length, 1),
            "straight_m": round(s, 1),
            "parking": s >= PARK_MIN_STRAIGHT and s / length >= PARK_MIN_SHARE,
            "flow": flow.pop() if len(flow) == 1 else None,     # куда ведёт разметка «одностороннее»
            "covered": any(w["tags"].get("covered") == "yes" for w in used),
            "points": [xy(n) for n in path],
            "osm_nodes": path,
        })

    # Пары путей в здании начинаются и кончаются на одних стрелках, поэтому имя
    # берём по самой линии: у какого участка середина ближе всего к середине пути.
    def middle(points):
        return (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
    for name, points in known.items():
        best = min(out, key=lambda c: math.dist(middle(c["points"]), middle(points))
                   + abs(c["length_m"] - sum(math.dist(p, q) for p, q in zip(points, points[1:]))))
        if best["name"]:
            raise ValueError(f"путь {name} совпал с уже названным {best['name']}")
        best["name"] = name

    # Имена: 14 путей из парк8.json сохраняют свои, остальные стоянки - П1, П2... с запада на восток.
    extra = sorted((c for c in out if c["parking"] and not c["name"]),
                   key=lambda c: (sum(p[0] for p in c["points"]) / len(c["points"])))
    for number, chain in enumerate(extra, 1):
        chain["name"] = f"П{number}"
    for number, chain in enumerate(c for c in out if not c["name"]):
        chain["name"] = f"с{number}"            # соединения: стрелочные съезды и кольца
    for c in out:
        if c["name"] in known:
            c["parking"] = True

    gates = sorted(n for n in junction if n in main_nodes)
    return {
        "source": "OpenStreetMap, © участники OpenStreetMap (ODbL), выгрузка 28.11.2026",
        "rule": f"стоянка - участок с прямым куском не короче {PARK_MIN_STRAIGHT} м и не меньше "
                f"{int(PARK_MIN_SHARE * 100)}% длины; остальное - соединения",
        "gates": gates,
        "chains": out,
    }


def main() -> None:
    osm = json.loads((HERE / "osm" / "пути_парк8.json").read_text(encoding="utf-8"))
    depot = json.loads((HERE / "парк8.json").read_text(encoding="utf-8"))
    known = json.loads((HERE / "геометрия.json").read_text(encoding="utf-8"))["tracks"]
    graph = build(osm, depot, known)
    (HERE / "граф.json").write_text(json.dumps(graph, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    parking = [c for c in graph["chains"] if c["parking"]]
    print(f"участков {len(graph['chains'])}, стоянок {len(parking)}, ворота {graph['gates']}")
    for c in sorted(parking, key=lambda c: c["name"]):
        print(f"  {c['name']:>3}: {c['length_m']:6.1f} м, прямо {c['straight_m']:6.1f}, разметка {c['flow']}, "
              f"крыша {int(c['covered'])}")


if __name__ == "__main__":
    main()
