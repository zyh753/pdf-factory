import hashlib
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import numpy as np
import pymupdf

from pdf_factory import jobs
from pdf_factory.book import digest, import_book, prepare
from pdf_factory.clarity import clean_figure_paper
from pdf_factory.line_alignment import SourceLine, align_text
from pdf_factory.inline_markup import protected_spans, superscript_references
from pdf_factory.print_geometry import display_fraction_limits, equation_geometry, print_rules
from pdf_factory.table_layout import table_cells
from pdf_factory.review import review_json
from pdf_factory.layout import layout_pdf
from pdf_factory.review import TASKS
from pdf_factory.ocr import normalize
from pdf_factory.export import corrected_text
from pdf_factory.searchable import searchable


class PipelineTest(unittest.TestCase):
    def test_preserves_math_asterisks_in_figure_caption(self):
        from pypandoc import get_pandoc_path
        from pdf_factory.rebuild import fragment

        caption = r"附加工作层（$\mathrm{T}^{\ast}$）夹在金属互连层（$\mathrm{M}^{\ast}$）之间"
        latex = fragment(get_pandoc_path(), caption, single_line=True, label="image_caption")
        self.assertIn(r"\mathrm{T}^{\ast}", latex)
        self.assertIn(r"\mathrm{M}^{\ast}", latex)

    def test_flash_response_recovers_only_known_tex_delimiters(self):
        self.assertEqual(review_json(r'{"reason":"规范 \(k_n\) 的下标"}'),
                         {"reason": r"规范 \(k_n\) 的下标"})
        with self.assertRaises(ValueError):
            review_json(r'{"reason":"\z"}')

    def test_deepseek_html_table_retains_inline_math(self):
        from pypandoc import get_pandoc_path

        markup = ("<table><tr><td>参数</td><td>符号</td></tr>"
                  "<tr><td>串联电阻</td><td><eq>R_S</eq></td></tr></table>")
        _, rows = table_cells(get_pandoc_path(), markup)
        self.assertEqual([len(row) for row in rows], [2, 2])
        self.assertEqual(rows[1][1][0]["c"][0]["t"], "Math")
        self.assertEqual(rows[1][1][0]["c"][0]["c"][1], "R_S")

    def test_raised_citations_and_inline_math(self):
        raw = r"发明了[Bardeen 48]，参见[Shockley49]②。$^{[Dally98]}$，时钟 \(\phi\)。"
        adjusted = r"发明了^[Bardeen\ 48]^，参见^[Shockley49]②^。$^{[Dally98]}$，时钟 \(\phi\)。"
        self.assertEqual(superscript_references(raw), adjusted)
        self.assertEqual(superscript_references(adjusted), adjusted)
        self.assertIn(r"\(\phi\)", [raw[a:b] for a, b in protected_spans(raw)])
        self.assertEqual(superscript_references("[0,T] 与 [见图1.5(b)]"), "[0,T] 与 [见图1.5(b)]")

    def test_fraction_limits_follow_source_display_style(self):
        math = r"V \geqslant \frac{2\sum_i f_i}{1-2\sum_j g_j}"
        self.assertEqual(display_fraction_limits(math),
                         r"V \geqslant \frac{\displaystyle 2\sum_i f_i}{\displaystyle 1-2\sum_j g_j}")
        self.assertEqual(display_fraction_limits(r"\frac{E}{2}"), r"\frac{E}{2}")

    def test_source_ink_separates_equation_number_and_header_rule(self):
        with pymupdf.open() as document:
            page = document.new_page(width=200, height=200)
            page.draw_line((14, 14), (183, 14), width=0.6)
            page.insert_text((60, 64), "x = 1", fontsize=10)
            page.insert_text((165, 64), "(1.10)", fontsize=9)
            regions = [("header", [200, 30, 800, 55], "Chapter"), ("text", [100, 80, 900, 180], "Text")]
            [(kind, (start, end, _))] = list(print_rules(page, regions))
            self.assertEqual(kind, "header_rule")
            self.assertAlmostEqual(14, start[1], delta=0.5)
            self.assertAlmostEqual(183, end[0], delta=1)
            body, box, tag, tag_box = equation_geometry(page, pymupdf.Rect(50, 50, 198, 70),
                                                       r"$$x=1\tag{1.10}$$")
            self.assertEqual((body, tag), ("x=1", "(1.10)"))
            self.assertLess(box.x1, 90)
            self.assertGreater(tag_box.x0, 160)

    def test_corrected_text_follows_original_line_breaks(self):
        lines = [SourceLine(24, 40, 10, 125, "原版第一行UNIVACI"),
                 SourceLine(10, 56, 10, 125, "第二行保持原有缩进")]
        corrected = "原版第一行 UNIVAC I 第二行保持原有缩进"
        self.assertEqual(align_text(corrected, lines), ["原版第一行 UNIVAC I", "第二行保持原有缩进"])

    def test_figure_denoise_preserves_dark_wires_and_neighbors(self):
        figure = np.full((72, 72, 3), 241, dtype=np.uint8)
        figure[10:62, 35] = 130
        figure[10:62, 34] = 218
        figure[20, 18] = 227
        cleaned = clean_figure_paper(figure)
        np.testing.assert_array_equal(figure[10:62, 34:36], cleaned[10:62, 34:36])
        self.assertGreater(int(cleaned[20, 18, 0]), int(figure[20, 18, 0]))

    def test_scan_enhancement_keeps_image_transform_and_search(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.pdf"
            result = Path(temp) / "clear.pdf"
            pixels = np.full((128, 128), 219, dtype=np.uint8)
            pixels[40:90, 64] = 91
            scan = pymupdf.Pixmap(pymupdf.csGRAY, 128, 128, pixels.tobytes(), False)
            with pymupdf.open() as doc:
                page = doc.new_page(width=128, height=128)
                page.insert_image(page.rect, pixmap=scan)
                page.set_rotation(90)
                doc.save(source)
            sha = digest(source)
            label = "<｜ref｜>text<｜/ref｜><｜box｜>[[40,70,800,150]]<｜/box｜> 原位增强"
            layout_pdf(source, sha, result, [label], improve_scans=True)
            with pymupdf.open(source) as original, pymupdf.open(result) as output:
                before, after = original[0], output[0]
                self.assertEqual(after.rect, before.rect)
                self.assertEqual(after.rotation, before.rotation)
                visible = next(i for i in after.get_image_info(xrefs=True) if i["width"] > 32)
                self.assertEqual(visible["transform"], before.get_image_info()[0]["transform"])
                self.assertTrue(after.search_for("原位增强"))
                enhanced = pymupdf.Pixmap(output, visible["xref"])
                self.assertGreater(enhanced.pixel(29, 29)[0], 219)
                self.assertLess(enhanced.pixel(64, 65)[0], 91)
            self.assertEqual(digest(source), sha)

    def test_searchable_adds_invisible_text_to_rotated_pages(self):
        ocr = SimpleNamespace(
            boxes=np.array([[[20, 40], [220, 40], [220, 70], [20, 70]]], dtype=np.float32),
            txts=["数字电路"],
        )
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.pdf"
            result = Path(temp) / "searchable.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=160, height=140)
                page.set_rotation(90)
                doc.save(source)
            initial_digest = digest(source)
            with patch("pdf_factory.searchable.load_ocr", return_value=lambda _: ocr):
                searchable(source, result)
            with pymupdf.open(source) as original, pymupdf.open(result) as output:
                before, after = original[0], output[0]
                self.assertEqual(after.rotation, before.rotation)
                self.assertEqual(after.get_pixmap().samples, before.get_pixmap().samples)
                box = after.search_for("数字电路")[0] * after.rotation_matrix
                self.assertGreater(box.width, box.height)
            self.assertEqual(digest(source), initial_digest)

    def test_layout_export_preserves_rotated_and_cropped_source_page(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.pdf"
            result = Path(temp) / "layout.pdf"
            with pymupdf.open() as doc:
                page = doc.new_page(width=220, height=170)
                page.draw_rect((26, 30, 100, 60), color=(0, 0, 0), fill=(0.5, 0.5, 0.5))
                page.set_cropbox(pymupdf.Rect(10, 8, 200, 152))
                page.set_rotation(90)
                doc.save(source)
            initial_digest = digest(source)
            title = "<｜ref｜>title<｜/ref｜><｜box｜>[[300,400,800,500]]<｜/box｜> 1.1 集成电路"
            layout_pdf(source, initial_digest, result, [title])
            with pymupdf.open(source) as original, pymupdf.open(result) as output:
                before, after = original[0], output[0]
                self.assertEqual(after.cropbox, before.cropbox)
                self.assertEqual(after.mediabox, before.mediabox)
                self.assertEqual(after.rotation, before.rotation)
                self.assertEqual(after.get_pixmap().samples, before.get_pixmap().samples)
                self.assertEqual(output.get_toc()[0][1], "1.1 集成电路")
                match = after.search_for("集成电路")[0] * after.rotation_matrix
                self.assertTrue(match.intersects(after.rect * 0.8))
                self.assertGreater(match.width, match.height)
            self.assertEqual(digest(source), initial_digest)

    def test_chart_and_categorical_review_confidence(self):
        raw = "<｜ref｜>chart<｜/ref｜><｜box｜>[[10,20,80,90]]<｜/box｜>\nUNIVACI"
        row = next(normalize({"pages":[{"index":0,"text":raw,"finish_reason":"stop"}],
                              "page_count":1},1,1))
        self.assertEqual(len(row["figures"]),1)
        edit = {"original":"UNIVACI","revised":"UNIVAC I","confidence":"high"}
        proof = {"tasks":{"text":[edit],"math":[]}}
        content, applied = corrected_text(row,proof)
        self.assertTrue(content.endswith("UNIVAC I"))
        self.assertEqual(applied,[edit])
        edit["uncertain"] = True
        self.assertEqual(corrected_text(row,proof),(raw,[]))

    def test_raw_unknown_markers_and_missing_pages(self):
        text = "<｜ref｜>Unknown<｜/ref｜><｜box｜>[[2,3,4,5]]<｜/box｜> New token"
        result = {"id":"test","page_count":2,"pages":[
            {"index":0,"text":text,"finish_reason":"stop"},
            {"index":0,"text":"second","finish_reason":"length"}]}
        rows = list(normalize(result,21,22))
        self.assertEqual([r["ocr_status"] for r in rows],["duplicate","missing"])
        result["pages"].pop()
        first = next(normalize(result,21,22))
        self.assertEqual(first["source_page"],21)
        self.assertEqual(first["raw_text"],text)
        self.assertEqual(first["normalized_markdown"],text)
        self.assertEqual(first["layout_regions"][0]["boxes"],[[2,3,4,5]])

    def test_page_recovery_and_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "sample.pdf"
            with pymupdf.open() as doc:
                for i in range(20):
                    p = doc.new_page(width=180,height=120)
                    p.insert_text((10,30), f"Sample {i+1}")
                doc.save(source)
            sha = hashlib.sha256(source.read_bytes()).hexdigest()
            folder = import_book(source, root)
            prepare(folder, dpi=72)
            calls = []
            settings = tomllib.loads(Path(jobs.__file__).with_name("settings.toml").read_text("utf8"))
            model = settings["deepseek"]["review_model"]
            def service(req):
                calls.append(req.url.path)
                if req.url.path.endswith("/ocr"):
                    count = 20 if len(calls)==1 else 1
                    pages = [dict(index=i,text=f"Text {i}",finish_reason="stop") for i in range(count)]
                    if count == 20:
                        pages[7]["finish_reason"] = "length"
                    return httpx.Response(200,json=dict(id="test",page_count=count,pages=pages,usage={}))
                body = json.loads(req.content)
                self.assertEqual(body["model"],model)
                self.assertIn("image_url",body["messages"][1]["content"][1])
                message = {"content":json.dumps(dict.fromkeys(TASKS,[]))}
                return httpx.Response(200,json={"choices":[{"message":message,"finish_reason":"stop"}]})
            client = httpx.Client(base_url="https://api.deepseek.com",transport=httpx.MockTransport(service))
            config = dict(DEEPSEEK_API_KEY="offline",DEEPSEEK_BASE_URL="https://api.deepseek.com",DEEPSEEK_REVIEW_MODEL=model)
            with patch.object(jobs,"dotenv_values",return_value=config), patch.object(jobs.httpx,"Client",return_value=client), patch("builtins.input",return_value="y"), patch.object(jobs,"export"):
                self.assertEqual(jobs.run(folder,[]),0)
                self.assertEqual(len(calls),22)
                self.assertEqual(jobs.run(folder,[]),0)
                self.assertEqual(len(calls),22)
            self.assertEqual(jobs.report(folder),[])
            self.assertEqual(sha,hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(len(list((folder/"pages/versions").glob("*/p00008.json"))),2)

    def test_disconnect_is_not_requeued(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder/"piece.pdf").write_bytes(b"offline test")
            with jobs.database(folder) as db:
                db.execute("INSERT INTO jobs(first,last,file) VALUES(1,1,'piece.pdf')")
                job = db.execute("SELECT * FROM jobs").fetchone()
            def disconnect(req):
                raise httpx.ReadTimeout("after upload",request=req)
            with httpx.Client(base_url="https://api.deepseek.com",transport=httpx.MockTransport(disconnect)) as client:
                jobs.process(folder,job,client)
            with jobs.database(folder) as db:
                self.assertEqual(db.execute("SELECT state FROM jobs").fetchone()[0],"unknown")
