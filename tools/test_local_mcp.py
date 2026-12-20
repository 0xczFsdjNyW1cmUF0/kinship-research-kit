"""Private MCP stdio transport contract with synthetic cases."""
import json
import subprocess
import sys
import unittest
import test_case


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
        args = [sys.executable,"-IB","-X","utf8",test_case.CODE/"toolkit.py","--profile",
                self.home/"config.json","mcp","--stdio"]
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
                f=self.w/"registers/person-register.csv"
                f.write_bytes(f.read_bytes()+b"P4,Extra,A1\n")
                self.assertIn("error",call())
            finally:
                p.stdin.close()
                self.assertEqual(p.wait(),0,p.stderr.read())
