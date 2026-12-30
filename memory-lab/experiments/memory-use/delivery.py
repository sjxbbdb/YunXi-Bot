"""Post-selection delivery gate. Session-local IDs only. No permission to add or fetch facts."""
import re
from collections import deque
from plan import gate
REQUEST=re.compile(r'[?？]|哪[个里边天次家种条位]|什么|怎么|多[久少]|几点|几时|谁|吗[。！ ]?$|能否|要不要|可不可以|来着|帮我|请你|麻烦你|说说|再说一遍|查一下|告诉我|提醒我|记得')
class ReplyWindow:
    def __init__(self):
        self.session=None
        self.shown=deque(maxlen=2)
    def take(self,session,text,proposal):
        if session!=self.session:
            self.shown.clear()
            self.session=session
        if proposal.get('degraded') or proposal.get('blocked') or gate(text):
            self.shown.clear()
            return ''
        pick=proposal['pick']
        asked=proposal.get('decision',{}).get('mode') in ('lookup','advice') and REQUEST.search(text)
        if pick and pick in self.shown and not asked:pick=''
        self.shown.append(pick)
        return pick
