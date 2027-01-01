"""Check reviewed skill copies without executing them."""
from pathlib import Path
import hashlib
import json
import runpy
import stat
import os
import argparse
import re

FILES = {
    'genealogy-analyzer/SKILL.md': ('name: genealogy-analyzer',),
    'ex-ussr-kinship-research/SKILL.md': ('name: ex-ussr-kinship-research', 'Respect access controls and rate limits', 'references/research-coordination.md'),
    'ex-ussr-kinship-research/references/research-coordination.md': ('Coordinate source load', 'common network queue'),
    'ex-ussr-kinship-research/references/browser-and-captcha.md': ('## 5. Handling CAPTCHA', '## 7. Rate limits and blocking', 'issue one query at a time', '## 8. Failed access'),
}

POLICY = {
    'AGENTS.md': '02a62076fdfe6125a459d2bad5b836f6462573224ad164397602a0c1d292f0fc',
    'SECURITY.md': 'c75fccd4302823beb5f56cbef258d512c99449291d0494bb78cf989ea6c1ac2f',
    'AGENT-SETUP.md': 'c4ddf50bfe4ebf1e39052af430e92dfe2e9c8867dc83a4c99533b70fc18cafab',
    'SHIFT.md': '3b69d7b0a3ea729f750e40512b61d0dca30cea478c264376fc75dcdbd9c8ae42',
    'SHIFT-API.md': '3c4632e61033b30e1e8809467f57cd3f72b419608498c37347b839d9d798d0bc',
}


def read_restrictions(project, path, digest):
    """Read pinned, additive marker lists from a private installation."""
    if path is None or not digest:
        raise ValueError("private restrictions and approved digest required")
    path = path.absolute()
    if project in path.parents or Path(__file__).resolve().parents[1] in path.parents:
        raise ValueError("keep restrictions outside the project and source")
    boundary = runpy.run_path(str(Path(__file__).with_name("boundary.py")))
    boundary["location"](path.parent)
    folder = path.parent.lstat()
    if folder.st_uid != os.getuid() or folder.st_mode & 0o077:
        raise ValueError("owner-only directory required")
    data = boundary["read_private"](path)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("private restrictions changed")

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate restriction key")
        return dict(pairs)

    rules = json.loads(data, object_pairs_hook=unique)
    keys = {"AGENTS.md", "AUTONOMOUS-RESEARCH.md", "NETWORK-CONTROL.md", "roles"}
    if not isinstance(rules, dict) or set(rules) != keys:
        raise ValueError("incomplete private restrictions")
    for markers in rules.values():
        if not isinstance(markers, list) or not markers or not all(
                isinstance(m, str) and m.strip() for m in markers):
            raise ValueError("expected nonempty restriction strings")
    return rules


def check_agent_policy(project, path=None, digest=None):
    """Optional checks for a trusted local agent policy bundle, never executed."""
    if project.resolve(strict=True)!=project or not project.is_dir():
        raise ValueError("use a canonical policy directory")
    rules = read_restrictions(project, path, digest)
    errors=[]
    def inspect(path,markers):
        if path.resolve(strict=True)!=path:
            raise ValueError("linked policy file")
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise ValueError("unsafe policy file")
            text=stream.read().decode()
        if any(m not in text for m in markers):
            raise ValueError("incomplete agent policy")
        return text
    for name in ('AGENTS.md', 'AUTONOMOUS-RESEARCH.md'):
        text = inspect(project / name, ['NETWORK-CONTROL.md#skills', *rules[name]])
        if any(term in text.lower() for term in ('капчу обходить разрешено', 'captcha bypass is allowed', 'may bypass captcha')):
            errors.append(f'{name}: прежнее исключение CAPTCHA')
    inspect(project / 'NETWORK-CONTROL.md', [*rules['NETWORK-CONTROL.md'], 'id="skills"', 'references/research-coordination.md',
            'references/browser-and-captcha.md', 'Zero attempts', 'Manual access by the owner only',
            'at least 15 seconds', 'at most 20 actions per rolling 10 minutes', 'Switching browsers does not clear a block',
            'Public sector restrictions do not apply', 'route extraction from JS bundles'])
    profiles = project / '.zcode' / 'agents'
    required = {profiles / (n + '.md') for n in ('handwriting', 'lib-reader', 'maintenance', 'researcher')}
    for path in sorted(required | set(profiles.glob('*.md'))):
        content = inspect(path, ['NETWORK-CONTROL.md#skills', 'Never solve or bypass CAPTCHA',
                                 *rules['roles'], 'visible browser-use only','Safari','direct API'])
        extra = ', WebSearch, WebFetch' if path.stem == 'researcher' else ''
        expected = 'tools: [Read, Bash, Write, Edit' + extra + ']'
        if re.findall(r'^tools:.*$', content, re.M) != [expected]:
            errors.append(f'{path}: требуется сверка набора инструментов')
    if errors:
        raise ValueError("agent policy requires review")


