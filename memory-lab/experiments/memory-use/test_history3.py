import datetime as dt,unittest,uuid
from engine import Memory,Stale
class Original(unittest.TestCase):
    def test_explicit_history_recovers_old_user_turns_not_silenced_or_ambient(self):
        with Memory('p'+uuid.uuid4().hex[:8]) as m:
            old=dt.datetime.now().astimezone()-dt.timedelta(days=210)
            v=m.save('保留旧相机的原因是机背刻着奶奶的小名。',quote='那台老相机我不卖了，机背还刻着奶奶的小名呢。',when=old,recorded_at=old)['version']
            self.assertFalse(m.recall('机背刻着奶奶的小名呢。')['records'])
            self.assertEqual(m.lookup('老相机怎么又不卖了，帮我找原话。')['matches'][0]['version'],v)
            self.assertEqual(m.past('老相机')[0]['version'],v)
            m.act('mute',v)
            self.assertFalse(m.past('老相机'))
    def test_date_is_not_substring(self):
        with Memory('p'+uuid.uuid4().hex[:8]) as m:
            m.save('11月19日我和秦川去金桥文化馆录音。')
            x=m.save('11月9日我和秦川去松林巷的老剧院录音。')['version']
            for d in ['11月9号','十一月九日','11月09日']:
                got=m.lookup(d+'我和秦川在哪儿录的音？')['matches']
                self.assertEqual([r['version'] for r in got],[x])
    def test_same_name_second_record_stays_in_scope_until_disambiguated(self):
        with Memory('p'+uuid.uuid4().hex[:8]) as m:
            m.save('白塔馆的《月亮邮差》12月29日到期。')
            m.save('江畔馆的《月亮邮差》1月6日到期。')
            got=m.lookup('我那本《月亮邮差》哪天到期？')
            self.assertEqual(len(got['matches']),2)
            self.assertTrue(got['ambiguous'])
