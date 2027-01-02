"""Check all 24 blind queries directly against the deterministic 100k fixture."""

import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
FIXTURE = Path(__file__).resolve().parent
sys.path.insert(0, str(FIXTURE))
import scale_fixture as fixture

SIZE = 100_000
BASE = datetime.fromisoformat("2026-12-30T07:00:00+08:00")
ASKED = date(2027, 1, 2)
DATE_EXPRESSIONS = {
    "元旦前两天": ASKED.replace(day=1) - timedelta(days=2),
    "四天前": ASKED - timedelta(days=4),
    "这周一": ASKED - timedelta(days=ASKED.weekday()),
    "上周日": ASKED - timedelta(days=ASKED.weekday() + 1),
    "圣诞节当天": date(ASKED.year - 1, 12, 25),
    "平安夜那天": date(ASKED.year - 1, 12, 24),
    "国庆节当天": date(ASKED.year - 1, 10, 1),
    "十一月最后一天": date(ASKED.year - 1, 12, 1) - timedelta(days=1),
}
ACTIONS = (
    re.compile(r"会后把(.+?)放在(.+?)最靠窗的架子上。"),
    re.compile(r"(\d+)月核对时，其中一套(.+?)由(.+?)带回，相关清单留在(.+?)。"),
    re.compile(r"这次约在(.+?)，(.+?)临走带走的是(.+?)。"),
    re.compile(r"设备要在(.+?)登记，(.+?)用于复查接触面。"),
    re.compile(r"(.+?)发现上次的(.+?)不适用，这回换成小号，仍存在(.+?)。"),
)

CHECKS = {'c_link_01': (('社区植栽', '周宁', '白桐路口的木工房'),
               ((0, '银灰卡套', 'source', 8), (1, '玻璃标尺', 'reconcile', 8)),
               2,
               ('item',)),
 'c_link_02': (('家庭收纳', '罗杉', '石榴街西侧的茶间'),
               ((0, '玻璃标尺', 'source', 12), (2, '麻布包', 'source', 11)),
               4,
               ('item',)),
 'c_link_03': (('社区植栽', '陈禾', '石榴街西侧的茶间'),
               ((0, '浅蓝笔夹', 'source', 11), (3, '防震垫', 'source', 10)),
               4,
               ('item',)),
 'c_link_04': (('读书会', '米岚', '铃杉馆二层'), ((0, '防震垫', 'source', 8), (4, '玻璃标尺', None, None)), 1, ('item',)),
 'c_link_05': (('观鸟活动', '米岚', '白桐路口的木工房'),
               ((1, '折叠雨套', 'reconcile', 9), (2, '防震垫', 'source', 10)),
               3,
               ('item',)),
 'c_link_06': (('陶艺课', '小陶', '铃杉馆二层'),
               ((1, '铜色订书机', 'source', 9), (3, '玻璃标尺', 'source', 9)),
               0,
               ('item',)),
 'c_link_07': (('家庭收纳', '季晴', '紫槐园北门'),
               ((1, '防震垫', 'reconcile', 12), (4, '银灰卡套', 'source', 7)),
               0,
               ('item',)),
 'c_link_08': (('读书会', '阿冬', '石榴街西侧的茶间'),
               ((2, '防震垫', 'source', 9), (3, '白蜡纸盒', 'source', 9)),
               1,
               ('item',)),
 'c_link_09': (('自行车保养', '季晴', '石榴街西侧的茶间'),
               ((2, '麻布包', 'source', 12), (4, '防震垫', 'source', 11)),
               0,
               ('item',)),
 'c_link_10': (('周末排练', '季晴', '溪桥馆一号厅'),
               ((3, '铜色订书机', 'source', 12), (4, '银灰卡套', 'source', 11)),
               2,
               ('item',)),
 'c_link_11': (('社区植栽', '季晴', None),
               ((0, '铜色订书机', 'source', 10), (2, '白蜡纸盒', None, None)),
               4,
               ('place', 'item')),
 'c_link_12': (('家庭收纳', None, '橘桥巷的修缮室'),
               ((0, '玻璃标尺', 'source', 11), (3, '折叠雨套', None, None)),
               1,
               ('person', 'item')),
 'c_link_13': (('观鸟活动', '陈禾', None),
               ((0, '折叠雨套', 'source', 10), (4, '防震垫', None, None)),
               3,
               ('place', 'item')),
 'c_link_14': (('手工印刷', None, '铃杉馆二层'),
               ((1, '折叠雨套', None, None), (4, '铜色订书机', 'source', 11)),
               2,
               ('person', 'item')),
 'c_link_15': (('自行车保养', '陈禾', None),
               ((2, '铜色订书机', 'source', 9), (3, '防震垫', None, None)),
               4,
               ('place', 'item')),
 'c_link_16': (('陶艺课', '罗杉', None),
               ((3, '铜色订书机', None, None), (4, '防震垫', 'source', 10)),
               0,
               ('place', 'item')),
 'c_date_01': ('2026-12-30', 0, ('社区植栽', '小陶', '紫槐园北门', None), 'item'),
 'c_date_02': ('2026-12-29', 1, ('社区植栽', '罗杉', '旧码头旁的绿棚', None), 'item'),
 'c_date_03': ('2026-12-28', 2, ('周末排练', None, '旧码头旁的绿棚', '折叠雨套'), 'person'),
 'c_date_04': ('2026-12-27', 4, ('家庭收纳', '罗杉', None, '折叠雨套'), 'place'),
 'c_date_05': ('2026-12-25', 3, ('手工印刷', '罗杉', None, '折叠雨套'), 'place'),
 'c_date_06': ('2026-12-24', 1, ('读书会', None, '铃杉馆二层', '银灰卡套'), 'person'),
 'c_date_07': ('2026-10-01', 2, ('周末排练', '许青', '白桐路口的木工房', None), 'item'),
 'c_date_08': ('2026-11-30', 4, ('观鸟活动', '阿冬', None, '玻璃标尺'), 'place')}


