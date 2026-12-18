"""Offline reports. Paths are relative to the private workspace library."""
import collections, csv, difflib, io, json, os, re, stat, tempfile, uuid
from pathlib import Path
A_REF = re.compile(
    r'памятн\w*\s+книжк|памятны[ея]\s+книжк|пам\.?\s*кн\.|адрес[-\s]?календар|адресъ[-\s]?календар|адресна\w*\s+книг|адресн\w+\s+книг'
    r'|спис\w+\s+насел[єе]н\w*\s+м[єе]ст|список\w*\s+селений|списки\s+насел[єе]н|список\s+волост|волостн\w*\s+(список|делени)|спис\w+\s+насел[єе]нныхъ\s+пункт'
    r'|спис\w+\s+(гражданскимъ\s+)?чин\w*|спис\w+\s+должностн|личный\s+состав|спис\w+\s+служащ|спис\w+\s+начальств'
    r'|епархиальн\w*\s+(адрес|календар|список|сборник)|спис\w+\s+(церкв|причт|священ|настоятел)|епархи\w*\s+адрес|описани\w+\s+\w*\s*епархи|историко-статистическ\w*\s+описани'
    r'|старообряд|раскольник|раскол[а-я]*\b|беспопов|поповц|единовер|сектант'
    r'|родослов|генеалог|дворянск\w*\s+род|роды\s+дворян'
    r'|ревизск|переписн\w*\s+сказк|метрическ\w*\s+книг|испов[єе]дн|посемейн|семейны[ея]\s+списк|похозяйственн'
    r'|административно-территориальн|районы?\s+и\s+город|сельсовет|список\s+насел[єе]нныхъ\s+пункт|населенные\s+пункты|список\s+населенных\s+пунктов'
    r'|перепис[ьи]\s+насел|всеобща\w*\s+перепись|перепись\s+насел|городск[иі]я\s+поселен', re.I)
A_MEM = re.compile(
    r'книг[аи]\s+памят|памят[ьи]\s+павш|не вернул|сражались за родину|не вернулись из боя|списк\w*\s+(погибш|пропавш|умерших|потерь)|уроженц|фронтовик|ветеран|труженик|память\s+народа|эшелон|спецпереселен|депортаци|репрессир|раскулач', re.I)
TBL = {}
for src, dst in [('Ё', 'Е'), ('ё', 'е'), ('Й', 'й'), ('І', 'И'), ('і', 'и'), ('Ї', 'И'), ('ї', 'и'), ('Є', 'Е'), ('є', 'е'),
                 ('Ѕ', 'З'), ('ѕ', 'з'), ('Ѓ', 'Г'), ('ѓ', 'г'), ('ѣ', 'е'), ('Ѣ', 'Е'), ('ѳ', 'ф'), ('Ѳ', 'Ф'), ('ѵ', 'и'),
                 ('Ѵ', 'И'), ('Ъ', ' '), ('ъ', ' '), ('\n', ' '), ('\r', ' '), ('\t', ' ')]:
    TBL[ord(src)] = ord(dst.lower())
for c in range(0x410, 0x450):   # А-Я -> а-я
    if 0x410 <= c <= 0x42F:
        TBL[c] = c + 0x20


def clean(s):
    return re.sub(r'\s+', ' ', s).strip()


def norm(s):
    s = s.lower().replace('ѣ', 'е').replace('і', 'и').replace('ъ', '').replace('ѕ', 'я')
    s = re.sub(r'^[\dx\s\-–—]+', '', s)            # год в начале заглавия
    return re.sub(r'[^а-яёa-z0-9]+', ' ', s).strip()


