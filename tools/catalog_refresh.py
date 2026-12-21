"""Rebuild private catalog from the pinned tree location, never edit an old snapshot."""
import json


def refresh(a,r,app,index,gate,catalog):
    api = app.load("onboard",r.ROOT)
    def previous():
        return r.reviewed_input(a.catalog,a.digest,"catalog",limit=api.MAX_CATALOG)
    prior = json.loads(previous(),object_pairs_hook=r.unique_object)
    catalog.require(prior["schema"]==1 and prior["workspace"]==r.workspace_id(),"wrong workspace")
    a.tree = gate.selected_file(prior["tree"],{".ged"},index,tree=True)
    tree_hash = r.sha(r.read(a.tree,exact=True))
    from types import SimpleNamespace
    args = SimpleNamespace(tree=a.tree,digest=tree_hash)
    checks = []
    new = catalog.build(args,r,index,gate,app.load("validate_gedcom",r.ROOT),checks=checks)
    old,now = prior["documents"],new["documents"]
    report = dict(schema=1,tree_changed=tree_hash!=prior["sha256"],tree_sha256=tree_hash,
                  added=len(now.keys()-old.keys()),removed=len(old.keys()-now.keys()),
                  changed=sum(old[k]!=now[k] for k in old.keys() & now.keys()),
                  source_digests=new["source_digests"],documents=len(now),
                  coverage_complete=False,kinship_verified=False,
                  excluded_unsafe=new["excluded_unsafe"],undecodable=new["undecodable"],
                  partial_decodes=new["partial_decodes"])
    def check():
        app.recheck()
        previous()
        for unchanged in checks:
            unchanged()
    if prior==new:
        check()
        return dict(report,state="current",sha256=a.digest,created=False)
    raw = api.encode(new)
    api.publish(api.checked_output(a.output,r,app),raw,r,app,check)
    return dict(report,state="refreshed",sha256=r.sha(raw),created=True)
