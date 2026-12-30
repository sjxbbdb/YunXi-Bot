"""Local evidence ranking. No evidence or permissions are created by high cosine."""
import math
from facets import extract
from mv_store import normalized, scaled, similarities
from native_nl import analyze

WEIGHT = dict(object=1, action=1.4, scene=.45, condition=1.3,
              outcome=1, experience=.65, scope=.2)


def sentence_score(cos):
    # Keep broad recall on the system's Chinese sentence model while leaving
    # headroom for near neighbours that the old 0.96 ceiling made inseparable.
    return min(.96, max(0., (cos-.90)*16)) + max(0., min(1.,cos)-.96)


class Query:
    def __init__(self, text, nodes, records):
        self.nodes = nodes
        self.words, v = analyze(text)
        self.roles = {'full':normalized(v)}
        self.phrases=extract(text,self.words)
        self.full = self.roles['full']
        self.text = text
        phrase = self.phrases.get('object','')
        if 2 <= len(phrase) <= 24 and any(
                phrase in row['text'] and 'object' in nodes.detail(k)
                for k, row in records.items()):
            self.roles['object'] = self.full if phrase == text else normalized(analyze(phrase)[1])

    def secondary(self, keys, base):
        # Delay the extra query embeddings until a tie or explicit inspection.
        available = {role for key in keys for role in self.nodes.detail(key)}
        for name, phrase in self.phrases.items():
            if name in available and name not in self.roles:
                self.roles[name] = self.full if phrase == self.text else normalized(analyze(phrase)[1])
        for key in keys:
            base[key]['roles'].update(similarities(self.roles, self.nodes.detail(key)))
        self.fuse({key:base[key] for key in keys})

    @staticmethod
    def top(keys, primary, scores, limit):
        # A single uncertain phrase must not overrule stronger graph evidence.
        return sorted(keys, key=lambda k:(-primary(k), -scores[k].get('facet_delta',0.), k))[:limit]

    def exact_object(self, note, values):
        # Vector equality alone cannot establish identity. Bind both sides to
        # a literal phrase. This is an ordering hint, never a permission.
        phrase=self.phrases.get('object','')
        return (2<=len(phrase)<=24 and phrase in note and
                values.get('object',0)>.99999)

    def detail(self, key):
        vecs = self.nodes.detail(key)
        values = similarities(self.roles,vecs)
        values['scope'] = math.sumprod(self.full,vecs['scope'])
        return sentence_score(values['full']), values

    @staticmethod
    def fuse(base):
        # Phrases and full sentences have different cosine distributions.
        # Compare only candidates with the same named evidence, centring
        # tied ranks at zero. An absent or unique phrase contributes nothing.
        for s in base.values():
            s['facet_delta']=0.
        for role, weight in WEIGHT.items():
            observed=[s for s in base.values() if role in s['roles']]
            if len(observed)<2:
                continue
            observed.sort(key=lambda s:s['roles'][role])
            start=0
            while start<len(observed):
                last=start
                while last+1<len(observed) and observed[last+1]['roles'][role]==observed[start]['roles'][role]:
                    last+=1
                rank=(start+last)/(len(observed)-1)-1
                for result in observed[start:last+1]:
                    result['facet_delta'] += weight*rank
                start=last+1
        for s in base.values():
            s['facet_delta']=.025*math.tanh(s['facet_delta'])

    def group(self, group):
        vs = self.nodes.summary(group)
        return sum(w*sentence_score(math.sumprod(self.full,vs[k]))
                   for k,w in [('summary',.7),('details',.3)])

    def category(self, name):
        vs = self.nodes.category(name)
        return sum(w*scaled(math.sumprod(self.full,vs[k]))
                   for k,w in [('label',.25),('events',.75)])