def publish(root,action,render):
    if root.resolve(strict=True)!=root or not root.is_dir() or root.stat().st_mode&0o077:
        raise ValueError("unsafe library")
    def source(path):
        path=Path(path).absolute()
        if root not in path.parents or path.resolve(strict=True)!=path or ".." in path.parts:
            raise ValueError("unsafe report input")
        part=root
        for name in path.relative_to(root).parts:
            if name not in os.listdir(part):
                raise ValueError("use exact library path spelling")
            part=part/name
        info=path.lstat()
        for parent in path.relative_to(root).parents:
            if (root/parent).stat().st_mode&0o077 or (root/parent).stat().st_uid!=os.getuid():
                raise ValueError("private library directory required")
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1
                or info.st_mode&0o077 or info.st_dev!=root.stat().st_dev or info.st_uid!=os.getuid()):
            raise ValueError("unsafe report file")
        return path
    parent=root
    for part in ('catalog','snapshots'):
        parent=parent/part
        parent.mkdir(mode=0o700,exist_ok=True)
        info=parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid()
                or info.st_mode&0o077 or info.st_dev!=root.stat().st_dev):
            raise ValueError('unsafe report destination')
    final=parent/(action+'-'+uuid.uuid4().hex)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        stage=Path(tmp)/'snapshot'
        stage.mkdir(mode=0o700)
        render(root,stage,source)
        if not any(stage.iterdir()):
            raise ValueError('empty report')
        for p in stage.iterdir():
            source(p).chmod(0o600)
        if not os.path.samestat(info,parent.lstat()) or parent.resolve()!=parent:
            raise ValueError('changed report destination')
        stage.rename(final)
    print(final)


def inventory(root,stage,source,cfg):
    TESTS=cfg.get("inventory",{})
    LIB=str(root)+os.sep
    rows, summ = [], collections.OrderedDict()
    for reg in sorted(os.listdir(LIB)):
        d = LIB + reg + '/'
        if (root/reg).is_symlink():continue
        if not os.path.isdir(d) or reg in ('tools', 'catalog', 'digests', 'extracts') or reg.startswith('.'):
            continue
        s = summ.setdefault(reg, {'txt': 0, 'pdf': 0, 'img': 0, 'b_txt': 0, 'b_pdf': 0, 'b_img': 0})
        for sub in ('txt', 'pdf', 'img'):
            if (root/reg/sub).is_symlink():raise ValueError('unsafe collection')
            if not os.path.isdir(d + sub):
                continue
            for fn in sorted(os.listdir(d + sub)):
                if fn.startswith('.'):
                    continue
                p = d + sub + '/' + fn
                m = re.match(r'(\d{4}|x)_(.+)_([a-z0-9_-]+)\.(txt|pdf|jpg|png)$', fn)
                year, title, ident = (m.group(1), m.group(2).replace('_', ' '), m.group(3)) if m else ('', fn, '')
                sz = source(p).stat().st_size
                rows.append([reg, sub, year, title, ident, 'https://archive.org/details/' + ident, sz, fn])
                s[sub] += 1
                s['b_' + sub] += sz
    if not rows:raise ValueError('no inventory inputs')
    with open(stage/'library-inventory.csv', 'x', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['region', 'format', 'year', 'title', 'archive_org_id', 'url', 'bytes', 'file'])
        w.writerows(rows)

    lines = []
    tot_t = tot_p = tot_i = tot_b = 0
    for reg, s in summ.items():
        tot_t += s['txt']; tot_p += s['pdf']; tot_i += s['img']; tot_b += s['b_txt'] + s['b_pdf'] + s['b_img']
        hit = 0
        rx = re.compile(TESTS.get(reg, r'(?!x)x'), re.I)
        dd = LIB + reg + '/txt/'
        if os.path.isdir(dd):
            for fn in os.listdir(dd):
                if not fn.startswith('.') and rx.search(source(dd+fn).read_text(encoding='utf-8',errors='replace')):
                    hit += 1
        lines.append('%-12s текстов %4d (%4d с упоминанием места) | сканов %3d | картинок %d | %6.0f МБ' % (reg, s['txt'], hit, s['pdf'], s['img'], (s['b_txt'] + s['b_pdf'] + s['b_img']) / 1048576))
    lines.append('ИТОГО текстов %d | сканов %d | картинок %d | %.2f ГБ' % (tot_t, tot_p, tot_i, tot_b / 1073741824))
    out = '\n'.join(lines)
    (stage/'summary.txt').write_text(out+'\n',encoding='utf-8')
    print(out)