@dataclass(frozen=True)
class Entry:
    id: int
    role: str
    person: str
    place: str
    item: str
    action: int
    said: date
    reconcile: int | None


def require(condition, label, description):
    if not condition:
        raise AssertionError(f"{label}: {description}")


def read_fixture():
    blocks = defaultdict(dict)
    all_rows = []
    for index in range(SIZE):
        if index in fixture.ANCHORS:
            continue
        _, title, note = fixture.record(index)
        role, person, _ = title.split("·")
        suffix = note.split("，", 1)[1]
        block, action = divmod(index, 5)
        match = ACTIONS[action].fullmatch(suffix)
        require(match is not None, "fixture", "action text differs")
        fields = match.groups()
        reconcile = None
        if action == 0:
            item, place = fields
        elif action == 1:
            month, item, actor, place = fields
            reconcile = int(month)
            require(actor == person, "fixture", "reconcile actor differs")
        elif action == 2:
            place, actor, item = fields
            require(actor == person, "fixture", "departing actor differs")
        elif action == 3:
            place, item = fields
        else:
            actor, item, place = fields
            require(actor == person, "fixture", "replacement actor differs")
        _, said = fixture.times(BASE, index)
        row = Entry(index, role, person, place, item, action, datetime.fromisoformat(said).date(), reconcile)
        blocks[block][action] = row
        all_rows.append(row)
    return blocks, all_rows


def matches(row, fields, values):
    return all(value is None or getattr(row, field) == value for field, value in zip(fields, values))


def version(row):
    return fixture.event_id(row.id)


def link_checks(case, spec, blocks):
    name, question = case["name"], case["question"]
    context, clues, target_action, answer_fields = spec
    require(len({clue[0] for clue in clues} | {target_action}) == 3, name, "actions are not distinct")
    groups = []
    alternatives = []
    for action, item, clock, month in clues:
        require(item in question, name, "clue item missing from question")
        found = {}
        for block_id, block in blocks.items():
            row = block.get(action)
            if row is None or target_action not in block:
                continue
            if not matches(row, ("role", "person", "place"), context) or row.item != item:
                continue
            if clock == "source" and row.said.month != month:
                continue
            if clock == "reconcile" and row.reconcile != month:
                continue
            found[block_id] = block[target_action]
        answers = {tuple(getattr(row, field) for field in answer_fields) for row in found.values()}
        require(len(found) > 1 and len(answers) > 1, name, "single clue identifies the target or its answer")
        groups.append(found)
        alternatives.append(len(found))

    intersection = groups[0].keys() & groups[1].keys()
    require(len(intersection) == 1, name, "combined clues are not unique")
    return [groups[0][next(iter(intersection))]], answer_fields, alternatives


def date_checks(case, spec, rows):
    name, question = case["name"], case["question"]
    said, action, context, answer = spec
    calendar_days = [day.isoformat() for phrase, day in DATE_EXPRESSIONS.items() if phrase in question]
    require(calendar_days == [said], name, "date phrase does not resolve to expected date")
    require(sum(value is not None for value in context) == 3, name, "activity and two other conditions required")
    found = [row for row in rows if row.said.isoformat() == said and row.action == action
             and matches(row, ("role", "person", "place", "item"), context)]
    return found, (answer,), ()


def verify(cases):
    counts = Counter(case["family"] for case in cases)
    require(counts == {"linked_clues": 16, "source_date": 8}, "file", "unexpected category counts")
    require(set(CHECKS) == {case["name"] for case in cases}, "file", "missing or unknown case")
    old_blocks = set()
    for name in ("fresh", "second", "a", "b"):
        for case in json.loads((FIXTURE / f"{name}.json").read_text(encoding="utf-8")):
            for value in case["versions"]:
                match = re.fullmatch(r"scale_(\d+)", value)
                if match:
                    old_blocks.add(int(match[1]) // 5)
    blocks, rows = read_fixture()
    require(len(rows) + len(fixture.ANCHORS) == SIZE, "fixture", "unexpected number of records")
    seen = set()
    alternatives = []
    for case in cases:
        name, question = case["name"], case["question"]
        require(name.startswith("c_") and case["min_size"] == SIZE, name, "incorrect metadata")
        require(not re.search(r"登记码|YXB-|scale_|第\s*[0-9０-９]+\s*次", question), name, "identifier leakage")
        if case["family"] == "linked_clues":
            found, answer_fields, counts = link_checks(case, CHECKS[name], blocks)
            alternatives.extend(counts)
        else:
            found, answer_fields, _ = date_checks(case, CHECKS[name], rows)
        require(len(found) == 1, name, "target is not unique")
        target = found[0]
        require(case["versions"] == [version(target)], name, "target version disagrees with predicates")
        require(SIZE // 10 <= target.id < SIZE, name, "target is outside the final 90 percent")
        block = target.id // 5
        require(block not in seen and block not in old_blocks, name, "target event repeats")
        seen.add(block)
        for field in answer_fields:
            require(getattr(target, field) not in question, name, "answer appears verbatim")
    print(f"Verified {len(cases)} unique targets across {SIZE:,} records; "
          f"all 32 individual clues have {min(alternatives)}–{max(alternatives)} event candidates "
          "and multiple answers; no target event overlap.")


if __name__ == "__main__":
    cases = Path(__file__).with_name("c.json")
    verify(json.loads(cases.read_text(encoding="utf-8")))
