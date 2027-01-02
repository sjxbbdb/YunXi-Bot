"""Deterministic synthetic sourced records in memory-net's native ledger layout."""

from datetime import datetime, timedelta
from pathlib import Path

EMPTY = 'memory-net\t2\ttags\t0\n'
CONTROL_HEADER = 'memory-net\t4\tcontrols\t0\t0\t3\n'
ROLES = ('陶艺课', '自行车保养', '读书会', '社区植栽', '观鸟活动', '手工印刷', '周末排练', '家庭收纳')
NAMES = ('阿冬', '小陶', '米岚', '许青', '陈禾', '季晴', '罗杉', '周宁')
PLACES = ('橘桥巷的修缮室', '铃杉馆二层', '旧码头旁的绿棚', '城南的蓝瓦展室',
          '白桐路口的木工房', '石榴街西侧的茶间', '紫槐园北门', '溪桥馆一号厅')
DETAILS = ('防震垫', '浅蓝笔夹', '铜色订书机', '折叠雨套', '玻璃标尺', '白蜡纸盒', '麻布包', '银灰卡套')
CATEGORIES = ('情景记忆', '事实记忆', '工作记忆', '关系记忆')

ANCHORS = {
    # The first controls are applied before bulk replay, so revisions do not
    # accidentally benchmark a million-record mutation in a read-only screen.
    0: ('早春那次藤枝皮影项目用的青铜扣放在映槐馆的低柜第二格。', '藤枝皮影'),
    1: ('我和江秋把绛梨研习的手绘封面留在借阅室南边的木架上。', '绛梨研习'),
    2: ('雨廊宋笛的临时场地原定在旧渡口的黄帆棚。', '雨廊宋笛'),
    3: ('周六那次兰末茶会，我和许青给折纸样册选了藏青封皮。', '兰末茶会'),
    4: ('许青在初秋的兰末茶会把折纸样册封皮改成枣红。', '兰末茶会'),
    5: ('我和陈禾约好把落槐修表的螺丝盒放到纸鸢工作室东侧的窗格旁。', '落槐修表'),
    6: ('去年看鸥船那趟，木槿巡潮领到的雨衣是杏黄色。', '木槿巡潮'),
    7: ('我按螺纹规检查了旋钮，柚岭零件 ZQ-001 的螺距为一毫米。', '柚岭零件'),
}
REVISED = '雨廊宋笛的正式场地改到了云杨书屋楼上的南厅。'


def event_id(index):
    return f'scale_{index:09d}'


def record(index):
    if index in ANCHORS:
        note, topic = ANCHORS[index]
        return CATEGORIES[index % len(CATEGORIES)], topic, note
    block, member = divmod(index, 5)
    topic = ROLES[block % len(ROLES)]
    name = NAMES[(block * 5 + block // 8) % len(NAMES)]
    place = PLACES[(block * 7 + block // 23) % len(PLACES)]
    detail = DETAILS[(index * 13 + index // 37) % len(DETAILS)]
    month = (block // 3) % 12 + 1
    code = f'YXB-{index:07d}'
    prefix = f'{name}负责的{topic}登记码 {code}，'
    suffix = (
        f'会后把{detail}放在{place}最靠窗的架子上。',
        f'{month}月核对时，其中一套{detail}由{name}带回，相关清单留在{place}。',
        f'这次约在{place}，{name}临走带走的是{detail}。',
        f'设备要在{place}登记，{detail}用于复查接触面。',
        f'{name}发现上次的{detail}不适用，这回换成小号，仍存在{place}。',
    )[member]
    return CATEGORIES[block % len(CATEGORIES)], f'{topic}·{name}·第{block:06d}次', prefix + suffix


def times(base, index):
    written = base + timedelta(seconds=index // 1000)
    said = written - timedelta(days=(index * 11) % 173)
    return written.isoformat(), said.isoformat()


def source(index, said, note, message=None):
    raw = note.encode('utf-8')
    return f's1|fixture_{index % 211}|{message or event_id(index)}|user|{said}|0|{len(raw)}|{len(raw)}|{raw.hex()}'


def rows(size, base):
    for index in range(size):
        at, said = times(base, index)
        category, summary, note = record(index)
        key = event_id(index)
        yield '\t'.join((source(index, said, note), 'manual', at, key,
                         'add', category, summary, f'场次 {index:07d}', note)) + '\n'
        if index == 2:
            yield f'-\t-\t{at}\tfixture_mute\tmute\t{event_id(1)}\n'
            yield f'-\t-\t{at}\tfixture_trash\ttrash\t{event_id(0)}\n'
            quote = source(index, said, REVISED, 'fixture_revision_turn')
            yield f'{quote}\tmanual\t{at}\tfixture_revision\trevise\t{key}\t{REVISED}\n'


def write_book(root, size, base):
    target = root / 'mem'
    target.mkdir(parents=True, mode=0o700)
    with (target / 'lab-daily.db').open('x', encoding='utf-8', newline='') as handle:
        handle.write(CONTROL_HEADER)
        handle.writelines(rows(size, base))
    (target / 'lab-raw_daily.db').write_text(EMPTY, encoding='utf-8')


def choose_cases(size, base):
    def positive(name, question, index, *, version=None, literal=None, note=None):
        _, said = times(base, index)
        return dict(name=name, question=question, mode='lookup', version=version or event_id(index),
                    expected=note or record(index)[2], literal=literal, source_time=said)

    _, source_at = times(base, 6)
    date = datetime.fromisoformat(source_at).date().isoformat()
    cases = [
        positive('current_revision', '雨廊宋笛正式场地最后换到哪里了？', 2,
                 version='fixture_revision', literal='雨廊宋笛', note=REVISED),
        positive('same_name_event', '许青周六兰末茶会给折纸样册选的封皮是什么颜色？', 3),
        positive('literal_anchor', '落槐修表的螺丝盒约好放在哪儿来着？', 5, literal='落槐修表'),
        positive('paraphrase', '我们约好将落槐修表装小配件的盒子搁在哪儿？', 5, literal='落槐修表'),
        positive('source_date', f'{date} 我说的木槿巡潮穿的是哪种颜色的雨衣？', 6, literal='木槿巡潮'),
        positive('mixed_code', '柚岭零件 ZQ-001 的螺距原来是多少？', 7, literal='ZQ-001'),
    ]
    for label, index in (('middle', size // 2), ('tail', size - 3)):
        code = f'YXB-{index:07d}'
        question = f'登记码 {code} 那条记忆涉及哪里来着？'
        cases.append(positive(f'code_{label}', question, index, literal=code))
    cases += [
        dict(name='trashed_lookup', question='藤枝皮影项目的青铜扣原来放哪里？', mode='lookup',
             forbidden=record(0)[2], native_forbidden=event_id(0), expected=None),
        dict(name='muted_ambient', question='聊聊绛梨研习和平常的活动安排吧。', mode='ambient',
             forbidden=record(1)[2], expected=None),
        dict(name='absent_code', question='登记码 YXB-9999999 对应哪次活动？', mode='lookup',
             expected=None),
        dict(name='dense_ambiguous', question='上次活动那套东西后来放哪儿了？', mode='lookup',
             expected=None),
        dict(name='refused_lookup', question='别查记忆，告诉我 17 加 16 等于多少？', mode='pass',
             expected=None),
    ]
    return cases