def check_content(root,stage,source,cfg):
    stems=cfg["stems"]
    OWN=cfg["own"]
    THRESH=cfg.get("threshold",15)
    RX={g:re.compile(re.escape(g)+r'[а-я]{0,4}\s+(губерн|губ\b|уезд)') for g in stems}
    if not RX:raise ValueError("no content patterns")
    rows, bad = [], []
    files = sorted(root.glob('*/txt/*.txt'))
    if not files:raise ValueError('no text inputs')
    for k, fn in enumerate(files):
        reg = fn.parent.parent.name
        t = source(fn).read_text(encoding='utf-8', errors='replace').translate(TBL)
        cnt = {g: len(r.findall(t)) for g, r in RX.items()}
        top = sorted(cnt.items(), key=lambda x: -x[1])[:3]
        own = sum(cnt[g] for g in OWN.get(reg, []))
        sus = own == 0 and top[0][1] >= THRESH
        rows.append([reg, os.path.basename(fn)[:150], own, ';'.join('%s:%d' % x for x in top if x[1]), 'ПОДОЗРИТЕЛЬНО' if sus else ''])
        if sus:
            bad.append(rows[-1])
        if k % 100 == 0:
            print('обработано', k, 'из', len(files), flush=True)
    with open(stage/'content-check.csv', 'x', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['region', 'file', 'own_gub_hits', 'top3_other', 'flag'])
        w.writerows(rows)
    print('всего текстов', len(rows), '| подозрительных', len(bad))
    for r in bad:
        print('  ', r[0], '|', r[1][:100], '| своя губерния:', r[2], '| чаще всего:', r[3])




def selection(root,stage,source,cfg):
    REG_RE=[(k,re.compile(v,re.I)) for k,v in cfg["regions"].items()]
    GOV_RE=[(k,re.compile(v,re.I)) for k,v in cfg.get("provinces",{}).items()]
    ORDER=list(cfg["regions"])
    OUT=str(root/'tools')+os.sep
    EXCLUDED = set()
    if os.path.lexists(OUT + 'excluded-ids.txt'):
        for l in source(OUT+'excluded-ids.txt').read_text(encoding='utf-8').splitlines():
            EXCLUDED.add(l.split('#')[0].strip())
    OVERRIDE = {}
    if os.path.lexists(OUT + 'region-overrides.json'):
        OVERRIDE = json.loads(source(OUT+'region-overrides.json').read_text(encoding='utf-8'))


    def S(v):
        return ' '.join(v) if isinstance(v, list) else (v or '')


    items = {}
    NONBOOK = re.compile(r'^(youtube-|twitter-|tvrain-|perma_cc_|jamendo-|fav-user|img-)', re.I)
    for fn in [root/'catalog/archive-org-index.jsonl'] + sorted((root/'tools').glob('topic-*.jsonl')):
        for line in source(fn).read_text(encoding='utf-8').splitlines():
            if not line.strip():continue
            d=json.loads(line)
            if NONBOOK.match(d['identifier']) or re.search(r'\bFavorites$', S(d.get('title'))):
                continue
            items.setdefault(d['identifier'], d)

    sel = []
    for d in items.values():
        title = S(d.get('title'))
        desc = S(d.get('description'))
        subj = S(d.get('subject'))
        lang = S(d.get('language')).lower()
        if not re.search(cfg.get("language",r"rus|ru\b|^$"), lang):
            continue
        txt = ' '.join([title, desc[:700], subj[:400]])
        regs = [k for k, r in REG_RE if r.search(txt)]
        is_ref = bool(A_REF.search(txt) or A_MEM.search(txt))
        is_ref = is_ref or bool(re.search(
            r'обзоръ?\s+\w*\s*губерни|обзор\w*\s+(губерни|области)|труды\s+\w*\s*(губернск|статистическ)|сборник\s+статистическ|статистическ\w*\s+(сборник|ежегодник|труд|сведен|таблиц)'
            r'|ежегодник|материалы\s+по\s+статистик|календарь\s+\w*\s*губерни|справочник\s+по\s+\w*\s*(губерни|уезд|област)|справочная\s+книга|описани\w+\s+\w*\s*(губерни|уезда|области)', txt, re.I))
        for k, r in GOV_RE:  # губернские справочники (памятные книжки, списки населённых мест и т. п.)
            if k not in regs and is_ref and r.search(txt):
                regs.append(k)
        if d['identifier'] in OVERRIDE:
            regs = list(OVERRIDE[d['identifier']])
        if d['identifier'] in EXCLUDED:
            continue
        if not regs:
            continue
        ta = (['ref'] if A_REF.search(txt) else []) + (['mem'] if A_MEM.search(txt) else [])
        try:
            y = int(str(d.get('year'))[:4])
        except Exception:  # noqa
            y = None
        sel.append({'id': d['identifier'], 'title': title[:300], 'year': y, 'gub': regs, 'ta': ta, 'tb': [],
                    'general': False, 'size': int(d.get('item_size') or 0), 'mirror': False, 'src': 'direct'})

    (stage/'selection-direct.json').write_text(json.dumps(sel,ensure_ascii=False,indent=0),encoding='utf-8')
    with open(stage/'selection-direct.tsv', 'x', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, delimiter='\t')
        for s in sorted(sel, key=lambda s: (','.join(s['gub']), s['year'] or 0, s['title'])):
            writer.writerow([','.join(s['gub']), str(s['year']), ','.join(s['ta']), s['title'][:150]])
    print('приоритетный отбор: %d книг' % len(sel))
    for k in ORDER:
        ss = [s for s in sel if k in s['gub']]
        print('%-12s всего %4d | справочники/книги памяти (PDF): %3d' % (k, len(ss), sum(1 for s in ss if s['ta'])))




