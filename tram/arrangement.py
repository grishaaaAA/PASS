"""
Расстановка вагонов из файла: CSV, Excel (.xlsx), JSON или текст «Ю1: 35, 12».

Результат - текст «путь: вагоны от выезда» по строке на путь; дальше его
проверяет server.Session.parse (те же сообщения об ошибках, что при ручном вводе).

Поддерживаемые таблицы (первый лист Excel или CSV с разделителем ; , или табуляцией):
- столбцы «Путь» и «Вагон», по строке на вагон; порядок от выезда - порядок строк
  или столбец «Позиция» («Место», «Порядок», «№»);
- столбцы «Путь» и «Вагоны», в ячейке список через запятую;
- без заголовка: первый столбец - путь, остальные - вагоны от выезда.
"""

from __future__ import annotations

import base64
import binascii
import csv
import io
import json
import re
import zipfile
from xml.etree import ElementTree

MAX_BYTES = 2_000_000
MAX_UNPACKED = 20_000_000
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "p": "http://schemas.openxmlformats.org/package/2006/relationships"}


class BadFile(ValueError):
    """Файл не удалось прочитать. Текст показывается диспетчеру."""


def _cell(value) -> str:
    text = str(value if value is not None else "").strip()
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".")[0]           # Excel хранит 35 как 35.0
    return text


def read_xlsx(data: bytes) -> list:
    """Первый лист книги Excel - список строк из текстовых ячеек. Только стандартная библиотека."""
    try:
        book = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise BadFile("это не книга Excel (.xlsx)")
    if sum(i.file_size for i in book.infolist()) > MAX_UNPACKED:
        raise BadFile("книга Excel слишком большая")
    names = set(book.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = ElementTree.fromstring(book.read("xl/sharedStrings.xml"))
        for item in root.findall("m:si", NS):
            shared.append("".join(t.text or "" for t in item.iter(f"{{{NS['m']}}}t")))
    sheet = "xl/worksheets/sheet1.xml"
    if "xl/workbook.xml" in names and "xl/_rels/workbook.xml.rels" in names:
        wb = ElementTree.fromstring(book.read("xl/workbook.xml"))
        first = wb.find("m:sheets/m:sheet", NS)
        rels = ElementTree.fromstring(book.read("xl/_rels/workbook.xml.rels"))
        rid = first.get(f"{{{NS['r']}}}id") if first is not None else None
        for rel in rels.findall("p:Relationship", NS):
            if rel.get("Id") == rid:
                target = rel.get("Target").lstrip("/")
                sheet = target if target.startswith("xl/") else "xl/" + target
    if sheet not in names:
        raise BadFile("в книге Excel не найден лист")
    root = ElementTree.fromstring(book.read(sheet))
    rows = []
    for row in root.iter(f"{{{NS['m']}}}row"):
        cells = {}
        for c in row.findall("m:c", NS):
            ref = re.match(r"([A-Z]+)", c.get("r", "A"))
            col = 0
            for ch in ref.group(1):
                col = col * 26 + ord(ch) - 64
            kind = c.get("t")
            if kind == "inlineStr":
                value = "".join(t.text or "" for t in c.iter(f"{{{NS['m']}}}t"))
            else:
                v = c.find("m:v", NS)
                value = v.text if v is not None else ""
                if kind == "s" and value:
                    value = shared[int(value)]
            cells[col - 1] = _cell(value)
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
    return rows


def read_csv(text: str) -> list:
    sample = text[:2000]
    delimiter = max(";\t,", key=sample.count) if any(d in sample for d in ";\t,") else ";"
    return [[_cell(c) for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _find(header: list, words) -> int:
    for i, cell in enumerate(header):
        low = cell.lower()
        if any(w in low for w in words):
            return i
    return -1


def table_to_text(rows: list) -> str:
    """Таблица (список строк) -> текст «путь: вагоны»."""
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        raise BadFile("в файле нет строк")
    header = [c.lower() for c in rows[0]]
    track_col = _find(header, ("путь", "track"))
    tracks, order = {}, []

    def put(track, wagons, position=None):
        track = track.strip()
        if not track:
            return
        if track not in tracks:
            tracks[track] = []
            order.append(track)
        for w in wagons:
            if w.strip():
                tracks[track].append((position if position is not None else len(tracks[track]), w.strip()))

    if track_col >= 0:
        wagon_col = _find(header, ("вагон", "номер", "борт", "wagon", "car"))
        pos_col = _find(header, ("позиц", "место", "порядок", "№", "position"))
        if pos_col == wagon_col:
            pos_col = -1
        if wagon_col < 0:
            raise BadFile("в заголовке есть «Путь», но нет столбца «Вагон»")
        for n, row in enumerate(rows[1:], 2):
            row = row + [""] * (max(track_col, wagon_col, pos_col) + 1 - len(row))
            position = None
            if pos_col >= 0 and row[pos_col].strip():
                try:
                    position = float(row[pos_col].replace(",", "."))
                except ValueError:
                    raise BadFile(f"строка {n}: позиция «{row[pos_col]}» - не число")
            put(row[track_col], re.split(r"[,\s]+", row[wagon_col]), position)
    else:
        for row in rows:
            put(row[0], [w for c in row[1:] for w in re.split(r"[,\s]+", c)])
    lines = []
    for track in order:
        wagons = [w for _, w in sorted(tracks[track], key=lambda x: x[0])]
        lines.append(f"{track}: " + ", ".join(wagons))
    return "\n".join(lines)


def json_to_text(text: str) -> str:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as error:
        raise BadFile(f"JSON не читается: {error.msg}, строка {error.lineno}")
    if isinstance(data, dict):
        data = data.get("tracks", data)
    if isinstance(data, dict):
        return "\n".join(f"{t}: " + ", ".join(map(str, ws if isinstance(ws, list) else [ws])) for t, ws in data.items())
    if isinstance(data, list) and all(isinstance(x, dict) for x in data):
        keys = list(data[0]) if data else []
        rows = [keys] + [[_cell(x.get(k)) for k in keys] for x in data]
        return table_to_text(rows)
    raise BadFile("в JSON ожидается {\"Ю1\": [\"Т-35\", ...]} или список записей с полями «путь» и «вагон»")


def to_text(name: str, payload: str) -> str:
    """Файл (имя и содержимое в base64) -> текст расстановки."""
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        raise BadFile("файл повреждён при передаче")
    if len(data) > MAX_BYTES:
        raise BadFile("файл больше 2 МБ")
    low = name.lower()
    if low.endswith(".xlsx") or data[:2] == b"PK":
        return table_to_text(read_xlsx(data))
    if low.endswith(".xls"):
        raise BadFile("старый формат Excel (.xls) не читается: сохраните как .xlsx или CSV")
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise BadFile("не удалось прочитать текст файла")
    if low.endswith(".json") or text.lstrip().startswith(("{", "[")):
        return json_to_text(text)
    lines = [l for l in text.splitlines() if l.strip()]
    if lines and all(re.match(r"^\s*[^:;,\t]{1,12}:", l) for l in lines):
        return "\n".join(lines)            # уже в виде «Ю1: 35, 12»
    return table_to_text(read_csv(text))


def to_csv(rows: dict) -> str:
    """Расстановка -> CSV «Путь;Позиция;Вагон» - образец для заполнения."""
    out = ["Путь;Позиция;Вагон"]
    for track, wagons in rows.items():
        for i, w in enumerate(wagons, 1):
            out.append(f"{track};{i};{w}")
    return "\n".join(out) + "\n"
