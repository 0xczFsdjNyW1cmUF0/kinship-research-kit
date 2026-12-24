"""Synthetic, offline cross-record hints."""
import unittest

import biography
import link_media
import link_origins


def analyze(*rows, targets=None):
    return link_origins.semantics(rows, targets, media=link_media, bio=biography)


class LinkSemantics(unittest.TestCase):
    def test_category_basis(self):
        for label,kind in [("archival_document","document"),("выписка","extract"),
                           ("family testimony","testimony"),("review_result","review_result"),
                           ("negative search","negative_search"),("AI hypothesis","hypothesis")]:
            with self.subTest(label=label):
                item = analyze(dict(artifact_id="A",source_type=label,source_title="Document"))["A"]
                self.assertEqual((item["kind"],item["kind_basis"]),(kind,"source_type"))
                self.assertFalse(item["original_verified"] or item["independence_verified"])
                self.assertTrue(item["human_review_required"])
        self.assertEqual(analyze(dict(artifact_id="B",summary="document"))["B"]["kind"],"unknown")
        self.assertEqual(analyze(dict(artifact_id="C",source_title="Итог проверки записи"))["C"]["kind"],
                         "review_result")

    def test_overlap(self):
        left = dict(artifact_id="A",names_as_written="Иван Семёнов",person_ids="P1;P2",
                    place_as_written="д. Тестово",record_date="1901-05-04",summary="Рождение")
        right = dict(artifact_id="B",names_as_written="Семенов Иван",person_ids="P2,P3",
                     place_as_written="Тестово",record_date="4 мая 1901",event_type="BIRT")
        before = left.copy()
        result = analyze(left,right,targets={"A"})
        self.assertEqual(list(result),["A"])
        match, = result["A"]["matches"]
        self.assertEqual(match["artifact_id"],"B")
        self.assertEqual(set(match["shared_fields"]),
                         {"person_ids","names_as_written","place_as_written","record_date","event_type"})
        self.assertEqual(before,left)

    def test_scoped_frame(self):
        def row(aid,label,ref):
            return dict(artifact_id=aid,repository_or_archive=label,archival_reference=ref)
        items = analyze(row("A","Test","Ф. 1 оп. 2 д. 3 кадр 8"),
                        row("B","TEST","1-2-3-frame008"),
                        row("C","Other","1-2-3-frame008"),
                        row("D","Test","1-2-4-frame008"),
                        row("E","Test","1-2-3-frame008-11"))
        match, = items["A"]["matches"]
        self.assertEqual(match["artifact_id"],"B")
        self.assertIn("frame",match["shared_fields"])
        self.assertTrue(items["E"]["incomplete"])

    def test_weak_hints_and_limits(self):
        rows = [dict(artifact_id=str(i),names_as_written="Иванов",place_as_written="unknown",
                     record_date="1901",person_ids="?",event_type="BIRT")
                for i in range(link_origins.MAX_LINKS+2)]
        self.assertFalse(analyze(*rows)["0"]["matches"])
        for row in rows:
            row.update(person_ids="P1",record_date="1901-02-01")
        result = analyze(*rows,targets={"0"})["0"]
        self.assertTrue(result["incomplete"])
        self.assertEqual(len(result["matches"]),link_origins.MAX_LINKS)
        self.assertEqual(result,analyze(*reversed(rows),targets={"0"})["0"])
        with self.assertRaises(ValueError):
            analyze(rows[0],rows[0])

    def test_partial_or_ambiguous_locators(self):
        def row(aid,ref):
            return dict(artifact_id=aid,archival_reference=ref)
        items = analyze(row("A","f123"),row("B","f123"),row("C","кадр 7"),
                        row("D","кадр 7"),row("E","A"*16385))
        self.assertTrue(items["E"]["incomplete"])
        self.assertFalse(any(item["matches"] for item in items.values()))

    def test_date_only_context(self):
        def row(aid,date):
            return dict(artifact_id=aid,record_date=date,place_as_written="Тестово",event_type="BIRT")
        items = analyze(row("A","1900"),row("B","1900"),row("C","1900-01-30"),row("D","30.01.1900"))
        self.assertFalse(items["A"]["matches"])
        self.assertEqual(items["C"]["matches"][0]["artifact_id"],"D")

    def test_register_types(self):
        for label in ("user-tree","user-tree-export","screenshot","published-source","forum-post"):
            self.assertEqual(analyze(dict(artifact_id="A",source_type=label))["A"]["kind"],"document")
        for label,kind in [("family-report","testimony"),("archival-finding-aid","extract"),
                           ("search-log","review_result")]:
            self.assertEqual(analyze(dict(artifact_id="A",source_type=label))["A"]["kind"],kind)
        for text in ("Запись не найдена.","Совпадений нет.","No results."):
            hit = analyze(dict(artifact_id="A",source_type="search-log",summary=text))["A"]
            self.assertEqual((hit["kind"],hit["kind_basis"]),("negative_search","summary"))
        self.assertEqual(analyze(dict(artifact_id="A",source_type="search-log",
                                      summary="Поиск не завершён"))["A"]["kind"],"review_result")

    def test_alternate_frame_labels(self):
        def row(aid,ref="",path=""):
            return dict(artifact_id=aid,archival_reference=ref,source_url_or_path=path)
        items = analyze(row("A","ф.77 оп.2 д.333 кадр f0201"),
                        row("B","ЦГАМО ф.77-2-333 скан 201"),
                        row("C","ЦАМО Ф.72 Оп.12003 Д.724 (изобр. 00000318)"),
                        row("D",path="../example/donesenie-CAMO-72-12003-724-l318-demo.jpg"),
                        row("E",path="../example/donesenie-CAMO-72-12003-724-l319-demo.jpg"),
                        row("F","ЦГАМО ф.72-12003-724 скан 318"),
                        row("G","ф.77-2-333 скан 201-204"))
        for left,right in (("A","B"),("C","D")):
            hit, = items[left]["matches"]
            self.assertEqual(hit["artifact_id"],right)
            self.assertEqual(set(hit["shared_fields"]),{"archive_case","frame"})
            self.assertFalse(items[left]["original_verified"])
        self.assertFalse(items["E"]["matches"])
        self.assertTrue(items["G"]["incomplete"])

    def test_registered_filename_is_a_hint_only(self):
        source = dict(artifact_id="A",archival_reference="ЦАМО Ф.72 Оп.12003 Д.724 (изобр. 00000318)")
        peer = dict(artifact_id="B",local_path="example/CAMO-72-12003-724-l318-demo.jpg")
        hit, = analyze(source,peer)["A"]["matches"]
        self.assertIn("frame",hit["shared_fields"])
        peer["source_url_or_path"] = "example/CAMO-72-12003-724-l319-demo.jpg"
        result = analyze(source,peer)
        self.assertTrue(result["B"]["incomplete"])
        self.assertFalse(result["A"]["matches"])