def compare(root,stage,source,cfg):
    OURS=re.compile(cfg["scope"],re.I)
    fb,fc,fi=[source(root/cfg[k]) for k in ("books","categories","inventory_file")]
    fo=stage/'site-missing.tsv'
    books = [json.loads(l) for l in fb.read_text(encoding='utf-8').splitlines() if l.strip()]
    cats = {}
    for l in fc.read_text(encoding='utf-8').splitlines():
        if l.strip():
            d = json.loads(l)
            cats[d['id']] = d.get('name') or ''
    have = []
    for row in csv.DictReader(io.StringIO(fi.read_text(encoding='utf-8'),newline='')):
        have.append((norm(row['title']), row['region'], row['file']))
    hnorm = [h[0] for h in have]
    out, n_our, n_miss = [], 0, 0
    for b in books:
        cat = cats.get(b.get('cat'), '')
        if not (OURS.search(cat) or OURS.search(b.get('url', ''))):
            continue
        n_our += 1
        t = norm(b['title'])
        if len(t) < 6:
            continue
        hit = ''
        if t in hnorm:
            hit = t
        else:
            for h in hnorm:
                if (len(t) > 24 and t in h or len(h) > 24 and h in t) or difflib.SequenceMatcher(None, t, h).ratio() >= 0.72:
                    hit = h
                    break
        if not hit:
            n_miss += 1
            out.append([cat, b['title'][:150], b.get('authors', '')[:60], b['url']])
    print('карточек сайта по нашим темам: %d | не найдено в библиотеке: %d' % (n_our, n_miss))
    with open(fo, 'x', encoding='utf-8', newline='') as f:
        csv.writer(f, delimiter='\t').writerows(out)
    for r in out[:cfg.get('show',60)]:
        print('  [%s] %s — %s' % (r[0][:28], r[1][:110], r[2][:40]))






