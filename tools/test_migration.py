"""Regression for historical, inert temporary notes."""
from pathlib import Path
import runpy,unittest
class Notes(unittest.TestCase):
 def test_archived_only(self):
  r=runpy.run_path(str(Path(__file__).with_name('research.py')))
  key='context/work-tmp/analysis/file.md'
  self.assertFalse(r['historical'](key))
  r['historical'].__globals__['ARCHIVE_SIGNATURE']='a'*64
  self.assertTrue(r['historical'](key))
  self.assertFalse(r['eligible'](key))
  for k in ('/work-tmp/file.md','work-tmp/../file.md','work-tmp/.git/file.md','work-tmp/a.py'):
   self.assertFalse(r['historical'](k))

import csv,io,json
boundary=runpy.run_path(str(Path(__file__).with_name('boundary.py')))
class Register(unittest.TestCase):
 def convert(self,rows):
  f=io.StringIO(newline='')
  csv.writer(f).writerows([boundary['SEARCH_HEADER'],*rows])
  raw=f.getvalue().encode()
  result=boundary['normalize_search'](raw)
  list(boundary['register_rows']('search',result))
  mapped=list(csv.DictReader(io.StringIO(result.decode(),newline='')))
  self.assertEqual([json.loads(r['original_columns_json']) for r in mapped],rows)
  return mapped
 def test_variants(self):
  base=['A','2020-01-02','Topic']
  rows=[base+['source','query','3','','summary','','x'],
        base+['multi,\nline','closed-negative','https://example.invalid/'],
        base+['source','42','','summary','next','x'],
        base+['source','query','','','summary','','folder/ (x',' y',' z)'],
        base+['capture','search-log','repository','','1900','place','en','','name','summary',
              'agent-capture','direct','ocr-sweep','group','clear','','','','reviewed']]
  a,b,c,d,e=self.convert(rows)
  self.assertEqual(a['query_description'],'query')
  self.assertEqual(b['legacy_status'],'closed-negative')
  self.assertEqual(b['databases'],rows[1][-1])
  self.assertEqual(b['result_summary'],rows[1][3])
  self.assertEqual((c['query_description'],c['hits']),('','42'))
  self.assertEqual(d['files'],'folder/ (x, y, z)')
  self.assertEqual((e['result_summary'],e['databases'],e['legacy_status']),('summary','repository','reviewed'))
  self.assertEqual(e['relevant_ids'],'')
  self.assertEqual(len({x['migration_row'] for x in (a,b,c,d,e)}),5)
 def test_ambiguous(self):
  for row in (['x']*6,['x']*9,['x']*12,['x']*22,['x']*11,['x']*9+['\0']):
   with self.subTest(n=len(row)),self.assertRaises(ValueError):self.convert([row])
 def test_bad_header(self):
  with self.assertRaises(ValueError):boundary['normalize_search'](b'unknown,header\n')

class ConversionCLI(unittest.TestCase):
 def setUp(self):
  from test_platforms import isolate_skill_home
  isolate_skill_home(self)
 def test_both_modes_and_refusals(self):
  import subprocess,tempfile,hashlib,sys
  tool=Path(__file__).resolve().parents[1]/'toolkit.py'
  with tempfile.TemporaryDirectory() as tmp:
   home=Path(tmp).resolve()
   root=home/'case'
   profile=home/'profile.json'
   profile.write_text(json.dumps({'workspace':str(root)}))
   profile.chmod(0o600)
   def run(flag,*args,ok=True):
    result=subprocess.run([sys.executable,'-IB',str(tool),flag,str(root if flag=='--workspace' else profile),*args],capture_output=True)
    self.assertEqual(result.returncode==0,ok,result.stderr)
   run('--workspace','init')
   path=root/'legacy-search.csv'
   data=(','.join(boundary['SEARCH_HEADER'])+'\nA,date,topic,result,closed-partial,https://example.invalid/\n').encode()
   path.write_bytes(data)
   path.chmod(0o600)
   digest=hashlib.sha256(data).hexdigest()
   out=root/'normalized-search.csv'
   run('--profile','normalize-search','0'*64,ok=False)
   self.assertFalse(out.exists())
   run('--profile','normalize-search',digest)
   first=out.read_bytes()
   run('--workspace','normalize-search',digest,ok=False)
   self.assertEqual(first,out.read_bytes())
   out.unlink()
   run('--workspace','normalize-search',digest)
   self.assertEqual(first,out.read_bytes())
   self.assertEqual(path.read_bytes(),data)

