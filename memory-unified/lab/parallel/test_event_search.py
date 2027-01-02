"""The ranker may use permitted event links, never the question IDs or fixture labels."""
import unittest
from test_branches import build, vector, QueryEngine, Residency


def node(i, group, text, **meta):
    return dict(id=str(i), text=text, group=group, summary='器材', ambient=True,
                categories=['记录'], neighbors=[], **meta)


class EventSearchTests(unittest.TestCase):
    def test_sparse_clues_converge_on_same_event_and_select_sibling(self):
        data = []
        for j in range(32):
            group = str(j)
            data.extend([node(3*j, group, '小向开了蓝柜' if j%2 else '小向开了红柜'),
                         node(3*j+1, group, '录音笔交给了唐星' if j in (0,27) else '纸巾交给了宣宁'),
                         node(3*j+2, group, '电池充电时长写在绿本上')])
        for count in (1,4):
            with QueryEngine(build(data),count,Residency) as search:
                result = search.find('小向开了蓝柜，录音笔交给了唐星。同场的电池充电时长写在哪？', vector(601))
                self.assertIn('83',result.ids)
                self.assertLessEqual(result.reads,6)
                self.assertEqual(search.unload(),len(result.ids))

    def test_occurrence_is_a_fact_not_a_row_offset(self):
        data = [node(j, str(j), '阿林周会的投影设备', ordinal=j+10) for j in range(24)]
        data[-1]['ordinal']=126
        with QueryEngine(build(data),1,Residency) as search:
            for phrase in ('第一百二十六次','第0126轮'):
                self.assertEqual(search.find(phrase+'阿林周会的投影设备',vector(453)).ids[0],'23')

    def test_day_constraints_never_match_on_ingest_clock(self):
        data = [node(j,str(j),'会议散场时的录音',source_date='2024-02-28',
                     at='2024-02-29T12:00:00+08:00') for j in range(12)]
        data[-1]['source_date']='2024-02-29'
        with QueryEngine(build(data),1,Residency) as search:
            for phrase in ('二月最后一天','三月三日是今天，三天前','上周四','二月二十九号'):
                self.assertEqual(search.find(phrase+'说的会议录音',vector(599),as_of='2024-03-04').ids[0],'11')

    def test_relative_weekday_does_not_reuse_a_holiday_as_answer(self):
        from calendar_cues import resolve
        self.assertEqual(resolve('圣诞节前那个周日','2027-01-02'),{'2026-12-20'})
        self.assertEqual(resolve('2026年劳动节后的第二个周一','2027-01-02'),{'2026-05-11'})
        self.assertEqual(resolve('国庆节前几天','2027-01-02'),set())
        self.assertEqual(resolve('2026年圣诞节后的周五','2027-01-02'),{'2027-01-01'})

    def test_ambiguous_dates_do_not_get_a_fabricated_year_or_day(self):
        from calendar_cues import resolve, ordinal
        self.assertNotIn('2025-02-29',resolve('2025年二月最后一天','2024-03-04'))
        self.assertNotIn('2025-03-01',resolve('2025年2月29日','2024-03-04'))
        self.assertEqual(resolve('三天前',None),set())
        self.assertEqual(ordinal('第三次和第五次'),None)
        self.assertEqual(ordinal('第0次'),None)

    def test_changed_scope_or_blocked_nodes_cannot_give_union_bonus(self):
        data = [node(0,'a','蓝柜开了',blocked=['1']),node(1,'a','白板到货')]
        with QueryEngine(build(data),1,Residency) as search:
            result=search.find('蓝柜开了，白板到货', vector(0))
            self.assertEqual(result.event_support,0)
            data[0]['source_date']='2025-01-01'
            search.unload()
            with self.assertRaises(RuntimeError):
                search.find('蓝柜开了',vector(0))

    def test_explicit_source_day_wins_over_an_incidental_sibling_term(self):
        data = [node(0,'a','我把展柜的样品换大了',source_date='2026-09-03'),
                node(1,'a','超市北门的绿棚查收货物',source_date='2026-10-03')]
        with QueryEngine(build(data),1,Residency) as search:
            result=search.find('九月三号说过的展柜样品，超市北门的绿棚那件，换了什么？',vector(3))
            self.assertEqual(result.ids[0],'0')

    def test_rare_residual_character_breaks_ties_without_recalling_on_one_word(self):
        data = [node(j,str(j),'画室的月度物品放在后排') for j in range(64)]
        data[-1]['text']='画室的月度靠枕放在后排'
        with QueryEngine(build(data),1,Residency) as search:
            result=search.find('画室的月度抱枕搁在后排了吗',vector(601))
            self.assertIn('63',result.ids)

    def test_earlier_sentence_does_not_steal_the_focus_of_a_followup(self):
        data=[node(0,'a','黄金展柜货物签收后存在蓝屋'),
              node(1,'a','水杯交给了阿林')]
        with QueryEngine(build(data),1,Residency) as engine:
            self.assertEqual(engine.find('黄金展柜货物签收。水杯给谁？',vector(613)).ids[0],'1')

    def test_group_vote_arrival_order_matches_explicit_counts(self):
        import random
        from branch_retrieval import _leaders
        gen=random.Random(3182)
        for size in (1,4,5,9,31,64,67):
            masks = [gen.getrandbits(size) for _ in range(15)]
            expected = sorted(range(size),key=lambda i:-sum((mask>>i)&1 for mask in masks))
            self.assertEqual(_leaders(masks,(size+7)//8),expected)

    def test_source_month_stays_with_its_clause_when_events_have_both_months(self):
        notes=[]
        for i in range(18):
            a,b=('08','10') if i==17 else ('10','08')
            notes.extend((node(3*i,i,'十月红卡交给领队',source_date='2024-'+a+'-01'),
                          node(3*i+1,i,'八月蓝卡交给老师',source_date='2024-'+b+'-01'),
                          node(3*i+2,i,'集合地点在路口')))
        for count in (1,4):
            with QueryEngine(build(notes),count,Residency) as search:
                result=search.find('八月我说过红卡，十月提过蓝卡。集合地点在哪儿？', vector(601))
                self.assertIn('53',result.ids)
                after_pause=search.find('八月我说过，红卡交给领队，十月提过，蓝卡交给老师。集合地点在哪儿？',vector(601))
                self.assertIn('53',after_pause.ids)
                self.assertFalse(search.find('八月我说过。红卡交给领队，蓝卡交给老师。集合地点在哪儿？',vector(601)).event_support)
                self.assertFalse(search.find('八月红卡交给领队，十月蓝卡交给老师。集合地点在哪儿？',vector(601)).event_support)

    def test_tied_events_are_disambiguated_by_pairs_in_the_same_detail(self):
        notes=[]
        for i in range(10):
            a,b=('红卡','蓝卡') if i==9 else ('蓝卡','红卡')
            notes.extend((node(3*i,i,'交给领队的是'+a),node(3*i+1,i,'交给老师的是'+b),
                          node(3*i+2,i,'集合地点在路口')))
        for count in (1,4):
            with QueryEngine(build(notes),count,Residency) as search:
                result=search.find('红卡交给领队，蓝卡交给老师。集合地点在哪儿？',vector(601))
                self.assertIn('29',result.ids)

    def test_calendar_operations_respect_year_rollover_and_invalid_days(self):
        from calendar_cues import resolve
        day='2027-01-02'
        for phrase,want in [('去年二月最后一个周三','2026-02-25'),
                            ('上个月倒数第二个周日','2026-12-20'),
                            ('元旦前三天','2026-12-29'),('去年6/1','2026-06-01'),
                            ('2024年二月最后一天','2024-02-29'),('上个月第一天','2026-12-01')]:
            self.assertIn(want,resolve(phrase,day))
        self.assertFalse(resolve('上个月第六个周一',day))
        self.assertFalse(resolve('去年2/31',day))
        self.assertFalse(resolve('2/3',None))