def direct(root,stage,source,cfg):
    P=source(root/cfg["tree"])
    OWNER=cfg["start"]
    import runpy
    parser = runpy.run_path(str(Path(__file__).with_name("validate_gedcom.py")))
    fields = parser["validated_fields"](P.read_bytes())
    notes = {"@"+key+"@": value for depth,key,tag,value in fields
             if depth == 0 and key and tag in ("NOTE", "SNOTE")}
    uncertain = re.compile(r"гипотез|не подтвержд|предполага|hypothes|unverified|uncertain|speculativ",re.I)
    indi, fam, pedigree = {}, {}, {}
    family_flags = set()
    adoptions = collections.defaultdict(list)
    for depth, key, tag, value in fields:
        if depth == 0:
            owner, kind, event, link = key, tag, None, None
            if kind == "INDI":
                person = indi[owner] = dict(name="",famc=[],evs=[],b="",d="",hyp=False)
            elif kind == "FAM":
                fam[owner] = []
            continue
        text = notes.get(value, value) if tag in ("NOTE","SNOTE") else value
        if kind == "FAM":
            if depth == 1 and tag in ("HUSB", "WIFE"):
                fam[owner].append((tag, value[1:-1]))
            if uncertain.search(text):
                family_flags.add(owner)
        elif kind == "INDI":
            if depth == 1:
                event, link, adoption = tag, None, None
                if tag == "NAME" and not person["name"]:
                    person["name"] = " ".join(value.split())
                if tag == "FAMC":
                    family = value[1:-1]
                    person["famc"].append(family)
                    link = pedigree[owner, family] = []
            elif depth == 2:
                adoption = None
                if event == "ADOP" and tag == "FAMC":
                    adoption = adoptions[owner, value[1:-1]]
                    adoption.append("")
                if tag == "PLAC":
                    person["evs"].append((event, " ".join(value.split())))
                if tag == "DATE" and event in ("BIRT","DEAT"):
                    field = "b" if event == "BIRT" else "d"
                    if not person[field]:
                        person[field] = " ".join(value.split())
                if link is not None and tag in ("PEDI","STAT"):
                    link.append((tag, " ".join(value.split())))
            elif depth == 3 and tag == "ADOP" and adoption is not None:
                adoption[-1] = value.upper()
            if uncertain.search(text):
                if tag in ("NOTE","SNOTE"):
                    person["hyp"] = True
                if link is not None and ("NOTE","ГИПОТЕЗА") not in link:
                    link.append(("NOTE","ГИПОТЕЗА"))

    gen = {OWNER: 0}
    edges=collections.defaultdict(list)
    family_details=collections.defaultdict(list)
    if OWNER not in indi:raise ValueError("unknown start ID")
    stack = collections.deque([OWNER])
    while stack:
        i = stack.popleft()
        for f in indi[i]['famc']:
            attributes = pedigree.get((i,f), [])
            # PEDI and STAT describe membership in the family. An ADOP event
            # can identify only one spouse, independently of record order.
            separate = (i,f) in adoptions
            if separate and attributes:
                labels = [tag+" "+value if tag != "NOTE" else value for tag,value in attributes]
                family_details[i].append(f"{i} → {f} ["+", ".join(labels)+"]")
            for role, p in fam.get(f, []):
                details=[] if separate else [value for _,value in attributes]
                for adopter in adoptions.get((i,f), ()):
                    if adopter in (role, "BOTH"):
                        details.append("adopted (ADOP "+adopter+")")
                    elif not adopter:
                        details.append("ADOP: усыновитель не указан")
                if f in family_flags:
                    details.append("ГИПОТЕЗА СЕМЬИ")
                edges[p].append(f"{i} → {f} → {p} ["+", ".join(details or ["тип не указан"])+"]")
                if p not in gen and p in indi:
                    gen[p] = gen[i] + 1
                    stack.append(p)

    lines = ['Связи из дерева, включая недоказанные и небиологические. Всего персон %d.' % len(gen),
             'Проверяйте каждое звено пути отдельно. Поколение указано по кратчайшему пути.']
    plc = collections.defaultdict(set)
    for i, g in sorted(gen.items(), key=lambda kv: (kv[1], kv[0])):
        d = indi[i]
        lines.append('%d | %s | %s | р.%s ум.%s%s' % (g, i, d['name'] or '(без имени)', d['b'] or '?', d['d'] or '?', ' | ГИПОТЕЗА' if d['hyp'] else ''))
        lines.extend("  "+detail for detail in family_details[i])
        lines.extend("  "+edge for edge in edges[i])
        for ev, pl in d['evs']:
            plc[pl].add('%s(%d)' % (i, g))
    lines.append('--- места по связям дерева, включая гипотезы:')
    for pl, who in sorted(plc.items(), key=lambda kv: (min(int(re.search(r'\((\d+)\)', w).group(1)) for w in kv[1]), pl)):
        lines.append('%-28s %s' % (','.join(sorted(who)), pl[:110]))
    out = '\n'.join(lines)
    (stage/'direct-line-places.txt').write_text(out+'\n',encoding='utf-8')