class InstalledRoles(unittest.TestCase):
 def test_only_exact_installed_roles(self):
  r=runpy.run_path(str(Path(__file__).with_name('research.py')))
  role='.zcode/agents/researcher.md'
  self.assertFalse(r['installed_role'](role,set()))
  r['historical'].__globals__['ARCHIVE_SIGNATURE']='a'*64
  self.assertTrue(r['installed_role'](role,set()))
  self.assertFalse(r['eligible'](role))
  for path in ('.zcode/agents/extra.md','work-tmp/test.md','.zcode/../agents/researcher.md','.other/agents/researcher.md'):
   self.assertFalse(r['installed_role'](path,set()))
  self.assertFalse(r['installed_role'](role,{role}))

class Collection(unittest.TestCase):
 def setUp(self):
  from test_platforms import isolate_skill_home
  isolate_skill_home(self)
 def test_nested_library(self):
  import tempfile,subprocess,sys
  with tempfile.TemporaryDirectory() as tmp:
   home=Path(tmp).resolve()
   root=home/'case'
   cmd=[sys.executable,'-IB',str(Path(__file__).resolve().parents[1]/'toolkit.py'),'--workspace',str(root)]
   subprocess.run(cmd+['init'],check=True,capture_output=True)
   rules=home/'rules.json'
   rules.write_text('{}')
   rules.chmod(0o600)
   folder=root/'old'/'library'
   folder.mkdir(parents=True)
   folder.parent.chmod(0o700)
   folder.chmod(0o700)
   (folder/'A').mkdir(mode=0o700)
   (folder/'A/txt').mkdir(mode=0o700)
   sample=folder/'A/txt/1900_sample_id.txt'
   sample.write_text('sample')
   sample.chmod(0o600)
   (root/'linked').symlink_to(folder)
   for key in ('../case/old/library','.research-store','linked',str(folder),'old/library'):
    result=subprocess.run(cmd+['library','inventory',str(rules),'--collection',key],capture_output=True)
    self.assertEqual(result.returncode==0,key=='old/library',result.stderr)
   self.assertTrue((folder/'catalog'/'snapshots').is_dir())

class LivePolicy(unittest.TestCase):
    def test_fix7_installed_set(self):
        import hashlib, tempfile
        with tempfile.TemporaryDirectory() as work:
            root=Path(work).resolve()
            policy=runpy.run_path(str(Path(__file__).with_name('research.py')),
                                  init_globals={'WORKSPACE':root})
            check=policy['check_inert_paths']
            check.__globals__['ARCHIVE_SIGNATURE']='a'*64
            roles=policy['ROLES']
            files={name:hashlib.sha256(b'fixed').hexdigest() for name in roles}
            check(files,roles,set())
            for key in roles:
                p=root/key
                p.parent.mkdir(parents=True,exist_ok=True)
                p.parent.parent.chmod(0o700)
                p.parent.chmod(0o700)
                p.write_bytes(b'fixed')
                p.chmod(0o600)
            self.assertEqual(check(files,roles,set()),roles)
            with self.assertRaises(ValueError):check(files,roles,{key})
            p.write_bytes(b'changed')
            with self.assertRaises(ValueError):check(files,roles,set())
            p.unlink()
            with self.assertRaises(ValueError):check(files,roles,set())
            p.symlink_to(root/next(x for x in roles if x!=key))
            with self.assertRaises((ValueError,OSError)):check(files,roles,set())
