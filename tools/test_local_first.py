"""Synthetic local evidence, membership, hash and search-link checks."""
from hashlib import sha256
import json
import unittest

import test_review


class LocalFirst(unittest.TestCase):
    setUp = test_review.Review.setUp
    cli = test_review.Review.cli
    report = test_review.Review.report
    manifest = test_review.Review.manifest
    copy = test_review.Review.copy
    write = test_review.Review.write

    def lookup(self,*args,profile=False,rc=0):
        raw = self.cli("local-first",*args,"--json",profile=profile,rc=rc)
        if not rc:
            return json.loads(raw)

    def test_links_and_limits(self):
        self.write(self.card)
        result = self.lookup("--claim","C1","--limit","1")
        self.assertEqual(result["counts"]["subjects"],2)
        self.assertEqual(result["next_offset"],1)
        self.assertEqual(result["confirmed_searches"][0]["people"],["P1"])
        self.assertEqual(result["unconfirmed_searches"][0]["id"],"S1")
        self.assertEqual(result["unconfirmed_searches"][0]["coverage"],"unknown")
        self.assertFalse(result["coverage_complete"])
        self.assertFalse(result["authorized"])
        self.assertFalse(result["kinship_verified"])
        self.assertEqual(self.lookup("--with-document")["state"],"no_hash_matched_claim")
        page = self.lookup("--claim","C1","--limit","1","--offset","1",profile=True)
        self.assertEqual(page["subjects"],["P2"])
        self.assertIsNone(page["next_offset"])
        self.lookup("--claim","C1","--limit","0",rc=1)
        self.lookup("--claim","missing",rc=1)
        self.lookup("--claim","C1","--with-document",rc=2)

    def test_hash_and_drift(self):
        data = b"fictional note"
        digest = sha256(data).hexdigest()
        outside = self.home/"outside.md"
        outside.write_bytes(b"unmanaged")
        reg = self.home/"source"
        (reg/"sources").mkdir()
        (reg/"sources/note.md").write_bytes(data)
        (reg/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,local_path,sha256,independence_group\n"
            f"A1,Doc,X,1900,P1,ok,../outside.md,{digest},G1\n"
            f"A2,Copy,X,1900,P1,ok,sources/note.md,{digest},G1\n"
            f"A3,Other,Y,1900,P2,ok,sources/note.md,{'0'*64},G2\n")
        claims = reg/"claims-register.csv"
        claims.write_bytes(claims.read_bytes().replace(b"low,A1,",b"low,A1;A2,A3"))
        log = reg/"search-log.csv"
        log.write_bytes(log.read_bytes().replace(b"P1,Demo,negative,",b",Demo,negative,A1"))
        self.work = self.home/"new"
        self.profile.write_text(json.dumps({"workspace":str(self.work)}))
        inspected = json.loads(self.cli("case","inspect",reg,"--json"))
        self.cli("case","import",reg,inspected["sha256"])
        path = self.work/"sources/note.md"
        result = self.lookup("--with-document",profile=True)
        self.assertEqual(result,self.lookup("--claim","C1"))
        self.assertEqual(result["declared_support_groups"],1)
        self.assertFalse(result["independence_verified"])
        self.assertEqual(result["support"][0]["example_match"],"sources/note.md")
        self.assertEqual(result["support"][0]["named_files"],[])
        self.assertEqual(result["against"][0]["hash_state"],"conflict")
        self.assertEqual(result["next_step"],"verify_artifact_hash")
        self.assertEqual(result["unconfirmed_searches"][0]["shared_artifacts"],["A1"])
        self.assertEqual(result["unconfirmed_searches"][0]["people"],[])
        path.write_bytes(b"changed")
        self.lookup("--claim","C1",rc=1)

    def test_isolation_and_review(self):
        import shutil
        body = b"\x89PNG\r\n\x1a\nsynthetic only"
        digest = sha256(body).hexdigest()
        source = self.home/"source"
        (source/"artifact-register.csv").write_text(
            "artifact_id,source_title,archival_reference,record_date,person_ids,status,sha256\n"
            f"A1,Doc,X,1900,P1,ok,{digest}\n")
        self.work = self.home/"fresh"
        inspected = json.loads(self.cli("case","inspect",source,"--json"))
        self.cli("case","import",source,inspected["sha256"])
        other = self.work/"other"
        shutil.copytree(source,other/"registers")
        (other/"secret.jpg").write_bytes(body)
        (self.work/"token=fictional.jpg").write_bytes(body)
        result = self.lookup("--with-document")
        self.assertEqual(result["state"],"no_hash_matched_claim")
        self.assertEqual(result["inventory_count"],0)
        self.assertGreater(result["redacted"],0)
        (self.work/"page.png").write_bytes(body)
        self.cli("scan-review","flag","page.png",digest,"--resource","demo",
                 "--locator","Volume 1","--range","11","--author","writer","--json",data="unclear")
        result = self.lookup("--with-document")
        self.assertEqual(result["next_step"],"human_scan_review")
        self.assertEqual(result["scan_holds"][0]["status"],"pending")
