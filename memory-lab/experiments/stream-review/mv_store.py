"""Local named vectors. Only a freshly authorized graph may supply node membership."""
from __future__ import annotations
from dataclasses import dataclass
import base64
import hashlib
import json
import math
import os
import platform
import stat
import struct
import tempfile
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from context import require, enc, digest, uid
from native_nl import analyze, cosine
from facets import extract

PACK = struct.Struct('<640f')
FACETS = ('object', 'action', 'scene', 'condition', 'outcome', 'experience')
ROLES = {1: {'full','scope',*FACETS}, 2: {'summary','details'}, 3: {'label','events'}}
FORMAT = 'named-cn-1'


@lru_cache(maxsize=1)
def model_id():
    # The probe also catches an OS model asset replacement with no OS version bump.
    root = Path(__file__).parent
    h = hashlib.sha256()
    for name in ('semantic.dylib', 'facets.py', 'native_nl.py'):
        h.update((root/name).read_bytes())
    h.update(PACK.pack(*analyze('中文语义模型版本检查')[1]))
    return digest([FORMAT, platform.mac_ver()[0], h.hexdigest()])


def normalized(v):
    size = math.sqrt(math.fsum(x*x for x in v))
    if not math.isfinite(size) or size < 1e-9 or len(v) != 640:
        raise ValueError('invalid embedding')
    return PACK.unpack(PACK.pack(*(x/size for x in v)))


def centroid(vectors):
    return normalized([math.fsum(col) for col in zip(*vectors, strict=True)])


def scaled(value):
    # Retain distinctions between two high cosines. Scores are not probabilities.
    return max(0., min(1., (value-.90)/.10))


@dataclass(frozen=True)
class Node:
    layer: int
    sources: tuple[str, ...]
    signature: str
    vectors: dict[str, tuple[float,...]]

    def pack(self):
        return [self.layer, self.sources, self.signature,
                {k:base64.b64encode(PACK.pack(*v)).decode('ascii')
                 for k,v in self.vectors.items()}]

    @classmethod
    def unpack(cls, item):
        level, sources, signature, fields = item
        if (type(level) != int or level not in ROLES or not isinstance(sources, list)
                or not sources or not all(isinstance(x, str) for x in sources)
                or not isinstance(fields, dict) or not fields.keys() <= ROLES[level]
                or not (ROLES[level]-set(FACETS)) <= fields.keys()):
            raise ValueError('invalid node')
        vectors = {}
        for k,b in fields.items():
            v = PACK.unpack(base64.b64decode(b, validate=True))
            if not abs(math.sumprod(v,v)-1.) < .0001:
                raise ValueError('invalid length')
            vectors[k] = v
        return cls(level, tuple(sources), signature, vectors)


@dataclass
class Nodes:
    nodes: dict[str,Node]
    stats: dict
    path: Path

    def detail(self, k):
        return self.nodes['d:'+k].vectors

    def summary(self, group):
        return self.nodes['s:'+group].vectors

    def category(self, label):
        return self.nodes['c:'+digest(label)].vectors

    def counts(self):
        return {name:sum(name in n.vectors for n in self.nodes.values())
                for name in sorted(set.union(*ROLES.values()))}


def _read(path, book, model, stats):
    try:
        fd = os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {},None
    with os.fdopen(fd, 'rb') as file:
        desc = os.fstat(fd)
        require(stat.S_ISREG(desc.st_mode) and desc.st_nlink == 1
                and desc.st_uid == os.getuid() and not desc.st_mode & 0o077, 'unsafe vector index')
        try:
            obj = json.load(file)
            data = obj['index']
            if digest(data) != obj['checksum'] or data['book'] != book:
                raise ValueError('wrong index')
            if data['model'] != model:
                stats['refresh'] = 'model_changed'
                return {}, None
            return {k:Node.unpack(v) for k,v in data['nodes'].items()},data['revision']
        except (ValueError, KeyError, TypeError, AttributeError, struct.error, OverflowError):
            stats['degraded'].append('invalid_cache')
            return {}, None


