"""Private MCP stdio transport contract with synthetic cases."""
import json
from contextlib import contextmanager
from hashlib import sha256
import runpy
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch
import test_case


class PageContract(unittest.TestCase):
    def test_scoped_cursors(self):
        load = runpy.run_path(str(test_case.CODE/"toolkit.py"))["load"]
        r = load("research",test_case.CODE)
        text = "one"*400
        scope = ("workspace","claim","one",320)
        def part(scope,cursor=None):
            return json.loads(r.context_page(text,7,320,cursor,False,scope=scope))
        token = part(scope)["next_cursor"]
        self.assertTrue(part(scope,token)["content"])
        for i,replacement in enumerate(("other","person","two",321)):
            other = list(scope)
            other[i] = replacement
            with self.subTest(field=i), self.assertRaises(ValueError):
                part(tuple(other),token)
        with self.assertRaises(ValueError):
            r.context_page(text,7,320,token,False)

    def test_continuation_checks_live_state_and_closes_on_drift(self):
        load = runpy.run_path(str(test_case.CODE/"toolkit.py"))["load"]
        mcp = load("local_mcp",test_case.CODE)
        r = Mock()
        r.workspace_id.return_value = "workspace"
        r.session_stamp.return_value = [1]
        r.revision.return_value = 7
        r.verify_snapshot.return_value = ({},set())
        r.verify_documents.return_value = {"x.md":"a"*64}
        r.archived_paths.return_value = set()
        r.context_page = load("research",test_case.CODE).context_page
        app = Mock()
        app.load.return_value.Snapshot.return_value.claim.return_value = {"fact":"a"*1200}
        args = dict(id="one",budget=320)
        with mcp.Pages(r,app,"workspace") as pages:
            def read():
                result = mcp.call(dict(name="claim",arguments=args),pages)
                return json.loads(result["content"][0]["text"])["next_cursor"]
            args["cursor"] = read()
            r.connect.return_value.rollback.assert_called_once()
            args["cursor"] = read()
            r.verify_snapshot.assert_called_once()
            r.verify_live_documents.assert_called_once()
            self.assertEqual(app.recheck.call_count,4)
            r.session_stamp.side_effect = [[1],[2]]
            with self.assertRaises(ValueError):
                read()
            r.connect.return_value.close.assert_called_once()
        r.connect.return_value.close.assert_called_once()

    def test_oversize_response_or_inventory_reverifies_each_page(self):
        load = runpy.run_path(str(test_case.CODE/"toolkit.py"))["load"]
        mcp = load("local_mcp",test_case.CODE)
        for bound in ("MAX_PROJECTION","MAX_PATHS"):
            r,app=Mock(),Mock()
            r.workspace_id.return_value="workspace"
            r.session_stamp.return_value=[1]
            r.revision.return_value=7
            r.verify_snapshot.return_value=({},set())
            r.verify_documents.return_value={"x.md":"a"*64}
            r.archived_paths.return_value=set()
            r.context_page=load("research",test_case.CODE).context_page
            app.load.return_value.Snapshot.return_value.claim.return_value={"fact":"a"*1200}
            with self.subTest(bound=bound), patch.object(mcp,bound,0), mcp.Pages(r,app,"workspace") as pages:
                first=json.loads(pages.read("claim","one",320,None))
                self.assertIsNone(pages.pending)
                self.assertTrue(first["next_cursor"])
                second=json.loads(pages.read("claim","one",320,first["next_cursor"]))
                self.assertNotEqual(first["next_cursor"],second["next_cursor"])
                self.assertEqual(r.verify_snapshot.call_count,2)
                self.assertEqual(r.connect.return_value.close.call_count,2)


@contextmanager
def mcp_client(self,profile):
    args = [sys.executable,"-IB","-X","utf8",test_case.CODE/"toolkit.py","--profile",
            profile,"mcp","--stdio"]
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
        def ask(method,params,ident=1):
            req = dict(jsonrpc="2.0",method=method,params=params)
            if ident is not None:
                req.update(id=ident)
            p.stdin.write(json.dumps(req).encode()+b"\n")
            p.stdin.flush()
            if ident is not None:
                response=json.loads(p.stdout.readline())
                self.assertEqual(response["id"],ident)
                return response
        try:
            self.assertIn("error",ask("tools/list",{}))
            init = ask("initialize",dict(protocolVersion="2025-03-26",capabilities={},
                       clientInfo=dict(name="offline",version="1")))
            self.assertIn("tools",init["result"]["capabilities"])
            ask("notifications/initialized",{},None)
            self.assertEqual({t["name"] for t in ask("tools/list",{})["result"]["tools"]},
                             {"claim","person"})
            yield ask
        finally:
            p.stdin.close()
            self.assertEqual(p.wait(),0,p.stderr.read())


class LocalMCP(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def test_isolated_pages(self):
        for name,word in (("claims","Test"),("person","One")):
            path = self.src/(name+"-register.csv")
            path.write_bytes(path.read_bytes().replace(word.encode(),(word+"\u00adX").encode()))
        self.create()
        rev = self.cli("store","status").split()[1]
        with mcp_client(self,self.home/"config.json") as ask:
            def call(**kw):
                return ask("tools/call",dict(name="claim",arguments=dict(id="C1",budget=320,**kw)))
            self.assertIn("error",call(workspace="another"))
            self.assertIn("error",ask("tools/call",dict(name="import",arguments={})))
            def result(response):
                text=response["result"]["content"][0]["text"]
                self.assertLessEqual(len(text.encode()),320)
                return json.loads(text)
            page=result(call())
            cursor=page["next_cursor"]
            self.assertTrue(cursor)
            content=page["content"]
            self.assertIn("error",ask("tools/call",dict(name="claim",arguments=dict(
                id="C1",budget=321,cursor=cursor))))
            self.assertIn("error",ask("tools/call",dict(name="person",arguments=dict(
                id="P1",budget=320,cursor=cursor))))
            while page["next_cursor"]:
                page=result(call(cursor=page["next_cursor"]))
                content+=page["content"]
            self.assertEqual(json.loads(content)["claim_id"],"C1")
            def person(**kw):
                return result(ask("tools/call",dict(name="person",arguments=dict(id="P1",budget=320,**kw))))
            page = person()
            content = page["content"]
            while page["next_cursor"]:
                page = person(cursor=page["next_cursor"])
                content += page["content"]
            self.assertTrue(json.loads(content))
            self.assertIn("error",call(cursor=cursor+"0"))
            self.assertEqual(self.cli("store","status").split()[1],rev)
            # No open read transaction between pages. Even an unrelated
            # committed change invalidates the previous projection.
            cursor=result(call())["next_cursor"]
            path=self.w/"change.md"
            path.write_bytes(b"Unrelated note\n")
            self.cli("store","import","--author","agent","--base",rev,"--file",path.name,
                     sha256(path.read_bytes()).hexdigest())
            self.assertIn("error",call(cursor=cursor))
            cursor=result(call())["next_cursor"]
            archive=self.w/".research-archive"/"markdown-initial.zip"
            original=archive.read_bytes()
            archive.write_bytes(original+b"changed")
            self.assertIn("error",call(cursor=cursor))
            archive.write_bytes(original)
            cursor=result(call())["next_cursor"]
            f=self.w/"registers/person-register.csv"
            f.write_bytes(f.read_bytes()+b"P4,Extra,A1\n")
            self.assertIn("error",call(cursor=cursor))
            self.assertIn("error",call())
