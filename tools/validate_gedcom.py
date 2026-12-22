"""Read-only structural GEDCOM checks."""
import collections
import hashlib
import re
import sys


def main(path):
    import os, stat
    with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as src:
        before=os.fstat(src.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:
            raise ValueError("unsafe input")
        raw=src.read()
        if os.fstat(src.fileno()).st_ctime_ns!=before.st_ctime_ns or not os.path.samestat(before,os.lstat(path)):
            raise ValueError("changed input")
    return validate(raw)


def validate(raw, *, records=None, diagnostics=None):
    try:
        ged = raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    except UnicodeDecodeError:
        print('Invalid UTF-8')
        return 1
    if re.search(r'[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]',ged):
        print('Invalid control character or separator')
        return 1
    lines = ged.removesuffix('\n').split('\n')
    if (not lines or lines[0].rstrip() != '0 HEAD' or lines[-1].rstrip() != '0 TRLR'
            or len(re.findall(r'^0 (?:HEAD|TRLR)\b', ged, re.M)) != 2):
        print('Invalid HEAD/TRLR')
        return 1

    targets = {'HUSB':'INDI', 'WIFE':'INDI', 'CHIL':'INDI', 'ASSO':'INDI',
               'FAMS':'FAM', 'FAMC':'FAM', 'SOUR':'SOUR', 'SUBM':'SUBM',
               'REPO':'REPO', 'OBJE':'OBJE', 'NOTE':'NOTE', 'SNOTE':'SNOTE',
               'SUBN':'SUBN', 'ALIA':'INDI', 'ANCI':'SUBM', 'DESI':'SUBM'}
    required = {'CHIL','ASSO','FAMS','FAMC','SUBM','REPO','SNOTE','SUBN','ALIA','ANCI','DESI'}
    record = re.compile(r'(0|[1-9]\d*) +(?:@([^@\s]+)@ +)?([A-Z_0-9]+)(?: +(.*))?')
    pointer = re.compile(r'@([^@\s]+)@')
    ids, refs = [], []
    names = {}
    links = collections.defaultdict(set)
    pointer_lines = {}
    event_families = []
    event_roles = set()
    family_events = set('ANUL CENS DIV DIVF ENGA MARB MARC MARL MARR MARS RESI EVEN'.split())
    errors = []
    owner = kind = None
    stack = []
    for number, line in enumerate(lines,1):
        m = record.fullmatch(line)
        if not m:
            errors.append((number,'invalid line'))
            continue
        level, key, tag, value = m.groups()
        value = (value or '').strip()
        if len(level)>3 or int(level)>len(stack):
            errors.append((number,'skipped level'))
            continue
        depth = int(level)
        if records is not None:
            records.append((depth, key, tag, value))
        if depth <= 1:
            event_roles.clear()
        elif depth == 2 and tag in ('FAMC','HUSB','WIFE'):
            if tag in event_roles:
                errors.append((number,'duplicate event relationship '+tag))
            event_roles.add(tag)
        del stack[depth:]
        parent = stack[-1] if stack else None
        if tag in ('CONT','CONC') and parent in ('FAMC','FAMS','HUSB','WIFE','CHIL'):
            errors.append((number,'continuation on relationship pointer'))
        if depth == 3 and tag == 'ADOP':
            if (kind != 'INDI' or stack[1:] != ['ADOP','FAMC']
                    or value.upper() not in ('HUSB','WIFE','BOTH') or 'ADOP' in event_roles):
                errors.append((number,'invalid or duplicate adoption role'))
            event_roles.add('ADOP')
        if depth == 4 and tag in ('CONT','CONC') and parent == 'ADOP':
            errors.append((number,'continuation on adoption role'))
        stack.append(tag)
        if level == '0':
            owner, kind = key, tag
            if tag in ('INDI','FAM','HEAD','TRLR') and value:
                errors.append((number,'unexpected record value'))
            if tag in ('HEAD','TRLR'):
                if key or number not in (1,len(lines)):
                    errors.append((number,'misplaced boundary'))
            elif key:
                ids.append((key,tag))
            else:
                errors.append((number,'missing record ID'))
            continue
        if key:
            errors.append((number,'unexpected ID'))
        if level == '1' and kind == 'INDI' and tag == 'NAME':
            names.setdefault(owner,value)
        relation = level == '1' and tag in ('FAMC','FAMS','HUSB','WIFE','CHIL')
        if relation and kind != ('INDI' if tag in ('FAMS','FAMC') else 'FAM'):
            errors.append((number,'wrong relationship owner'))
        if depth > 1:
            if tag in ('FAMS','CHIL'):
                errors.append((number,'nested family relationship'))
            if tag == 'FAMC' and not (kind == 'INDI' and depth == 2 and parent in ('BIRT','CHR','ADOP')):
                errors.append((number,'invalid event family'))
            if tag in ('HUSB','WIFE') and (kind != 'FAM' or depth != 2 or parent not in family_events or value):
                errors.append((number,'invalid event spouse'))
        ref = pointer.fullmatch(value)
        if ref and tag not in targets and not tag.startswith('_'):
            errors.append((number,'unknown pointer tag'))
        if ref and (tag in targets or tag.startswith('_')):
            refs.append((tag,ref[1]))
            if relation:
                values = links[owner,tag]
                if ref[1] in values or (tag in ('HUSB','WIFE') and values):
                    errors.append((number,'duplicate relationship '+tag))
                values.add(ref[1])
                pointer_lines[owner,tag,ref[1]] = number
            elif tag == 'FAMC':
                event_families.append((owner,ref[1]))
        elif tag in required or relation or (tag in targets and value.startswith('@') and not value.startswith('@@')):
            errors.append((number,'invalid '+tag+' pointer'))

    counts = collections.Counter(t for _,t in ids)
    dup = {i:n for i,n in collections.Counter(i for i,_ in ids).items() if n>1}
    if not counts['INDI']:
        print('No individuals')
        return 1
    types = dict(ids)
    broken = {ref for tag,ref in refs if ref not in types or (tag in targets and types[ref]!=targets[tag])}
    ind = [k for k,t in ids if t=='INDI']
    fam = [k for k,t in ids if t=='FAM']
    def name(i):
        return names.get(i,'?')
    asym = []
    no_spouses = []
    for i in ind:
        for f in links[i,'FAMS']:
            if i not in links[f,'HUSB'] | links[f,'WIFE']:
                asym.append((i,'FAMS',f))
        for f in links[i,'FAMC']:
            if i not in links[f,'CHIL']:
                asym.append((i,'FAMC',f))
    for child,f in event_families:
        if child not in links[f,'CHIL'] or f not in links[child,'FAMC']:
            errors.append((child,'inconsistent event family',f))
    children = collections.defaultdict(set)
    for f in fam:
        if links[f,'HUSB'] & links[f,'WIFE']:
            errors.append((f,'same person in both spouse roles'))
        parents = links[f,'HUSB'] | links[f,'WIFE']
        for individual in parents:
            children[individual].update(links[f,'CHIL'])
        if not parents:
            no_spouses.append(f)
        if parents & links[f,'CHIL']:
            errors.append((f,'parent is a child in same family'))
        for role in ('HUSB','WIFE','CHIL'):
            for i in links[f,role]:
                if f not in links[i,'FAMC' if role=='CHIL' else 'FAMS']:
                    asym.append((f,role,i))
    # Topological traversal supports multiple families and shared ancestors.
    incoming = collections.Counter(c for group in children.values() for c in group)
    nodes = set(ind) | set(children) | set(incoming)
    queue = collections.deque(i for i in nodes if not incoming[i])
    visited = 0
    while queue:
        node = queue.popleft()
        visited += 1
        for child in children.get(node,()):
            incoming[child] -= 1
            if not incoming[child]:
                queue.append(child)
    if visited != len(nodes):
        errors.append(('ancestry cycle',))
    for issue in errors:
        print('Invalid GEDCOM:',issue)
    same_name = collections.defaultdict(list)
    for i in ind:
        same_name[name(i)].append(i)
    namesakes = {n: v for n, v in same_name.items() if len(v) > 1 and not n.startswith(('?', '? /'))}

    print('records', dict(counts))
    print('sha256', hashlib.sha256(raw).hexdigest(), 'bytes', len(raw))
    print('duplicate IDs',len(dup),'broken references',len(broken),'asymmetric links',len(asym))
    inverse = {"FAMS":"HUSB or WIFE","FAMC":"CHIL","HUSB":"FAMS","WIFE":"FAMS","CHIL":"FAMC"}
    if diagnostics is not None:
        diagnostics.update(invalid_records=len(errors),asymmetric_links=len(asym),broken_references=len(broken),duplicate_ids=len(dup),
                           missing_reciprocals=[])
    for number,role in sorted((pointer_lines[edge],edge[1]) for edge in asym)[:20]:
        if diagnostics is not None:
            diagnostics["missing_reciprocals"].append(dict(line=number,role=role,missing=inverse[role]))
        print("line",number,role,"missing reciprocal",inverse[role])
    print('families without partners',len(no_spouses),'repeated names',len(namesakes))
    return 1 if (errors or dup or broken or asym) else 0


def validated_fields(raw, *, numbered=False, diagnostics=None):
    """Yield validated fields, joining continuations only to their own parent."""
    import contextlib
    import io
    records = []
    with contextlib.redirect_stdout(io.StringIO()):
        if validate(raw, records=records, diagnostics=diagnostics):
            raise ValueError("invalid GEDCOM, run gedcom for diagnostics")
    fields = []
    stack = []
    for number,(depth, key, tag, value) in enumerate(records,1):
        del stack[depth:]
        if tag in ("CONT", "CONC") and depth:
            parent = stack[-1]
            parent[3] += ("\n" if tag == "CONT" else "") + value
            stack.append(parent)
        else:
            field = [depth, key, tag, value]
            if numbered:
                field.append(number)
            fields.append(field)
            stack.append(field)
    return fields


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