class RecoverySignals(unittest.TestCase):
    def test_scoped_locator(self):
        row = dict(source_url_or_path="folder (long-one…png; long-two...jpg)",
                   reliability_notes="stored at folder/file-123.pdf", access_notes="ID 12345678")
        evidence = link_origins.locator_signals(row)
        for name,why in [("long-one-1.png","abbreviation"),("long-two-full.jpg","abbreviation"),
                         ("file-123.pdf","filename"),("scan-12345678.jpg","record_number")]:
            self.assertIn(why,link_origins.file_reasons(name,evidence))
        for name in ("long-one.jpg","scan-123456789.jpg","unknown.pdf"):
            self.assertFalse(link_origins.file_reasons(name,evidence))

    def test_search_log_renamed(self):
        signals=link_origins.locator_signals(dict(source_url_or_path="/tmp/example-sweep.jsonl (441 records)"))
        self.assertIn("log_name",link_origins.file_reasons("example-old-sweep-log.jsonl",signals))
        self.assertFalse(link_origins.file_reasons("another-sweep-log.jsonl",signals))

    def test_exact_filename_and_dates(self):
        evidence = link_origins.locator_signals(dict(artifact_id="A2",summary="old-note.md.bak 20261021"))
        for name in ("note.md","old-note.md","scan-20261021.jpg"):
            self.assertFalse(link_origins.file_reasons(name,evidence))
        self.assertNotIn("A2",evidence[0].upper())
        self.assertEqual(link_origins.urls('["https://example.test/a/2", "https://example.test/a/22"]'),
                         {"https://example.test/a/2","https://example.test/a/22"})