def _publish(path, data, check):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False,encoding='utf8') as f:
            tmp = Path(f.name)
            f.write(enc(dict(index=data, checksum=digest(data))))
            f.flush()
            os.fsync(f.fileno())
        require(check(), 'graph changed during indexing')
        os.replace(tmp, path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def build(root, book, view, check, *, revision='', encoder=None):
    """Caller serializes writes with the book lock. The cache supplies no record text."""
    root = Path(root)
    require(root.is_dir() and not root.is_symlink(), 'unsafe index directory')
    path = root/'nodes.mvindex'
    model = model_id()
    stats = dict(reused=0, rebuilt=0, encoded=0, degraded=[], layers=[0,0,0])
    old, rev = _read(path,uid(book),model,stats)
    nodes, groups, cats, memo = {}, defaultdict(list), defaultdict(set), {}

    def encode(s):
        if s not in memo:
            words, v = (encoder or analyze)(s)
            memo[s] = (words, normalized(v))
            stats['encoded'] += 1
        return memo[s]

    def add(key, layer, members, spec, compute):
        sig = digest([key, layer, members, spec])
        prev = old.get(key)
        if prev and prev.signature == sig and prev.sources == members and prev.layer == layer:
            nodes[key] = prev
            stats['reused'] += 1
        else:
            nodes[key] = Node(layer, members, sig, compute())
            stats['rebuilt'] += 1
        stats['layers'][layer-1] += 1

    def detail(text, labels):
        terms, vector = encode(text)
        result = dict(full=vector, scope=encode('、'.join(labels))[1])
        for role, phrase in extract(text, terms).items():
            require(role in FACETS and phrase in text and phrase.strip(), 'unsupported vector facet')
            if phrase != text:
                result[role] = encode(phrase)[1]
        return result

    for k in sorted(view):
        r = view[k]
        require(r['id'] == k and r['text'].strip(), 'unbound row')
        group = r['group']
        labels = tuple(sorted(set(r['categories']))) or ('待归类记忆',)
        groups[group].append(k)
        for label in labels:
            cats[label].add(k)
        add('d:'+k, 1, (k,), [r['text'], labels], lambda:detail(r['text'],labels))

    for group, keys in groups.items():
        title = view[keys[0]]['summary']
        require(all(view[i]['summary'] == title for i in keys),'inconsistent group')
        children = [nodes['d:'+i] for i in keys]
        add('s:'+group, 2, tuple(keys), [title,[x.signature for x in children]],
            lambda:dict(summary=encode(title or view[keys[0]]['text'])[1],
                        details=centroid([x.vectors['full'] for x in children])))

    # A group may mix multiple labels. Never attribute its entire summary to
    # one label unless every source of that summary also carries this label.
    def event_vector(keys):
        grouped=defaultdict(list)
        for k in keys:
            grouped[view[k]['group']].append(k)
        vectors=[]
        for g,selected in grouped.items():
            if selected==groups[g]:
                vectors.append(nodes['s:'+g].vectors['summary'])
            else:
                vectors.append(centroid([nodes['d:'+k].vectors['full'] for k in selected]))
        return centroid(vectors)

    for label, members in cats.items():
        keys=tuple(sorted(members))
        deps=[(k, nodes['d:'+k].signature, nodes['s:'+view[k]['group']].signature) for k in keys]
        add('c:'+digest(label), 3, keys, [label,deps],
            lambda:dict(label=encode(label)[1],events=event_vector(keys)))

    if old.keys() != nodes.keys() or stats['rebuilt'] or rev != revision:
        _publish(path, dict(book=book, model=model, revision=revision,
                            nodes={k:v.pack() for k,v in nodes.items()}), check)
    else:
        require(check(), 'graph changed before reuse')
    return Nodes(nodes, stats, path)


def similarities(query, node):
    """Compare corresponding roles only. Missing evidence has no score."""
    return {role:math.sumprod(query[role],node[role])
            for role in ('full',*FACETS) if role in node and role in query}
