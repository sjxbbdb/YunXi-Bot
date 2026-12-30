"""Session boundary for the isolated prototype. Own no ledger writes or model credentials."""
from wake import activate,Attention,inspect
from delivery import ReplyWindow
from plan import gate
from context import Stale,require

class Conversation:
    def __init__(self):
        self.attention=Attention()
        self.delivery=ReplyWindow()
        self.session=None
        self.used=set()
        self.previous=[]
        self.pending=False

    def turn(self,m,r,session,call):
        """Call before writing this message. Append the received write ID via committed."""
        require(not self.pending,'prior turn still pending')
        if self.session!=session:
            self.__init__()
            self.session=session
        if gate(r['text']):
            self.__init__()
            return dict(pick='',deliver='',blocked=True)
        try:
            revision,now=inspect(m,r)
            # An excerpt whose permission/version changed cannot anchor a pronoun.
            if any(v and v not in now for s,v in self.previous):
                self.previous.clear()
                self.attention=Attention()
                self.delivery=ReplyWindow()
            result=activate(m,r,[s for s,v in self.previous],call,
                heat=self.attention.peek(session),used=self.used,
                in_context={v for s,v in self.previous if v})
            end,visible=inspect(m,r)
            require(revision==end and (not result['pick'] or result['pick'] in visible),'late revision change')
        except Stale as ex:
            self.__init__()
            return dict(pick='',deliver='',error=str(ex),degraded=True)
        chosen=self.delivery.take(session,r['text'],result)
        if result.get('degraded') or result.get('blocked'):
            self.__init__()
            return dict(result,deliver='')
        if chosen:self.used.add(chosen)
        self.attention.advance(chosen,bool(chosen and result['scores']['own']),session)
        self.previous=(self.previous+[(r['text'],None)])[-3:]
        self.pending=True
        return dict(result,deliver=chosen,revision=revision)

    def committed(self,created=None):
        if self.pending:
            self.previous[-1]=(self.previous[-1][0],created)
            self.pending=False
