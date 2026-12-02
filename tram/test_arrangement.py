import base64
import io
import json
import unittest
import zipfile

from arrangement import BadFile, table_to_text, to_csv, to_text


def b64(data):
    return base64.b64encode(data if isinstance(data, bytes) else data.encode("utf-8")).decode()


def xlsx(rows):
    """Минимальная книга Excel: общие строки и числа, как сохраняет Excel."""
    strings = sorted({c for r in rows for c in r if isinstance(c, str)})
    cells = []
    for i, row in enumerate(rows, 1):
        xs = []
        for j, v in enumerate(row):
            ref = chr(65 + j) + str(i)
            if isinstance(v, str):
                xs.append(f'<c r="{ref}" t="s"><v>{strings.index(v)}</v></c>')
            else:
                xs.append(f'<c r="{ref}"><v>{v}</v></c>')
        cells.append(f'<row r="{i}">{"".join(xs)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                                      '<sheets><sheet name="Лист1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                                 '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData>{"".join(cells)}</sheetData></worksheet>')
    return buf.getvalue()


class Formats(unittest.TestCase):
    def test_csv_one_wagon_per_row_with_position(self):
        text = "Путь;Позиция;Вагон\nЮ1;2;Т-12\nЮ1;1;Т-35\nЗд3;1;4\n"
        self.assertEqual(to_text("r.csv", b64(text)), "Ю1: Т-35, Т-12\nЗд3: 4")

    def test_csv_list_in_cell_and_comma_delimiter(self):
        text = 'Путь,Вагоны\nЮ1,"35, 12"\nЮ2,7\n'
        self.assertEqual(to_text("r.csv", b64(text)), "Ю1: 35, 12\nЮ2: 7")

    def test_csv_windows_encoding_and_no_header(self):
        text = "Ю1;35;12\nЮ2;7\n".encode("cp1251")
        self.assertEqual(to_text("r.csv", b64(text)), "Ю1: 35, 12\nЮ2: 7")

    def test_plain_text_lines(self):
        self.assertEqual(to_text("r.txt", b64("Ю1: 35, 12\nЮ2: 7\n")), "Ю1: 35, 12\nЮ2: 7")

    def test_excel(self):
        data = xlsx([["Путь", "Позиция", "Вагон"], ["Ю1", 1, 35], ["Ю1", 2, "Т-12"], ["Зд1", 1, 7]])
        self.assertEqual(to_text("r.xlsx", b64(data)), "Ю1: 35, Т-12\nЗд1: 7")

    def test_json_both_shapes(self):
        self.assertEqual(to_text("r.json", b64(json.dumps({"Ю1": ["Т-35", "Т-12"]}))), "Ю1: Т-35, Т-12")
        records = [{"путь": "Ю1", "позиция": 2, "вагон": "12"}, {"путь": "Ю1", "позиция": 1, "вагон": "35"}]
        self.assertEqual(to_text("r.json", b64(json.dumps(records, ensure_ascii=False))), "Ю1: 35, 12")

    def test_template_round_trip(self):
        rows = {"Ю1": ["Т-35", "Т-12"], "Зд2": ["Т-07"]}
        self.assertEqual(to_text("r.csv", b64(to_csv(rows))), "Ю1: Т-35, Т-12\nЗд2: Т-07")


class Mistakes(unittest.TestCase):
    def test_old_excel_and_broken_files(self):
        with self.assertRaisesRegex(BadFile, ".xls"):
            to_text("r.xls", b64(b"\xd0\xcf\x11\xe0"))
        with self.assertRaisesRegex(BadFile, "Excel"):
            to_text("r.xlsx", b64(b"PK not a zip"))
        with self.assertRaisesRegex(BadFile, "повреждён"):
            to_text("r.csv", "@@@")
        with self.assertRaisesRegex(BadFile, "JSON"):
            to_text("r.json", b64("{нет"))

    def test_header_without_wagon_column(self):
        with self.assertRaisesRegex(BadFile, "Вагон"):
            table_to_text([["Путь", "Цвет"], ["Ю1", "синий"]])

    def test_bad_position(self):
        with self.assertRaisesRegex(BadFile, "позиция"):
            table_to_text([["Путь", "Позиция", "Вагон"], ["Ю1", "первый", "35"]])

    def test_too_big(self):
        with self.assertRaisesRegex(BadFile, "2 МБ"):
            to_text("r.csv", b64(b"x" * 2_000_001))


if __name__ == "__main__":
    unittest.main()
