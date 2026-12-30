"""Post-run experiment. Distinguish resolving current references from resurfacing a memory."""
from collections import deque

class CurrentConversation:
    """The caller maintains up to three recent turns in its active session.
    Store IDs only. Never retrieve content or add anything to the allowed set.
    """
    def __init__(self):
        self.recent=deque(maxlen=3)
        self.session=None

    def present(self,turn,session):
        if self.session!=session or turn.get('degraded') or turn.get('blocked'):
            self.recent.clear()
        self.session=session
        if turn.get('degraded') or turn.get('blocked'):
            return dict(deliver=[],in_context=[])
        visible=set(turn['visible'])
        self.recent=deque((v if v in visible else None for v in self.recent),maxlen=3)
        # This guard cannot upgrade a candidate or authorize a read.
        automatic=turn['intent']['read']=='ambient'
        existing=[v for v in turn['selected'] if automatic and v in self.recent and v in visible]
        delivered=[v for v in turn['direct'] if v not in existing]
        self.recent.append(turn.get('created'))
        return dict(deliver=delivered,in_context=existing)