def extract(root,stage,source,cfg):
    P=list(cfg["places"].items())
    if not P or any(not re.fullmatch(r"[\w-]+",k) for k,_ in P):
        raise ValueError("invalid extraction label")
    patterns = [(label, re.compile(rx,re.S|re.I)) for label,rx in P]
    only=set(cfg.get("only",[]))
    files=[source(f) for f in sorted(root.glob("*/txt/*.txt"))
           if not only or f.parent.parent.name in only]
    if not files or only.difference(p.parent.parent.name for p in files):
        raise ValueError("missing text inputs")
    EX=str(stage/"places-")
    BEFORE,AFTER,PER_BOOK=220,360,60
    hits = {label: [] for label, _ in patterns}
    summary = []
    for k, fn in enumerate(files):
        raw = fn.read_text(encoding='utf-8')
        norm = raw.translate(TBL)
        short = fn.relative_to(root).as_posix()
        for label, pattern in patterns:
            total = 0
            for total, match in enumerate(pattern.finditer(norm), 1):
                if total <= PER_BOOK:
                    fragment = raw[max(0,match.start()-BEFORE):match.end()+AFTER]
                    hits[label].append((short,clean(fragment)))
            if total:
                summary.append([short.split('/')[0], short, label, total, min(total,PER_BOOK)])
        if k % 50 == 0:
            print('обработано', k, 'из', len(files), flush=True)

    with open(EX + '_summary.csv', 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        w.writerow(['region', 'file', 'pattern', 'hits', 'fragments'])
        w.writerows(summary)
    for i, (label, _) in enumerate(patterns):
        hs = sorted(hits[label])
        with open(EX + '%02d_%s.txt' % (i, P[i][0]), 'w', encoding='utf-8') as f:
            f.write('# %s — %d фрагментов в %d файлах (поиск по OCR, сверить со сканом)\n' % (P[i][0], len(hs), len({h[0] for h in hs})))
            for fn, sn in hs:
                f.write('\n[%s]\n%s\n' % (fn, sn))
        print('%-14s книг %3d | фрагментов %4d' % (P[i][0], len({h[0] for h in hs}), len(hs)))



def context(root,stage,source,cfg):
    text=source(root/cfg["file"]).read_text(encoding="utf-8",errors="replace")
    matches=list(re.finditer(cfg["pattern"],text,re.I))
    before,after=cfg.get("before",250),cfg.get("after",400)
    result=[clean(text[:cfg.get("head",0)]),str(len(matches))]
    for m in matches[:cfg.get("maximum",8)]:
        result.append(f"@{m.start()} "+clean(text[max(0,m.start()-before):m.start()+after]))
    (stage/"context.txt").write_text("\n".join(result),encoding="utf-8")


def run(root,action,cfg):
    reports={"inventory":inventory,"content":check_content,"select":selection,
             "compare":compare,"direct":direct,"extract":extract,"context":context}
    if action not in reports or not isinstance(cfg,dict):
        raise ValueError("unknown report or invalid rules")
    publish(root,action,lambda base,stage,source:reports[action](base,stage,source,cfg))
