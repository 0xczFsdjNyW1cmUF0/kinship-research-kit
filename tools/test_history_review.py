"""Synthetic, in-memory historical register review."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest


history = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("history_review.py"))))
LOG = "search-log.csv"
START = "2026-01-01T10:00:00+03:00"
UTC = "2026-01-01T07:00:00Z"
PIN = sha256(b"fictional answer").hexdigest()


def journal(opening="R2-0042", closing="R2-0042"):
    return ("\r\n".join((
        f"{START},{opening},begin,operator,resource",
        "000 0.000 0",
        f"{START},resource,PRIVATE,DNS failure",
        f'{START},resource,"query, PRIVATE",не найдено',
        f"{START},resource,PRIVATE,HTTP 200",
        "200 0.123 42600",
        f"{PIN}  local/PRIVATE.txt",
        f"{UTC} {START} {closing} итог",
    ))+"\r\n").encode("utf-8-sig")


def mixed():
    return ("\r\n".join((
        "2026-01-01T10:00:00+02:00,R1-0022,open,agent,ru,https://example.test/a,PRIVATE,GET",
        "000 0.02 0",
        "2026-01-01T10:00:11+02:00,R1-0022,query DNS issue,action description",
        "2026-01-01T10:00:44+02:00,example.test,search,0 результатов,other information",
        "2026-01-01T10:01:00+02:00,HTTP request,GET https://example.test/a,query,notes",
        "200 0.1 140",
        f"{PIN}  reports/sub/file",
        "2026-01-01T10:01:35+02:00 2026-01-01T08:01:35+00:00 R1-0022 summary",
    ))+"\r\n").encode("utf-8-sig")


def registers(text="P-0002 — отец P-0001", summary="P-0001 — сын P-0002"):
    files = {
        "person-register.csv": "person_id,preferred_label\nP-0001,Младший\nP-0002,Старший\n",
        "relationship-register.csv": ("relationship_id,person_a_id,person_b_id,relationship_type,"
                                      "claim_ids,supporting_artifact_ids,status\n"
                                      "R1,P-0002,P-0001,father,C1,A1,single-source\n"),
        "claims-register.csv": ("claim_id,subject_person_ids,claim_text,status,confidence,artifact_ids,"
                                "contradicting_artifact_ids\n"
                                f'C1,P-0001;P-0002,"{text}",hypothesis,low,A1,\n'),
        "artifact-register.csv": ("artifact_id,source_title,archival_reference,record_date,person_ids,status,"
                                  "summary,related_claim_ids\n"
                                  f'A1,PRIVATE,X,1900,P-0002;P-0001,ok,"{summary}",C1\n'),
    }
    return {key:value.replace("\n","\r\n").encode("utf-8-sig") for key,value in files.items()}


def partial(text="Пётр Иванов указан отцом Фёдора в записи № 23",summary="Акт № 23"):
    files = registers(text,summary)
    name = "person-register.csv"
    files[name] = files[name].decode("utf-8-sig").replace("Старший","Пётр Иванов").replace(
        "Младший","Фёдор Иванов").encode("utf-8-sig")
    return files


class History(unittest.TestCase):
    def test_closed_mixed_session(self):
        raw = mixed()
        item, = history.analyze({LOG:raw})["sessions"]
        self.assertEqual(item["lines"],list(range(1,9)))
        self.assertEqual(item["started_at"],"2026-01-01T10:00:00+02:00")
        self.assertEqual(item["ended_utc"],"2026-01-01T08:01:35Z")
        self.assertEqual(item["negative_lines"],[4])
        self.assertEqual(item["technical_failure_lines"],[2,3])
        self.assertEqual(item["events"][5]["bytes"],140)
        self.assertEqual(item["sha256"],sha256(raw).hexdigest())
        self.assertNotIn("reports/sub/file",str(item))
        self.assertNotIn("example.test",str(item))
        self.assertEqual(history.detail({LOG:raw},item["id"])["expected_responses"][0]["path"],"reports/sub/file")

    def test_access_denial_overrides_zero_results_in_outcome_not_query(self):
        raw=mixed().decode()
        for warning in ("429 Too Many Requests","403 Forbidden","CAPTCHA","HTTP 200 then HTTP 429",
                        "ошибка соединения","доступ ограничен","HTTP/1.1 503","HTTP 302"):
            result,=history.analyze({LOG:raw.replace("other information",warning).encode()})["sessions"]
            self.assertNotIn(4,result["negative_lines"],warning)
            if warning!="HTTP 302":
                self.assertIn(4,result["technical_failure_lines"],warning)
            normal,=history.analyze({LOG:raw.replace("search,",warning+",").encode()})["sessions"]
            self.assertIn(4,normal["negative_lines"],warning)

    def test_mixed_needs_matching_bookends(self):
        localized = mixed().decode().replace("R1-0022 summary","Р1-0022 итог").replace(
            "0 результатов","0 search results")
        session, = history.analyze({LOG:localized.encode()})["sessions"]
        self.assertEqual(session["negative_lines"],[4])
        self.assertEqual(session["technical_failure_lines"],[2,3])
        raw = mixed()
        for broken in (raw.replace(b"R1-0022 summary",b"R1-0023 summary"),
                       raw.replace(b"R1-0022 summary",b"R1-0022 R1-0033 summary"),
                       raw.replace(b"R1-0022 summary",b"summary"),
                       raw.replace(b"R1-0022,query",b"R1-0023,query"),
                       raw.replace(b"R1-0022,open",b"OTHER,open"),
                       raw.replace(b"08:01:35",b"08:01:36"),
                       raw.replace(b"10:00:44",b"10:00:09"),
                       raw.replace(b"44+02:00",b"44+03:00"),
                       raw.replace(b"44+02:00",b"44+25:00"),
                       raw.replace(b"01-01T10:01:00",b"01-02T10:01:00"),
                       raw.replace(b"000 0.02 0",b"\r\n000 0.02 0"),
                       b"\r\n".join(raw.splitlines()[:-1])):
            with self.subTest(data=broken):
                sessions = history.analyze({LOG:broken})["sessions"]
                self.assertFalse(any(1 in s["lines"] and 7 in s["lines"] for s in sessions))

    def test_mixed_no_negatives_from_query_or_failure(self):
        raw = mixed().decode("utf-8-sig").replace("search,0 результатов","0 результатов,unknown")
        raw = raw.replace(",query,notes",",0 результатов,notes")
        item, = history.analyze({LOG:raw.encode()})["sessions"]
        self.assertEqual(item["negative_lines"],[])
        raw = mixed().replace(b"other information",b"HTTP 000")
        item, = history.analyze({LOG:raw})["sessions"]
        self.assertEqual(item["negative_lines"],[])
        self.assertIn(4,item["technical_failure_lines"])

    def test_bulk_details_and_query_signatures(self):
        raw = mixed()
        second = raw.decode("utf-8-sig").replace("R1-0022","R1-0033").replace(
            "example.test,search","EXAMPLE.TEST,  SEARCH ").replace("other information","1840-1860")
        files = {LOG:raw+second.encode(),**registers()}
        public,responses = history.analyze_with_responses(files)
        self.assertEqual(public,history.analyze(files))
        first,last = public["sessions"]
        self.assertEqual(set(responses),{"session-1","session-9"})
        for item in public["sessions"]:
            self.assertEqual(responses[item["id"]],history.detail(files,item["id"])["expected_responses"])
            self.assertEqual([e["line"]-item["lines"][0] for e in item["events"] if "query_sha256" in e],[0,3,4])
        a,b = first["events"][3],last["events"][3]
        self.assertRegex(a["query_sha256"],r"^[a-f0-9]{64}$")
        self.assertEqual(a["query_sha256"],b["query_sha256"])
        self.assertNotEqual(a["scope_sha256"],b["scope_sha256"])
        for replacement in (b"example.test,search 1855",b"other.test,search"):
            altered, = history.analyze({LOG:raw.replace(b"example.test,search",replacement)})["sessions"]
            self.assertNotEqual(a["query_sha256"],altered["events"][3]["query_sha256"])
        for private in ("example.test","PRIVATE","1840-1860","reports/sub/file","R1-0033"):
            self.assertNotIn(private,str(public))

    def test_fragment_provenance(self):
        raw = journal()
        report = history.analyze({LOG:raw})
        session, = report["sessions"]
        self.assertEqual(session["id"], "session-1")
        self.assertEqual(session["lines"], list(range(1,9)))
        self.assertEqual(session["input_sha256"], sha256(raw).hexdigest())
        self.assertEqual(session["sha256"], sha256(raw).hexdigest())
        self.assertEqual(session["negative_lines"], [4])
        self.assertEqual(session["technical_failure_lines"], [2,3])
        self.assertEqual(session["events"][5]["bytes"], 42600)
        self.assertEqual(session["timezone"], "+03:00")
        self.assertEqual(session["started_at"], START)
        self.assertEqual(session["ended_utc"], UTC)
        self.assertTrue(session["time_consistent"])
        self.assertFalse(report["coverage_inferred"] or report["kinship_verified"])
        for value in ("PRIVATE","R2-0042",PIN,"resource","operator"):
            self.assertNotIn(value, json.dumps(report))
        item = history.detail({LOG:raw},session["id"])
        response, = item["expected_responses"]
        self.assertEqual((response["sha256"],response["path"]), (PIN,"local/PRIVATE.txt"))
        self.assertFalse(response["verified"])
        self.assertNotIn("query, PRIVATE",str(item))

    def test_session_boundaries(self):
        first = journal(opening="resource")
        second = journal("R2-0043","R2-0043").decode("utf-8-sig").encode()
        sessions = history.analyze({LOG:first+second})["sessions"]
        self.assertEqual([s["lines"] for s in sessions], [list(range(1,9)),list(range(9,17))])
        self.assertEqual(sessions[1]["sha256"], sha256(second).hexdigest())
        for broken in (journal(closing="R2-0044"),
                       journal().replace(b"07:00:00Z",b"06:59:00Z"),
                       journal().replace(b"000 0.000 0",b"opaque unrelated row"),
                       journal().replace(b"000 0.000 0",b"\r\n000 0.000 0"),
                       journal().replace(
                           b"2026-01-01T10:00:00+03:00,resource,", b"2026-01-02T10:00:00+03:00,resource,",1)):
            with self.subTest(broken=broken):
                result = history.analyze({LOG:broken})
                self.assertFalse(any(1 in s["lines"] and 8 in s["lines"] for s in result["sessions"]))
        mismatch = history.analyze({LOG:journal().replace(b"07:00:00Z",b"06:59:00Z")})
        self.assertFalse(mismatch["sessions"][-1]["time_consistent"])

    def test_action_and_unparsed(self):
        raw = (f'{START},R2-0131,open,Codex,ru,https://example.invalid/,"query, x",GET\r\n'
               "HTTP 000\r\nDNS failed\r\nHTTP 200\r\n").encode()
        session, = history.analyze({LOG:raw})["sessions"]
        self.assertEqual(session["lines"], [1,2,3,4])
        self.assertEqual(session["technical_failure_lines"], [2,3])
        self.assertEqual(session["negative_lines"], [])
        self.assertEqual(session["events"][3]["kind"], "http_response")

    def test_multiline_records_keep_physical_bytes(self):
        for line in (f'{START},R2-0131,open,Codex,ru,https://example.invalid/,"query,\r\n x",GET\r\n',
                     f'{START},resource,"query,\r\n x",negative\r\n'):
            with self.subTest(line=line):
                raw = (line+"HTTP 000\r\n").encode("utf-8-sig")
                session, = history.analyze({LOG:raw})["sessions"]
                self.assertEqual(session["sha256"],sha256(raw).hexdigest())
                self.assertEqual(session["lines"], [1,2,3])
                self.assertEqual([e["line"] for e in session["events"]],[2,3])

    def test_query_time_is_not_a_summary(self):
        raw = f"{START},resource,{START},DNS OK".encode()
        session, = history.analyze({LOG:raw})["sessions"]
        self.assertIsNone(session["ended_at"])
        self.assertEqual(session["events"][0]["kind"], "query")
        self.assertEqual(session["technical_failure_lines"], [])

    def test_equal_times_alone_do_not_join_queries(self):
        raw = (f"{START},resource,term,DNS resolution failure\n"
               f"{START},other,term,negative\n").encode()
        first,second = history.analyze({LOG:raw})["sessions"]
        self.assertEqual((first["technical_failure_lines"],second["negative_lines"]),([1],[2]))

    def test_converted_download_is_only_activity(self):
        raw = (f"{START},ru,https://example.invalid/,negative\r\n"
               "200 0.001 23\r\n").encode()
        item, = history.analyze({LOG:raw})["sessions"]
        self.assertEqual([e["kind"] for e in item["events"]],["download","http_response"])
        self.assertFalse(item["negative_lines"])

    def test_no_trust_in_paths_queries_or_transport_codes(self):
        raw = journal().replace(b"local/PRIVATE.txt",b"../PRIVATE").replace(
            "не найдено".encode(), b"HTTP 404 not found")
        report = history.detail({LOG:raw},"session-1")
        self.assertIsNone(report["expected_responses"][0]["path"])
        self.assertFalse(report["negative_lines"])
        self.assertEqual(report["technical_failure_lines"], [2,3,4])
        self.assertNotIn("../",str(report))
        self.assertFalse(history.analyze({LOG:b"\xff"})["sessions"])
        self.assertFalse(history.analyze({LOG:b"search_id,timestamp,target_person_ids,research_goal,"
                                             b"result_status,artifact_ids\nS1,0,P1,test,negative,\n"})["sessions"])
        with self.assertRaises(ValueError):
            history.detail({LOG:raw},"session-2")

    def test_direction(self):
        for text,summary,parent in (("P-0002 — отец P-0001","P-0001 сын P-0002","A"),
                                    ("Старший — отец Младший","", "A"),
                                    ("P-0002 is the son of P-0001","", "B"),
                                    ("Родство","Отец P-0001 — P-0002","A"),
                                    ("P-0001 is the father of P-0002","P-0002 — дочь P-0001","B")):
            with self.subTest(text=text):
                files = registers(text,summary)
                before = files.copy()
                relation, = history.analyze(files)["relationships"]
                self.assertEqual((relation["decision"],relation["parent"]), ("candidate",parent))
                self.assertEqual((relation["line"],relation["relationship_id"]), (2,"R1"))
                self.assertEqual((relation["claim_lines"],relation["artifact_lines"]), ([2],[2]))
                self.assertNotIn("PRIVATE",str(relation))
                self.assertNotIn("Старший",str(relation))
                self.assertFalse(relation["kinship_verified"] or relation["confidence_changed"])
                self.assertEqual(history.detail(files,"R1"),history.detail(files,relation["id"]))
                self.assertEqual(files,before)

    def test_replaced_reading_is_not_a_relationship_assertion(self):
        annotation = "Human reading (check uncertainty in krk_review): older note\nP-0002 отец P-0001"
        for prefix in ("","Earlier extract. "):
            relation, = history.analyze(registers("Родство",prefix+annotation))["relationships"]
            self.assertEqual((relation["decision"],relation["parent"]),("open",None))
        preserved, = history.analyze(registers("Родство","P-0002 отец P-0001 "+annotation))["relationships"]
        self.assertEqual(preserved["parent"],"A")

    def test_role_conflicts_require_review_even_with_same_direction(self):
        for claim,summary in (("P-0002 — мать P-0001","Источник"),
                              ("P-0002 отец P-0001","Мать P-0001 — P-0002"),
                              ("P-0002 is the mother of P-0001","P-0001 child of P-0002"),
                              ("P-0002 отец P-0001","P-0001 дочь P-0002; P-0001 сын P-0002")):
            with self.subTest(claim=claim,summary=summary):
                result,=history.analyze(registers(claim,summary))["relationships"]
                self.assertEqual((result["decision"],result["parent"]),("conflict",None))
                self.assertIn("inconsistent_role",result["reasons"])

    def test_conflict_or_missing_basis(self):
        files = registers(summary="P-0001 — отец P-0002")
        relation, = history.analyze(files)["relationships"]
        self.assertEqual((relation["decision"],relation["parent"]), ("conflict",None))
        denied, = history.analyze(registers(summary="P-0002 не отец P-0001"))["relationships"]
        self.assertEqual((denied["decision"],denied["parent"]),("conflict",None))
        for text in ("P-0002 and P-0001", "P-0002 не отец P-0001", "P-0002 отец P-00010",
                     "P-0002 отец P-0001?", "P-0002 could be the father of P-0001"):
            with self.subTest(text=text):
                relation, = history.analyze(registers(text,""))["relationships"]
                self.assertEqual((relation["decision"],relation["parent"]), ("open",None))
        for key,old,new in (("claims",b",low,A1,",b",low,A1,A1"),("claims",b"hypothesis",b"refuted"),
                            ("claims",b"P-0001;P-0002",b"P-0001"),("claims",b",low,A1,",b",low,A2,"),
                            ("artifact",b",ok,",b",lead-only,"),("artifact",b",ok,",b",disputed,"),
                            ("relationship",b"single-source",b"rejected")):
            with self.subTest(key=key,new=new):
                files = registers()
                name = key+"-register.csv"
                files[name] = files[name].replace(old,new)
                relation, = history.analyze(files)["relationships"]
                self.assertIsNone(relation["parent"])

    def test_unrelated_or_ambiguous_names(self):
        files = registers("Старший — отец Младший","")
        files["person-register.csv"] += "P-0003,Младший\r\n".encode()
        item, = history.analyze(files)["relationships"]
        self.assertEqual(item["decision"],"open")
        files["relationship-register.csv"] = files["relationship-register.csv"].replace(b",father,",b",father-of,")
        self.assertEqual(history.analyze(files)["relationships"], [])

    def test_disputed_and_unlinked_artifacts(self):
        files = registers()
        sources = "artifact-register.csv"
        rel = "relationship-register.csv"
        files[sources] = files[sources].replace(b",ok,",b",disputed,")
        dispute, = history.analyze(files)["relationships"]
        self.assertEqual((dispute["decision"],dispute["parent"]),("conflict",None))
        files = registers()
        files[rel] = files[rel].replace(b",A1,",b",A1;A2,")
        files[sources] += "A2,PRIVATE,Y,1900,P-0002;P-0001,ok,P-0001 отец P-0002,\r\n".encode()
        unsupported, = history.analyze(files)["relationships"]
        self.assertIsNone(unsupported["parent"])

    def test_full_label_suggests_only_with_joint_anchors(self):
        files=partial("Пётр Иванов указан отцом Фёдора1870 в семейной истории")
        name="artifact-register.csv"
        files[name]=files[name].replace(b"P-0002;P-0001",b"")
        item,=history.analyze(files)["relationships"]
        self.assertEqual(item["claim_parent_wording"],"A")
        self.assertTrue(item["needs_explicit_confirmation"])
        self.assertIsNone(item["parent"])
        for text,summary,side in (("Пётр Иванов указан отцом Фёдора в записи № 23","Акт № 23","A"),
                                  ("Родство","Фёдор Иванов указан отцом Петра в записи","B")):
            files = partial(text,summary)
            item, = history.analyze(files)["relationships"]
            self.assertEqual((item["decision"],item["suggested_parent"]),("suggestion",side))
            self.assertIsNone(item["parent"])
            self.assertTrue(item["needs_explicit_confirmation"])
            self.assertFalse(item["kinship_verified"] or item["confidence_changed"])
            self.assertNotIn("Иванов",str(item))
        item, = history.analyze(partial("Пётр Иванов указан отцом Фёдор Иванов"))["relationships"]
        self.assertEqual((item["decision"],item["parent"]),("candidate","A"))

    def test_no_guess_from_partial_label_or_tentative_predicate(self):
        for text in ("Иванов указан отцом Фёдора","Пётр указан отцом Фёдора",
                     "Пётр Иванов не указан отцом Фёдора","Пётр Иванов указан отцом Фёдора?",
                     "Пётр Иванов предположительно указан отцом Фёдора",
                     "Пётр Иванов указан отцом Фёдора или Николая",
                     "Пётр Иванов указан отцом Фёдора в записи под сомнением",
                     "Пётр Иванов указан отцом Фёдора Петрова",
                     "Пётр Иванов указан отцом Фёдора в записи, но это опровергнуто",
                     "Пётр Иванов указан отцом Фёдора и Семёна"):
            with self.subTest(text=text):
                item, = history.analyze(partial(text))["relationships"]
                self.assertEqual(item["decision"],"open")
                self.assertIsNone(item.get("suggested_parent"))
        for people in (b"",b"P-0002",b"P-0002;P-0001;P-0003"):
            files = partial()
            name = "artifact-register.csv"
            files[name] = files[name].replace(b"P-0002;P-0001",people)
            item, = history.analyze(files)["relationships"]
            self.assertEqual(item["decision"],"open")
        files = partial()
        files["person-register.csv"] += "P-0003,Пётр Иванов\r\n".encode()
        item, = history.analyze(files)["relationships"]
        self.assertEqual(item["decision"],"open")
        for summary in ("Фёдор Иванов указан отцом Петра","P-0001 отец P-0002"):
            item, = history.analyze(partial(summary=summary))["relationships"]
            self.assertEqual(item["decision"],"conflict")
            self.assertIsNone(item.get("suggested_parent"))


if __name__=="__main__":
    unittest.main()
