"""Isolated v4 memory facade, opt-in named vectors and G2 reply routing."""
from context import require, Stale
from engine import Memory, stamp
from wake import inspect, rank
from mv_store import build


class Indexed:
    def get_at(self,r,*args):
        return self.data('--at',r['at'],*args)

    def sync_nodes(self,r,rev,view,*,encoder=None):
        with self.lock():
            def current():
                return inspect(self,r)==(rev,view)
            require(current(), 'stale index input')
            return build(self.cache,self.book,view,current,revision=rev,encoder=encoder)

    def index_at(self,at=None):
        r = dict(at=at or stamp())
        return self.sync_nodes(r,*inspect(self,r))


class VectorMemory(Indexed, Memory):
    """Locally materialize the graph after commit. A cache failure is not a failed save."""
    def __init__(self, book, *, create=True):
        super().__init__(book,cloud=False,create=create)

    def get_at(self,r,*args):
        old=super().get_at(r,*args)
        if args==('wake-view',):
            # Keep the scoring clock fixed, but re-check actual eligibility on
            # every release. Decay changes with time and is not an ACL change.
            now=self.data('--at',stamp(),'wake-view')
            require(old['revision']==now['revision'] and
                    {a['id'] for a in old['records']}=={b['id'] for b in now['records']},
                    'eligibility changed during operation')
        return old

    def _write(self,op,args,raw=False,*args_after_raw,**kwargs):
        receipt=super()._write(op,args,raw,*args_after_raw,**kwargs)
        if not raw:
            try:
                status=self.index_at().stats
                receipt['vectors']=status
                if status['degraded']:
                    receipt.update(degraded=True,reason=','.join(status['degraded']))
            except (ValueError,OSError,RuntimeError,TypeError,KeyError) as error:
                receipt.update(degraded=True, reason='vector_index:'+type(error).__name__)
        return receipt

    def chat(self,text,session,previous,call,window):
        """Use conditional review before generation. The caller supplies transport."""
        from graph_first import chat
        return chat(self,text,stamp(),session,previous,call,window,demand=True)

    def search(self,text,previous=()):
        """Local diagnostics on the current permitted view. For chat use graph_first.chat."""
        r=dict(text=text,at=stamp())
        rev,view=inspect(self,r)
        nodes=self.sync_nodes(r,rev,view)
        matches,signals=rank(text,list(previous)[-3:],dict(kind='',cue=''),view,nodes=nodes,explain=True)
        require(inspect(self,r)==(rev,view),'stale local results')
        return nodes.stats, matches, signals
