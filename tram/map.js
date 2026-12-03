/* Схема депо: пути, стрелки и вагоны. Клики по путям и вагонам, приближение и сдвиг. */
"use strict";
window.DepotMap = function (svg, source, handlers) {
  const trackSpacing = 1.28;
  const travelSpeed = 200; // единиц схемы в секунду
  // Часы анимации перемещений: на паузе стоят, после паузы идут дальше с того же места.
  let clockShift = 0, pausedAt = null;
  const clock = () => (pausedAt ?? performance.now()) - clockShift;
  const project = ([x, y]) => [x, y * trackSpacing];
  const projectLine = points => points.map(project);
  // Два участка городской линии из выгрузки OSM, примыкающие к выезду парка № 8.
  const outboundTracks = [
    [[36.5, 55.9], [-21.1, 16.1], [-81.1, -24]],
    [[5.8, 26.1], [-20.1, 7.2], [-136.6, -76.8]],
  ].map(projectLine);
  const outboundPoints = outboundTracks.flat();
  const depotLeft = Math.min(source.bounds.x, ...outboundPoints.map(([x]) => x - 15));
  const depotTop = Math.min(source.bounds.y * trackSpacing, ...outboundPoints.map(([, y]) => y - 15));
  const geo = {
    ...source,
    tracks: Object.fromEntries(Object.entries(source.tracks).map(([id, points]) => [id, projectLine(points)])),
    background: source.background.map(projectLine),
    gate: project(source.gate),
    bounds: {x: depotLeft, y: depotTop,
      w: source.bounds.x + source.bounds.w - depotLeft, h: (source.bounds.y + source.bounds.h) * trackSpacing - depotTop},
  };
  let highlighted = {};
  const NS = "http://www.w3.org/2000/svg";
  let state = null, marks = {}, box = null, preset = "depot", drag = null, dragged = false;
  let zoomMotion = null, finishMotion = null, gateIcon = null;
  let gestureRedraw = null, safariScale = null;
  const wagonMotion = new Map(), wagonGroups = new Map(), queueTags = new Map();
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  const add = (parent, tag, cls, attrs) => {
    const node = document.createElementNS(NS, tag);
    if (cls) node.setAttribute("class", cls);
    for (const [k, v] of Object.entries(attrs || {})) node.setAttribute(k, v);
    parent.append(node);
    return node;
  };
  const path = points => points.map(p => p.join(",")).join(" ");
  const line = (parent, points, cls) => add(parent, "polyline", cls, {points: path(points)});
  const dist = (a, b) => Math.hypot(b[0] - a[0], b[1] - a[1]);
  const total = points => points.slice(1).reduce((s, p, i) => s + dist(points[i], p), 0);

  // Точки пути от выездного конца: так же записаны и вагоны.
  const fromExit = id => geo.exit_end[id] === "end" ? geo.tracks[id].slice().reverse() : geo.tracks[id];

  /* Кусок ломаной между расстояниями a и b от начала. */
  function slice(points, a, b) {
    const out = [];
    let passed = 0;
    for (let i = 1; i < points.length; i++) {
      const p = points[i - 1], q = points[i], len = dist(p, q);
      if (!len) continue;
      const at = d => [p[0] + (q[0] - p[0]) * (d - passed) / len, p[1] + (q[1] - p[1]) * (d - passed) / len];
      if (!out.length && a <= passed + len) out.push(at(Math.max(a, passed)));
      if (out.length) {
        out.push(at(Math.min(b, passed + len)));
        if (b <= passed + len) break;
      }
      passed += len;
    }
    return out;
  }

  const bounds = points => {
    const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
    return {x: Math.min(...xs), y: Math.min(...ys), w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys)};
  };
  const pad = (b, m) => ({x: b.x - m, y: b.y - m, w: b.w + 2 * m, h: b.h + 2 * m});
  // Стоянки Ю и Зд и пути, где сейчас стоят вагоны.
  const parked = () => Object.entries(geo.tracks)
    .filter(([id]) => /^[ЮЗ]/.test(id) || (state && state.tracks.some(t => t.id === id && t.wagons.length)))
    .flatMap(([, p]) => p);
  const PRESETS = {
    // Основные пути с вагонами и манёвр текущего шага.
    tracks: () => pad(bounds(parked().concat((marks.trail || []).flat().map(project))), 20),
    depot: () => ({...geo.bounds}),
  };

  const overview = () => fit(geo.bounds, handlers.rightInset());
  const home = () => fit(pad(bounds(parked()), 12), handlers.rightInset()).w;
  const widest = () => overview().w * 5;
  const narrowest = () => home() / 16;

  function clamp(b) {
    const a = geo.bounds;
    const visibleWidth = b.w * (1 - handlers.rightInset() / (svg.clientWidth || 800));
    const bound = (start, size, pos, span) => Math.min(Math.max(pos, start - span * .9), start + size - span * .1);
    return {...b, x: bound(a.x, a.w, b.x, visibleWidth), y: bound(a.y, a.h, b.y, b.h)};
  }

  /* Подгоняем схему под видимую часть карты, затем добавляем область под меню. */
  function fit(b, inset = 0) {
    const width = svg.clientWidth || 800;
    const visible = width - inset;
    const ratio = visible / (svg.clientHeight || 500);
    const out = {...b};
    if (out.w / out.h < ratio) { const w = out.h * ratio; out.x -= (w - out.w) / 2; out.w = w; }
    else { const h = out.w / ratio; out.y -= (h - out.h) / 2; out.h = h; }
    out.w *= width / visible;
    return out;
  }

  const fitPreset = name => fit(PRESETS[name](), handlers.rightInset());

  function updateViewBox() {
    svg.setAttribute("viewBox", `${box.x} ${box.y} ${box.w} ${box.h}`);
    const scale = svg.clientWidth / box.w;
    if (!scale) return;
    gateIcon?.setAttribute("transform", `scale(${1 / scale})`);
    for (const tag of queueTags.values()) tag.firstElementChild.setAttribute("transform", `scale(${1 / scale})`);
    handlers.positionExit((geo.gate[0] - box.x) * scale, (geo.gate[1] - box.y) * scale);
  }

  function wagonPlacements(track, wagons = track.wagons) {
    const points = fromExit(track.id), length = total(points);
    const scale = length / total(source.tracks[track.id]);
    // Вместимость уже исключает зоны стрелок с обеих сторон пути.
    const clearance = Math.max(0, (length - track.capacity_m * scale) / 2);
    const parkingEnd = length - clearance;
    let offset = clearance;
    return wagons.map(wagon => {
      const start = offset + 0.5;
      const end = Math.min(parkingEnd, offset + wagon.length_m * scale - 0.5);
      const piece = end > start ? slice(points, start, end) : [];
      offset += (wagon.length_m + state.gap_m) * scale;
      const span = total(piece), center = start + span / 2;
      return {wagon, points, piece, span, center};
    });
  }

  function heading(from, to) {
    return Math.atan2(to[1] - from[1], to[0] - from[0]) * 180 / Math.PI;
  }

  function wagonPose(piece, span) {
    return {point: slice(piece, span / 2, span / 2)[0], angle: heading(piece[0], piece.at(-1))};
  }

  function positionWagon(group, point, angle) {
    group.setAttribute("transform", `translate(${point[0]} ${point[1]}) rotate(${angle})`);
    const label = group.querySelector(".m-car-text");
    const turn = ((angle + 180) % 360 + 360) % 360 - 180;
    if (label) label.setAttribute("transform", Math.abs(turn) > 90 ? `rotate(180 ${label.getAttribute("x")} 0)` : "");
  }

  function drawQueueTag(layer, id, label, side, scale) {
    const group = wagonGroups.get(id);
    if (!group) return;
    const cls = side === -1 ? "next" : "waiting";
    group.classList.add(cls);
    const anchor = add(layer, "g", "m-queue-tag " + cls);
    const badge = add(anchor, "g", "", {transform: `scale(${scale})`});
    const y = side === -1 ? -37 : 16;
    add(badge, "path", "", {d: `M0 ${side * 6} V${side * 16}`});
    add(badge, "rect", "", {x: -37, y, width: 74, height: 21, rx: 7});
    add(badge, "text", "", {x: 0, y: y + 14}).textContent = label;
    const {e: x, f: yMap} = group.transform.baseVal.getItem(0).matrix;
    anchor.setAttribute("transform", `translate(${x} ${yMap})`);
    queueTags.set(id, anchor);
  }

  function drawWagonBody(group, span) {
    const body = {x: -span / 2, y: -2.5, width: span, height: 5, rx: 1.3};
    add(group, "rect", "m-car-halo", body);
    add(group, "rect", "m-car-edge", body);
    add(group, "rect", "m-car-body", body);
  }

  function draw() {
    if (!state || !box) return;
    clearTimeout(gestureRedraw);
    svg.textContent = "";
    wagonGroups.clear();
    queueTags.clear();
    gateIcon = null;
    updateViewBox();
    const unit = box.w / (svg.clientWidth || 800);       // метров в одном пикселе экрана
    const ground = add(svg, "g");

    geo.background.forEach(p => line(ground, p, "m-bg"));
    outboundTracks.forEach(points => line(ground, points, "m-outbound"));

    const rails = add(svg, "g"), arrows = add(svg, "g", "m-directions"), trail = add(svg, "g");
    const gate = add(svg, "g", "m-gate-marker", {transform: `translate(${geo.gate.join(" ")})`, role: "button", tabindex: 0,
      "aria-label": "Ворота депо: выезд и заезд. Счётчик выездов", "aria-controls": "exitMonitor",
      "aria-expanded": String(handlers.exitVisible()), "data-exit-marker": ""});
    gateIcon = add(gate, "g", "", {transform: `scale(${unit})`});
    add(gateIcon, "title").textContent = "Выезд и заезд депо";
    add(gateIcon, "text", "m-gate-label", {x: 0, y: -25}).textContent = "Выезд и заезд";
    add(gateIcon, "rect", "", {x: -17, y: -17, width: 34, height: 34, rx: 9});
    // Иконка «gate» из Material Symbols (сетка 960, outlined).
    add(gateIcon, "path", "", {transform: "scale(0.0229) translate(-480 480)",
      d: "M80-280v-400h60v400H80Zm120 80v-410q0-63 44-106.5T350-760h260q63 0 106.5 43.5T760-610v410H200Zm620-80v-400h60v400h-60ZM480-480ZM260-260h190v-190h-80v-60h80v-190H350q-37 0-63.5 26T260-610v350Zm250 0h190v-350q0-38-26-64t-64-26H510v190h80v60h-80v190Z"});
    const cars = add(svg, "g"), tags = add(svg, "g");
    // Путь, которым едет вагон на текущем шаге перестановки.
    (marks.trail || []).forEach(p => line(trail, projectLine(p), "m-trail"));
    for (const track of state.tracks) {
      const points = fromExit(track.id), length = total(points);
      const hot = marks.hot === track.id, chosen = marks.track === track.id;
      const rail = line(rails, points, "m-track" + (hot ? " hot" : "") + (chosen ? " chosen" : ""));
      rail.dataset.trackVisual = track.id;

      // Широкая невидимая полоса: по тонкой линии трудно попасть.
      const hit = line(rails, points, "m-hit");
      hit.dataset.track = track.id;

      // Стрелка на выездном конце.
      const tip = points[0], next = slice(points, 0, Math.min(4, length)).at(-1);
      const angle = Math.atan2(tip[1] - next[1], tip[0] - next[0]) * 180 / Math.PI;
      const arrow = add(arrows, "path", "m-arrow", {d: "M-3.2,-1.6 L2.2,0 L-3.2,1.6 Z",
        transform: `translate(${tip[0]},${tip[1]}) rotate(${angle})`});
      arrow.dataset.directionTrack = track.id;

      for (const {wagon: w, piece, span} of wagonPlacements(track)) {
        if (piece.length < 2 || marks.departed?.has(w.id)) continue;
        const long = w.length_m > 25;
        const cls = ["m-car", long ? "long" : "", w.ok ? "" : "broken",
          w.parked ? "" : "plan", w.blocked ? "blocked" : "", marks.required?.has(w.id) ? "requires-move" : "",
          marks.picked === w.id ? "picked" : marks.moving === w.id ? "moving" : (marks.risk && marks.risk.has(w.id) ? "risk" : "")].join(" ");
        const group = add(cars, "g", cls);
        group.dataset.wagon = w.id;
        group.dataset.wagonTrack = track.id;
        wagonGroups.set(w.id, group);
        drawWagonBody(group, span);
        if (3.2 / unit >= 8.5) {         // номер пишем, только когда его можно прочитать (от 8,5 px)
          add(group, "text", "m-car-text", {x: 0, y: 1.3})
            .textContent = w.id.replace("Т-", "");
        }
        const pose = wagonMotion.get(w.id) ?? wagonPose(piece, span);
        positionWagon(group, pose.point, pose.angle);
        add(group, "title").textContent = w.id + (!w.ok ? ", неисправен" : w.pending ? ", выезд ещё не рассчитан" : w.departure ? ", выезд в " + w.departure : ", в резерве");
      }
    }

    // Названия путей - колонкой за въездным концом, как номера платформ: не перекрывают вагоны.
    const size = 6, outset = 4;
    const entries = state.tracks.map(track => {
      const points = fromExit(track.id), length = total(points), tip = points.at(-1);
      // Выноска продолжает прямую часть пути (до стрелок), а не кривой хвост, где пути сходятся.
      const clearance = Math.max(0, (length - track.capacity_m * length / total(source.tracks[track.id])) / 2);
      const at = Math.max(1, length - clearance);
      const anchor = slice(points, at - 0.1, at).at(-1), back = slice(points, Math.max(0, at - 15), at)[0];
      const dx = anchor[0] - back[0], dy = anchor[1] - back[1];
      const text = handlers.name(track.id);
      return {track, text, tip, anchor, slope: Math.abs(dx) > 1e-6 ? dy / dx : 0,
        side: dx >= 0 ? 1 : -1, width: size * (text.length * 0.62 + 0.8)};
    });
    // Одна колонка на группу путей (Зд, Ю, П) с одной стороной въезда и концами рядом друг с другом.
    const height = size * 1.44, columns = [];
    for (const e of [...entries].sort((a, b) => a.tip[0] - b.tip[0])) {
      const key = e.text.replace(/\d+$/, "") + e.side;
      // Соседние пути: концы недалеко по горизонтали и есть сосед по вертикали.
      const column = columns.find(c => c.key === key && c.items.some(o =>
        Math.abs(o.tip[0] - e.tip[0]) <= 90 && Math.abs(o.tip[1] - e.tip[1]) <= 45));
      if (column) column.items.push(e); else columns.push({key, items: [e]});
    }
    // Колонки, которые соединились через соседей, сливаются в одну.
    for (let merged = true; merged;) {
      merged = false;
      for (let i = 0; i < columns.length && !merged; i++) for (let j = i + 1; j < columns.length && !merged; j++) {
        const [a, b] = [columns[i], columns[j]];
        if (a.key === b.key && a.items.some(o => b.items.some(e =>
          Math.abs(o.tip[0] - e.tip[0]) <= 90 && Math.abs(o.tip[1] - e.tip[1]) <= 45))) {
          a.items.push(...b.items); columns.splice(j, 1); merged = true;
        }
      }
    }
    for (const {items} of columns) {
      const side = items[0].side;
      const edge = Math.max(...items.map(e => side * e.tip[0])) * side + side * outset;
      // Высота подписи - там, где продолженная прямая пути пересекает колонку.
      for (const e of items) e.line = e.anchor[1] + e.slope * (edge - e.anchor[0]);
      // Сверху вниз без наложений: если подписи тесно, нижняя сдвигается, выноска делает короткий излом.
      items.sort((a, b) => a.line - b.line);
      let last = -Infinity;
      for (const e of items) {
        e.y = Math.max(e.line, last + height + 1);
        last = e.y;
      }
      for (const e of items) {
        const cy = e.y, cx = edge + side * e.width / 2, id = e.track.id;
        const tag = add(tags, "g", "m-tag" + (marks.hot === id ? " hot" : "") + (marks.track === id ? " chosen" : ""));
        tag.dataset.track = id;
        tag.dataset.trackVisual = id;
        const knee = edge - side * 3, kneeY = e.anchor[1] + e.slope * (knee - e.anchor[0]);
        add(tag, "path", "m-tag-leader", {d: `M${e.anchor[0]} ${e.anchor[1]}L${knee} ${kneeY}L${edge} ${cy}`});
        add(tag, "rect", "", {x: cx - e.width / 2, y: cy - height / 2, width: e.width, height, rx: size * 0.4});
        add(tag, "text", "", {x: cx, y: cy + size * 0.36, "font-size": size}).textContent = e.text;
      }
    }

    const queue = add(svg, "g");
    drawQueueTag(queue, marks.next, "Следующий", -1, unit);
    drawQueueTag(queue, marks.waiting, "Готовится", 1, unit);
    highlight(highlighted);
  }

  function highlight({track, wagon} = {}) {
    highlighted = {track, wagon};
    svg.querySelectorAll("[data-track-visual]").forEach(node => {
      node.classList.toggle("is-highlighted", track === node.dataset.trackVisual);
    });
    svg.querySelectorAll("[data-wagon]").forEach(node => {
      node.classList.toggle("is-highlighted", wagon === node.dataset.wagon);
    });
  }

  function animateMove(move, destinationTracks) {
    const source = state.tracks.find(track => track.id === move.from);
    const destination = destinationTracks.find(track => track.id === move.to);
    if (!source || !destination || reducedMotion.matches) return Promise.resolve();
    const origin = wagonPlacements(source).find(({wagon}) => wagon.id === move.wagon);
    const target = wagonPlacements(destination).find(({wagon}) => wagon.id === move.wagon);
    if (!origin?.span || !target?.span) return Promise.resolve();
    const exit = move.from_side === "head" ? slice(origin.points, 0, origin.center).reverse()
      : slice(origin.points, origin.center, total(origin.points));
    const entry = move.to_side === "head" ? slice(target.points, 0, target.center)
      : slice(target.points, target.center, total(target.points)).reverse();
    const route = [exit, ...move.trail.map(projectLine), entry].flat();
    const shifts = [];
    for (const id of [move.from, move.to]) {
      const current = state.tracks.find(track => track.id === id);
      const next = destinationTracks.find(track => track.id === id);
      const previous = new Map(wagonPlacements(current).map(place => [place.wagon.id, place]));
      for (const place of wagonPlacements(next)) {
        const before = previous.get(place.wagon.id);
        if (before?.span && place.span && Math.abs(before.center - place.center) > 0.01) {
          shifts.push({before, place, delay: id === move.to ? .35 : .22});
        }
      }
    }
    return animateRoute(move.wagon, route, wagonPose(origin.piece, origin.span),
                        wagonPose(target.piece, target.span), shifts);
  }

  function animateDeparture(departure) {
    const track = state.tracks.find(track => track.id === departure.track);
    if (!track || reducedMotion.matches) return Promise.resolve();
    const origin = wagonPlacements(track).find(({wagon}) => wagon.id === departure.wagon);
    if (!origin?.span) return Promise.resolve();
    const exit = slice(origin.points, 0, origin.center).reverse();
    const route = [exit, ...departure.trail.map(projectLine)].flat();
    const outbound = outboundTracks.find(points => dist(points[0], route.at(-1)) < .5);
    if (outbound) route.push(...outbound.slice(1));
    return animateRoute(departure.wagon, route, wagonPose(origin.piece, origin.span));
  }

  function animateRoute(wagon, route, startPose, targetPose, shifts = []) {
    const length = total(route);
    if (!length) return Promise.resolve();
    const duration = Math.max(900, length / travelSpeed * 1000);
    let angle = startPose.angle;
    const started = clock();
    const ease = progress => progress ** 2 * (3 - 2 * progress);
    function render(id, pose) {
      wagonMotion.set(id, pose);
      const group = wagonGroups.get(id);
      if (group) positionWagon(group, pose.point, pose.angle);
      queueTags.get(id)?.setAttribute("transform", `translate(${pose.point[0]} ${pose.point[1]})`);
    }

    return new Promise(resolve => {
      let frame;
      finishMotion = () => {
        cancelAnimationFrame(frame);
        wagonMotion.clear();
        finishMotion = null;
        resolve();
      };
      function advance() {
        const progress = Math.min(1, (clock() - started) / duration);
        const distance = length * progress;
        const point = slice(route, distance, distance)[0];
        const direction = slice(route, Math.max(0, distance - 2), Math.min(length, distance + 2));
        const turn = heading(direction[0], direction.at(-1));
        const difference = ((turn - angle + 270) % 180 + 180) % 180 - 90;
        angle += difference * .3;
        for (const {before, place, delay} of shifts) {
          const travel = ease(Math.max(0, Math.min(1, (progress - delay) / .42)));
          const center = before.center + (place.center - before.center) * travel;
          const piece = slice(place.points, center - place.span / 2, center + place.span / 2);
          render(place.wagon.id, wagonPose(piece, total(piece)));
        }
        render(wagon, progress === 1 && targetPose ? targetPose : {point, angle});
        if (progress < 1) frame = requestAnimationFrame(advance);
        else finishMotion();
      }
      frame = requestAnimationFrame(advance);
    });
  }

  function zoomBox(from, factor, cx = from.x + from.w * (1 - handlers.rightInset() / (svg.clientWidth || 800)) / 2,
                   cy = from.y + from.h / 2) {
    const w = Math.max(narrowest(), Math.min(from.w * factor, widest()));
    const k = w / from.w;
    return clamp({x: cx - (cx - from.x) * k, y: cy - (cy - from.y) * k, w, h: from.h * k});
  }

  function stopZoom() {
    if (!zoomMotion) return;
    cancelAnimationFrame(zoomMotion.frame);
    zoomMotion = null;
  }

  function zoom(factor, cx, cy) {
    stopZoom();
    box = zoomBox(box, factor, cx, cy);
    preset = null;
    draw();
  }

  function gestureZoom(factor, clientX, clientY) {
    stopZoom();
    const anchor = Number.isFinite(clientX) && Number.isFinite(clientY) ? toMap(clientX, clientY) : [];
    box = zoomBox(box, factor, ...anchor);
    preset = null;
    updateViewBox();
    // Нельзя удалять вагон, над которым начался жест, пока браузер направляет ему события.
    clearTimeout(gestureRedraw);
    gestureRedraw = setTimeout(draw, 160);
  }

  function animateZoom(factor) {
    if (!box || drag) return;
    if (reducedMotion.matches) { zoom(factor); return; }
    const basis = zoomMotion?.target ?? box;
    const target = zoomBox(basis, factor);
    if (target.w === basis.w) return;
    stopZoom();
    preset = null;
    const from = box;
    const started = performance.now();
    const motion = {target, frame: requestAnimationFrame(advance)};
    zoomMotion = motion;

    function advance(now) {
      const progress = Math.min(1, (now - started) / 240);
      if (progress === 1) {
        box = target;
        zoomMotion = null;
        draw();
        return;
      }
      const eased = 1 - (1 - progress) ** 3;
      const between = key => from[key] + (target[key] - from[key]) * eased;
      box = {x: between("x"), y: between("y"), w: between("w"), h: between("h")};
      updateViewBox();
      motion.frame = requestAnimationFrame(advance);
    }
  }

  const toMap = (clientX, clientY) => {
    const r = svg.getBoundingClientRect();
    return [box.x + (clientX - r.left) / r.width * box.w, box.y + (clientY - r.top) / r.height * box.h];
  };

  svg.addEventListener("dragstart", e => e.preventDefault());
  svg.addEventListener("pointerdown", e => {
    if (!box || !e.isPrimary || e.button !== 0) return;
    e.preventDefault();
    stopZoom();
    drag = {id: e.pointerId, x: e.clientX, y: e.clientY, box: {...box}};
    dragged = false;
  });
  window.addEventListener("pointermove", e => {
    if (!drag || drag.id !== e.pointerId) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!dragged) {
      if (Math.hypot(dx, dy) < 5) return;
      dragged = true;
      preset = null;
      svg.setPointerCapture(e.pointerId);
      svg.classList.add("is-dragging");
    }
    const unit = drag.box.w / svg.clientWidth;
    box = clamp({...drag.box, x: drag.box.x - dx * unit, y: drag.box.y - dy * unit});
    updateViewBox();
  });
  function stopDrag(e) {
    if (!drag || drag.id !== e.pointerId) return;
    drag = null;
    svg.classList.remove("is-dragging");
  }
  window.addEventListener("pointerup", stopDrag);
  window.addEventListener("pointercancel", stopDrag);
  svg.addEventListener("lostpointercapture", stopDrag);
  // Щипок на трекпаде приходит как колесо с Ctrl. Обычная прокрутка листает страницу.
  svg.addEventListener("wheel", e => {
    if (!box || !e.ctrlKey) return;
    e.preventDefault();
    if (safariScale !== null) return;
    const delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? svg.clientHeight : 1);
    gestureZoom(Math.exp(delta * 0.01), e.clientX, e.clientY);
  }, {capture: true, passive: false});
  svg.addEventListener("gesturestart", e => {
    if (!box) return;
    e.preventDefault();
    safariScale = e.scale || 1;
  }, {passive: false});
  svg.addEventListener("gesturechange", e => {
    if (safariScale === null || !(e.scale > 0)) return;
    e.preventDefault();
    gestureZoom(safariScale / e.scale, e.clientX, e.clientY);
    safariScale = e.scale;
  }, {passive: false});
  window.addEventListener("gestureend", () => { safariScale = null; });
  // Двойной щелчок - вернуть исходный вид.
  svg.addEventListener("dblclick", () => { if (!box) return; stopZoom(); preset = "depot"; box = fitPreset("depot"); draw(); });
  svg.addEventListener("click", e => {
    if (dragged) { dragged = false; return; }
    if (e.target.closest("[data-exit-marker]")) {
      handlers.toggleExit();
      return;
    }
    const car = e.target.closest("[data-wagon]"), track = e.target.closest("[data-track]");
    if (car) handlers.wagon(car.dataset.wagon);
    else if (track) handlers.track(track.dataset.track);
  });
  svg.addEventListener("keydown", e => {
    if (!e.target.closest("[data-exit-marker]") || !["Enter", " "].includes(e.key)) return;
    e.preventDefault();
    handlers.toggleExit();
  });
  new ResizeObserver(() => { if (box && svg.clientWidth && svg.clientHeight) {
    stopZoom();
    const height = box.w * svg.clientHeight / svg.clientWidth;
    box = clamp(preset ? fitPreset(preset) : {...box, y: box.y + (box.h - height) / 2, h: height});
    draw();
  } }).observe(svg);

  return {
    update(nextState, nextMarks) {
      state = nextState; marks = nextMarks || {};
      // Пока пользователь сам не двигал карту, вид следует за шагами плана.
      box = !box || preset ? fitPreset(preset || "tracks") : box;
      box = clamp(box);
      draw();
    },
    show(name) { stopZoom(); preset = name; box = fitPreset(name); draw(); },
    preserveView() { preset = null; },
    highlight,
    syncExitMonitor(focusGate) {
      const gate = svg.querySelector("[data-exit-marker]");
      gate?.setAttribute("aria-expanded", String(handlers.exitVisible()));
      if (focusGate) gate?.focus({preventScroll: true});
      if (box) updateViewBox();
    },
    animateMove,
    animateDeparture,
    finishMotion() { this.setPaused(false); finishMotion?.(); },
    setPaused(on) {
      if (on && pausedAt === null) pausedAt = performance.now();
      if (!on && pausedAt !== null) { clockShift += performance.now() - pausedAt; pausedAt = null; }
    },
    zoomIn() { animateZoom(0.8); },
    zoomOut() { animateZoom(1 / 0.8); },
    get preset() { return preset; },
  };
};