def check(args):
    parser=argparse.ArgumentParser()
    parser.add_argument("roots",nargs="+",type=Path)
    parser.add_argument("--expected",required=True)
    parser.add_argument("--agent-policy",type=Path)
    parser.add_argument("--restrictions",type=Path)
    parser.add_argument("--restrictions-sha256")
    opt=parser.parse_args(args)
    if not opt.agent_policy and (opt.restrictions is not None or opt.restrictions_sha256 is not None):
        parser.error("private restrictions require --agent-policy")
    if opt.agent_policy and os.name == "nt":
        parser.error("this optional local policy format requires POSIX; stop if required")
    if opt.agent_policy:
        check_agent_policy(opt.agent_policy.absolute(), opt.restrictions, opt.restrictions_sha256)
    total,_ = inspect_skills(opt.roots)
    print("Skill set SHA-256",total)
    if total!=opt.expected:
        raise ValueError("review the four files and pin the trusted digest")
    print("Local files match. No permission to start research or use the network.")


def declared_version(raw):
    """Report only a simple numeric version in the SKILL.md front matter."""
    lines = raw.decode("utf-8-sig").splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        return None
    value = None
    metadata = False
    seen = set()
    for line in lines[1:lines.index("---",1)]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        # Only flat fields and one simple metadata mapping are understood.
        # Do not guess through flow mappings, quoted keys, aliases or duplicates.
        field = re.fullmatch(r"(  )?([A-Za-z_][\w-]*):(?: +(.*))?",line)
        if not field or (field[1] and not metadata) or (field[1],field[2]) in seen:
            return None
        seen.add((field[1],field[2]))
        if not field[1]:
            metadata = field[2] == "metadata"
            if metadata and field[3]:
                return None
        if field[2] == "version":
            if value is not None:
                return None
            value = (field[3] or "").strip()
    if value:
        match = re.fullmatch(r"""(["']?)([0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8})\1""",value)
        if match:
            return match[2]
    return None


def inspect_skills(locations):
    for name,pin in POLICY.items():
        local=Path(__file__).resolve().parents[1]/name
        if local.is_symlink() or hashlib.sha256(local.read_bytes()).hexdigest()!=pin:
            raise ValueError("review changed toolkit policy")
    reference={}
    versions={}
    roots={p.absolute() for p in locations}
    if os.name == "nt":
        local_path = runpy.run_path(str(Path(__file__).with_name("windows_fs.py")))["local_path"]
        for root in roots:
            local_path(root)
    if any(p!=p.resolve(strict=True) for p in roots):
        raise ValueError("use canonical installation roots")
    for root in locations:
        if root.absolute()!=root.resolve(strict=True):
            raise ValueError("canonical skill root required")
        for key,markers in FILES.items():
            path=root.absolute()/key
            if os.name == "nt":
                local_path(path)
            # A package alias is allowed only to an explicitly supplied canonical installation.
            package=root.absolute()/Path(key).parts[0]
            target=package.resolve(strict=True)
            if target.parent not in roots or target.name!=package.name or target.is_symlink():
                raise ValueError("unapproved skill installation")
            resolved=target/Path(key).relative_to(package.name)
            if path.resolve(strict=True)!=resolved:
                raise ValueError("unsafe skill file")
            if os.name == "nt":
                from pathlib import PureWindowsPath
                if len(PureWindowsPath(resolved).drive) != 2 or any(
                        p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        for p in (resolved,*resolved.parents)):
                    raise ValueError("use local skill files without reparse points")
                flags = os.O_BINARY
            else:
                flags = os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(resolved,os.O_RDONLY|flags),"rb") as f:
                info=os.fstat(f.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                    raise ValueError("expected an ordinary skill file")
                raw=f.read()
                if (path.resolve(strict=True)!=resolved or not os.path.samestat(info,resolved.lstat())
                        or info.st_ctime_ns!=os.fstat(f.fileno()).st_ctime_ns):
                    raise ValueError("skill changed")
            if any(m not in raw.decode() for m in markers):
                raise ValueError("review skill policy: "+key)
            digest=hashlib.sha256(raw).hexdigest()
            if path.name == "SKILL.md":
                versions[package.name] = dict(version=declared_version(raw), sha256=digest)
            if reference.setdefault(key,digest)!=digest:
                raise ValueError("different skill copies: "+key)
    total=hashlib.sha256("".join(k+" "+reference[k]+"\n" for k in sorted(reference)).encode()).hexdigest()
    return total,versions
