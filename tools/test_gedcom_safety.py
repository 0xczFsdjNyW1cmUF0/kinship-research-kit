"""Synthetic GEDCOM fixtures."""
import ast, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class Safety(unittest.TestCase):
    def validate(self,body):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fixture.ged'
            p.write_text(body)
            return subprocess.run([sys.executable,'-IB',ROOT/'tools/validate_gedcom.py',p],capture_output=True).returncode
    def test_family_conflicts(self):
        for row in ['1 WIFE @I1@','1 HUSB @I1@','1 CHIL @I2@']:
            with self.subTest(row=row):
                self.assertEqual(self.validate('0 HEAD\n0 @I1@ INDI\n1 FAMS @F@\n0 @I2@ INDI\n1 FAMC @F@\n0 @F@ FAM\n1 HUSB @I1@\n1 CHIL @I2@\n'+row+'\n0 TRLR'),1)
        self.assertEqual(self.validate('0 HEAD\n0 @A@ INDI\n1 FAMS @F@\n0 @B@ INDI\n1 FAMS @F@\n0 @F@ FAM\n1 HUSB @A@\n1 HUSB @B@\n0 TRLR'),1)
    def test_cycle(self):
        self.assertEqual(self.validate('0 HEAD\n0 @A@ INDI\n1 FAMS @F@\n1 FAMC @G@\n0 @B@ INDI\n1 FAMC @F@\n1 FAMS @G@\n0 @F@ FAM\n1 HUSB @A@\n1 CHIL @B@\n0 @G@ FAM\n1 WIFE @B@\n1 CHIL @A@\n0 TRLR'),1)
    def test_event_missing_child(self):
        self.assertEqual(self.validate('0 HEAD\n0 @A@ INDI\n1 BIRT\n2 FAMC @F@\n0 @B@ INDI\n1 FAMS @F@\n0 @F@ FAM\n1 WIFE @B@\n0 TRLR'),1)
    def test_bad_pointer_and_spacing(self):
        for row in ['1 FAMC @F999','0  @I1@ INDI','1  FAMS @F1@\n0 @F1@ FAM','1 SOUR @A-9999','1 FAMC plain','1 FAMS @F1@ garbage','0 @Family@ FAM\n1 HUSB @I1@']:
            with self.subTest(row=row):
                self.assertEqual(self.validate('0 HEAD\n0 @I1@ INDI\n'+row+'\n0 TRLR'),1)
    def test_custom_refs(self):
        self.assertEqual(self.validate('0 HEAD\n0 @P-1@ INDI\n1 FAMS @Family@\n0 @Family@ FAM\n1 HUSB @P-1@\n0 TRLR'),0)
    def test_nested_links(self):
        for row in ['2 FAMS @Family@','1 NAME X\n2 FAMS @Family@','2 NAME X','1 NAME X\n2 FAMC @Family@']:
            with self.subTest(row=row):
                self.assertEqual(self.validate('0 HEAD\n0 @I1@ INDI\n'+row+'\n0 @I2@ INDI\n1 FAMS @Family@\n0 @Family@ FAM\n1 HUSB @I2@\n0 TRLR'),1)
    def test_nested_cardinality(self):
        base='0 HEAD\n0 @C@ INDI\n1 FAMC @F@\n1 BIRT\n2 FAMC @F@\n{}0 @F@ FAM\n1 CHIL @C@\n{}0 TRLR'
        self.assertEqual(self.validate(base.format('1 CHR\n2 FAMC @F@\n','1 EVEN\n2 WIFE\n3 AGE 22\n')),0)
        for child,family in [('2 FAMC @F@\n',''),('','1 NOTE text\n2 HUSB\n'),('','1 MARR\n2 WIFE\n2 WIFE\n')]:
            with self.subTest(child=child,family=family):
                self.assertEqual(self.validate(base.format(child,family)),1)
    def test_event_details(self):
        self.assertEqual(self.validate('0 HEAD\n0 @P@ INDI\n1 FAMS @Family@\n0 @C@ INDI\n1 FAMC @Family@\n1 BIRT\n2 FAMC @Family@\n0 @Family@ FAM\n1 HUSB @P@\n1 CHIL @C@\n1 MARR\n2 HUSB\n3 AGE 24\n0 TRLR'),0)
    def test_self_parent(self):
        self.assertEqual(self.validate('0 HEAD\n0 @I1@ INDI\n1 FAMS @F1@\n1 FAMC @F1@\n0 @F1@ FAM\n1 HUSB @I1@\n1 CHIL @I1@\n0 TRLR'),1)
    def test_no_recycled_suggestion(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fixture.ged'
            p.write_text('0 HEAD\n0 @I41@ INDI\n0 TRLR')
            out=subprocess.check_output([sys.executable,'-IB',ROOT/'tools/validate_gedcom.py',p],text=True)
            self.assertNotIn('I42',out)
            self.assertNotIn('Следующие свободные',out)
    def test_structure(self):
        for text in ('','0 HEAD\n0 TRLR','0 @I1@ INDI\n0 TRLR','0 HEAD\n0 @I1@ INDI','0 HEAD\n0 @I1@ INDI\n0 TRLR\n0 TRLR'):
            with self.subTest(text=text):self.assertEqual(self.validate(text),1)
    def test_missing_source(self):
        self.assertEqual(self.validate('0 HEAD\n0 @I1@ INDI\n1 BIRT\n2 SOUR @A-9999@\n0 TRLR'),1)
    def test_source_type(self):
        self.assertEqual(self.validate('0 HEAD\n0 @I1@ INDI\n1 SOUR @I1@\n0 TRLR'),1)
    def test_valid(self):
        self.assertEqual(self.validate('\ufeff0 HEAD\n0 @I1@ INDI\n1 NOTE text @unrelated@\n1 SOUR @A-0001@\n0 @A-0001@ SOUR\n0 TRLR\n'),0)
