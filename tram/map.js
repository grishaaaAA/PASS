/* Схема депо: пути, стрелки и вагоны. Клики по путям и вагонам, приближение и сдвиг. */
"use strict";
window.DepotMap = function (svg, source, handlers) {
  const trackSpacing = 1.28;
  const project = ([x, y]) => [x, y * trackSpacing];
  const projectLine = points => points.map(project);
  const geo = {
    ...source,
    tracks: Object.fromEntries(Object.entries(source.tracks).map(([id, points]) => [id, projectLine(points)])),
    background: source.background.map(projectLine),
    gate: project(source.gate),
    bounds: {...source.bounds, y: source.bounds.y * trackSpacing, h: source.bounds.h * trackSpacing},
  };
  let highlighted = {};
  const NS = "http://www.w3.org/2000/svg";
  let state = null, marks = {}, box = null, preset = "depot", drag = null, dragged = false;
  let zoomMotion = null;
  let gestureRedraw = null, safariScale = null;
  const wagonMotion = new Map(), wagonGroups = new Map();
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
  }

  function wagonPlacements(track, wagons = track.wagons) {
    const points = fromExit(track.id), length = total(points);
    const scale = length / total(source.tracks[track.id]);
    let offset = Math.max(0, (length - track.length_m * scale) / 2);
    return wagons.map(wagon => {
      const start = offset + 0.5;
      const piece = slice(points, start, offset + wagon.length_m * scale - 0.5);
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

  function drawWagonBody(group, span, long) {
    const half = span / 2;
    const nose = Math.min(2.6, span * 0.2);
    const shoulder = half - nose;
    const upperJoint = long ? "H2 L.85, -1.6 H-.85 L-2,-2.6" : "";
    const lowerJoint = long ? "H-2 L-.85,1.6 H.85 L2,2.6" : "";
    const hull = `M${-shoulder},-2.6 L${-half},-1.18 V1.18 L${-shoulder},2.6
      ${lowerJoint} H${shoulder} L${half},1.18 V-1.18 L${shoulder},-2.6 ${upperJoint} Z`;
    add(group, "path", "m-car-halo", {d: hull});
    add(group, "path", "m-car-edge", {d: hull});
    add(group, "path", "m-car-body", {d: hull});
  }

  function draw() {
    if (!state || !box) return;
    clearTimeout(gestureRedraw);
    svg.textContent = "";
    wagonGroups.clear();
    updateViewBox();
    const unit = box.w / (svg.clientWidth || 800);       // метров в одном пикселе экрана
    const ground = add(svg, "g");

    geo.background.forEach(p => line(ground, p, "m-bg"));

    const rails = add(svg, "g"), trail = add(svg, "g"), cars = add(svg, "g"), tags = add(svg, "g");
    // Путь, которым едет вагон на текущем шаге перестановки.
    (marks.trail || []).forEach(p => line(trail, projectLine(p), "m-trail"));
    for (const track of state.tracks) {
      const points = fromExit(track.id), length = total(points);
      const hot = marks.hot === track.id, chosen = marks.track === track.id;
      line(rails, points, "m-track-bed");
      line(rails, points, "m-track-sleepers");
      const rail = line(rails, points, "m-track" + (hot ? " hot" : "") + (chosen ? " chosen" : ""));
      rail.dataset.trackVisual = track.id;

      // Широкая невидимая полоса: по тонкой линии трудно попасть.
      const hit = line(rails, points, "m-hit");
      hit.dataset.track = track.id;
      add(hit, "title").textContent = "Путь " + handlers.name(track.id) + ": нажмите, чтобы посмотреть";

      // Стрелка на выездном конце.
      const tip = points[0], next = slice(points, 0, Math.min(12, length)).at(-1);
      const angle = Math.atan2(tip[1] - next[1], tip[0] - next[0]) * 180 / Math.PI;
      add(rails, "path", "m-arrow", {d: "M0,-3 L6,0 L0,3 Z", transform: `translate(${tip[0]},${tip[1]}) rotate(${angle})`});

      for (const {wagon: w, piece, span} of wagonPlacements(track)) {
        if (piece.length < 2) continue;
        const long = w.length_m > 25;
        const cls = ["m-car", long ? "long" : "", w.ok ? "" : "broken",
          w.parked ? "" : "plan", w.blocked ? "blocked" : "",
          marks.picked === w.id ? "picked" : marks.moving === w.id ? "moving" : (marks.risk && marks.risk.has(w.id) ? "risk" : "")].join(" ");
        const group = add(cars, "g", cls);
        group.dataset.wagon = w.id;
        wagonGroups.set(w.id, group);
        drawWagonBody(group, span, long && span > 9);
        if (5 / unit >= 7) {             // номер пишем, только когда его можно прочитать
          add(group, "text", "m-car-text", {x: long ? -span * .2 : 0, y: 1.3})
            .textContent = w.id.replace("Т-", "");
        }
        const pose = wagonMotion.get(w.id) ?? wagonPose(piece, span);
        positionWagon(group, pose.point, pose.angle);
        add(group, "title").textContent = w.id + (!w.ok ? ", неисправен" : w.pending ? ", выезд ещё не рассчитан" : w.departure ? ", выезд в " + w.departure : ", в резерве");
      }
    }

    // Названия путей - ближе к въездному концу. Каждому берётся первое место, не занятое другими.
    const size = Math.max(6.5, Math.min(12 * unit, 9));
    const taken = [];
    for (const track of state.tracks) {
      const points = fromExit(track.id), length = total(points);
      const text = handlers.name(track.id), width = size * (text.length * 0.62 + 0.8), height = size * 1.44;
      const free = q => taken.every(t => Math.abs(t[0] - q[0]) >= (t[2] + width) / 2 + 1 || Math.abs(t[1] - q[1]) >= height + 0.5);
      let p = null;
      for (let at = length - 6; at > 0 && !p; at -= 7) {
        const q = slice(points, at, at + 0.1)[0];
        if (free(q)) p = q;
      }
      p = p || slice(points, length / 2, length / 2 + 0.1)[0];
      taken.push([p[0], p[1], width]);
      const tag = add(tags, "g", "m-tag" + (marks.hot === track.id ? " hot" : "") + (marks.track === track.id ? " chosen" : ""));
      tag.dataset.track = track.id;
      tag.dataset.trackVisual = track.id;
      add(tag, "rect", "", {x: p[0] - width / 2, y: p[1] - height / 2, width, height, rx: size * 0.4});
      add(tag, "text", "", {x: p[0], y: p[1] + size * 0.36, "font-size": size}).textContent = text;
    }

    const [gx, gy] = geo.gate;
    add(tags, "circle", "m-gate", {cx: gx, cy: gy, r: Math.max(4, 6 * unit)});
    add(tags, "text", "m-gate-text", {x: gx + 10 * unit, y: gy - 8 * unit, "font-size": 13 * unit,
      "stroke-width": 3.5 * unit}).textContent = "Выезд";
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
    const length = total(route);
    if (!length) return Promise.resolve();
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
    const duration = Math.max(1550, Math.min(3900, 1150 + length * 3.5));
    const startPose = wagonPose(origin.piece, origin.span), targetPose = wagonPose(target.piece, target.span);
    let angle = startPose.angle;
    const started = performance.now();
    const ease = progress => progress ** 2 * (3 - 2 * progress);
    function render(id, pose) {
      wagonMotion.set(id, pose);
      const group = wagonGroups.get(id);
      if (group) positionWagon(group, pose.point, pose.angle);
    }

    return new Promise(resolve => {
      function advance(now) {
        const progress = Math.min(1, (now - started) / duration);
        const distance = length * ease(progress);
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
        render(move.wagon, progress === 1 ? targetPose : {point, angle});
        if (progress < 1) requestAnimationFrame(advance);
        else {
          wagonMotion.clear();
          resolve();
        }
      }
      requestAnimationFrame(advance);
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
    const car = e.target.closest("[data-wagon]"), track = e.target.closest("[data-track]");
    if (car) handlers.wagon(car.dataset.wagon);
    else if (track) handlers.track(track.dataset.track);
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
    highlight,
    animateMove,
    zoomIn() { animateZoom(0.8); },
    zoomOut() { animateZoom(1 / 0.8); },
    get preset() { return preset; },
  };
};
