import unittest,uuid
from server import Session
class Context(unittest.TestCase):
    def setUp(self):
        self.s=Session('scope'+uuid.uuid4().hex[:10],'offline')
        self.addCleanup(self.s.close)
        self.wire=[]
        def watch(kind,instructions,data,validator):
            self.wire.append((kind,data))
            if kind=='review':return validator({'i':0,'why':'uncertain'})
            return validator(dict(use=False,reply='收到'))
        self.s.model=watch
    def send(self,text):
        return self.s.handle(dict(op='chat',text=text,session='case'))
    def test_topic_change(self):
        self.send('正准备带家里的老金毛在院子里转转。')
        self.send('今天谁也不想理。')
        self.assertEqual([],self.wire[-1][1]['recent'])
        self.send('我只想自己待一会儿。')
        self.assertNotIn('老金毛',str(self.wire[-1]))
    def test_implicit_reference(self):
        self.send('小许家新来了只金毛幼犬。')
        self.send('它还没起名呢。')
        self.assertIn('金毛幼犬',str(self.wire[-1]))
    def test_explicit_topic_switch(self):
        self.send('小许家新来了只金毛幼犬。')
        self.send('换个话题，写一句早安。')
        self.send('还有别的说法吗？')
        self.assertNotIn('金毛幼犬',str(self.wire[-1]))
    def test_request_to_keep_local(self):
        for t in ['这句话只在本机说，不要上传。','请保密，别发给任何人。','别送到云端。','仅限本地处理。','这次不要联网。']:
            out=self.send(t)
            self.assertFalse(self.wire)
            self.assertFalse(out.get('pending'))
    def test_topic_change_by_command(self):
        self.send('刚路过青橘门。')
        self.send('帮我翻译一下 evening')
        self.send('那个用法对吗？')
        self.assertNotIn('青橘门',str(self.wire[-1]))
    def test_unrenderable_control(self):
        bad=self.send('记住，我的测试地点是青\x07橘门。')
        self.assertFalse(bad.get('pending'))
        self.assertTrue(self.send('你好啊')['ok'])
    def test_disclose_verbatim_binding(self):
        self.s.model=None
        source='请记住，我的登山鞋在鞋柜。'
        a=self.send(source)
        self.assertIn(source,a['pending']['after'])
    def test_switch_before_same_turn_prompt(self):
        for q in ('不说这个，写一句早安。','说点别的，今天好吗？'):
            self.send('公园的小狗叫阿胶。')
            self.send(q)
            self.assertNotIn('阿胶',str(self.wire[-1]))
    def test_implicit_reference_after_a_reset(self):
        self.send('我在花园给小猫梳毛。')
        self.send('另一个问题，昨天散步遇到了小白狗。')
        self.send('它有多大？')
        self.assertNotIn('小猫',str(self.wire[-1]))
