"""Verify D against fixture records and source timestamps without running retrieval."""

import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
FIXTURE = Path(__file__).resolve().parent
sys.path.insert(0, str(FIXTURE))
import scale_fixture as fixture

SIZE = 100_000
BASE = datetime.fromisoformat("2026-12-30T07:00:00+08:00")
MONTHS = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")
ACTIONS = (
    re.compile(r"会后把(?P<item>.+?)放在(?P<place>.+?)最靠窗的架子上。"),
    re.compile(r"(?P<review>\d+)月核对时，其中一套(?P<item>.+?)由(?P<actor>.+?)带回，相关清单留在(?P<place>.+?)。"),
    re.compile(r"这次约在(?P<place>.+?)，(?P<actor>.+?)临走带走的是(?P<item>.+?)。"),
    re.compile(r"设备要在(?P<place>.+?)登记，(?P<item>.+?)用于复查接触面。"),
    re.compile(r"(?P<actor>.+?)发现上次的(?P<item>.+?)不适用，这回换成小号，仍存在(?P<place>.+?)。"),
)


class Record(NamedTuple):
    index: int
    action: int
    role: str
    person: str
    place: str
    item: str
    month: int
    review: int | None


def read_fixture():
    blocks = defaultdict(dict)
    for index in range(SIZE):
        if index in fixture.ANCHORS:
            continue
        _, heading, note = fixture.record(index)
        role, person, _ = heading.split("·")
        action = index % 5
        match = ACTIONS[action].fullmatch(note.split("，", 1)[1])
        assert match is not None, index
        fields = match.groupdict()
        assert fields.get("actor", person) == person, index
        _, said = fixture.times(BASE, index)
        blocks[index // 5][action] = Record(
            index, action, role, person, fields["place"], fields["item"],
            datetime.fromisoformat(said).month,
            int(fields["review"]) if "review" in fields else None,
        )
    assert sum(len(block) for block in blocks.values()) + len(fixture.ANCHORS) == SIZE
    return blocks


def previous_blocks():
    paths = [HERE / f"{name}.json" for name in ("a", "b", "c")]
    paths.extend(HERE / f"{name}.json"
                 for name in ("fresh", "second"))
    return {
        int(match[1]) // 5
        for path in paths
        for case in json.loads(path.read_text(encoding="utf-8"))
        for version in case["versions"]
        if (match := re.fullmatch(r"scale_(\d+)", version))
    }


def index_clues(blocks):
    lookup = defaultdict(set)
    for number, block in blocks.items():
        for row in block.values():
            for person in (None, row.person):
                for place in (None, row.place):
                    clocks = (None, row.month, -row.review) if row.review is not None else (None, row.month)
                    for month in clocks:
                        lookup[(row.action, row.role, person, place, row.item, month)].add(number)
    return lookup


def answer_set(candidates, blocks, action, field):
    return {getattr(blocks[number][action], field) for number in candidates if action in blocks[number]}


# Each clue is (action, activity, person, place, item, source month).
# A blank person, place, or month means the wording does not supply that constraint.
# A negative month refers to the review month stated in the record.
CHECKS = {'d_link_01': ((2, '周末排练', '阿冬', None, '银灰卡套', 11),
               (4, '周末排练', '阿冬', None, '浅蓝笔夹', 10),
               1,
               'place'),
 'd_link_02': ((3, '自行车保养', None, '旧码头旁的绿棚', '玻璃标尺', 11),
               (4, '自行车保养', None, '旧码头旁的绿棚', '铜色订书机', 10),
               1,
               'person'),
 'd_link_03': ((4, '周末排练', None, '紫槐园北门', '防震垫', 9),
               (1, '周末排练', None, '紫槐园北门', '浅蓝笔夹', 11),
               2,
               'person'),
 'd_link_04': ((4, '家庭收纳', None, '铃杉馆二层', '白蜡纸盒', 10),
               (3, '家庭收纳', None, '铃杉馆二层', '防震垫', 11),
               2,
               'person'),
 'd_link_05': ((1, '陶艺课', None, '紫槐园北门', '银灰卡套', 9),
               (4, '陶艺课', None, '紫槐园北门', '麻布包', 7),
               2,
               'person'),
 'd_link_06': ((2, '家庭收纳', '小陶', None, '折叠雨套', 11),
               (0, '家庭收纳', None, '铃杉馆二层', '浅蓝笔夹', 12),
               4,
               'item'),
 'd_link_07': ((0, '手工印刷', None, '旧码头旁的绿棚', '折叠雨套', 8),
               (4, '手工印刷', None, '旧码头旁的绿棚', '银灰卡套', 7),
               1,
               'person'),
 'd_link_08': ((4, '读书会', '罗杉', None, '浅蓝笔夹', 10),
               (1, '读书会', '罗杉', None, '铜色订书机', 12),
               3,
               'place'),
 'd_link_09': ((0, '陶艺课', '阿冬', None, '玻璃标尺', 7),
               (4, '陶艺课', None, '铃杉馆二层', '防震垫', 11),
               3,
               'item'),
 'd_link_10': ((0, '读书会', '陈禾', None, '银灰卡套', 10), (4, '读书会', '陈禾', None, '折叠雨套', 9), 3, 'place'),
 'd_link_11': ((3, '观鸟活动', '阿冬', None, '浅蓝笔夹', None),
               (1, '观鸟活动', '阿冬', None, '麻布包', -9),
               2,
               'place'),
 'd_link_12': ((1, '自行车保养', '罗杉', None, '浅蓝笔夹', -2),
               (3, '自行车保养', '罗杉', None, '折叠雨套', 8),
               2,
               'place'),
 'd_link_13': ((1, '陶艺课', '季晴', None, '麻布包', -2),
               (0, '陶艺课', None, '溪桥馆一号厅', '浅蓝笔夹', None),
               4,
               'item'),
 'd_link_14': ((1, '周末排练', '季晴', None, '玻璃标尺', -5),
               (2, '周末排练', '季晴', None, '浅蓝笔夹', 8),
               3,
               'place'),
 'd_link_15': ((0, '读书会', '米岚', None, '铜色订书机', None),
               (1, '读书会', None, '紫槐园北门', '银灰卡套', -4),
               3,
               'item'),
 'd_link_16': ((0, '读书会', '小陶', None, '白蜡纸盒', 12),
               (1, '读书会', None, '紫槐园北门', '铜色订书机', -11),
               2,
               'item'),
 'd_link_17': ((2, '陶艺课', '陈禾', None, '白蜡纸盒', None),
               (1, '陶艺课', None, '橘桥巷的修缮室', '防震垫', -10),
               4,
               'item'),
 'd_link_18': ((1, '观鸟活动', '米岚', None, '麻布包', -9),
               (2, '观鸟活动', '米岚', None, '折叠雨套', 7),
               4,
               'place'),
 'd_link_19': ((4, '社区植栽', '陈禾', None, '银灰卡套', None),
               (1, '社区植栽', None, '橘桥巷的修缮室', '防震垫', -3),
               0,
               'item'),
 'd_link_20': ((0, '家庭收纳', '小陶', None, '银灰卡套', 11),
               (1, '家庭收纳', None, '旧码头旁的绿棚', '玻璃标尺', -10),
               3,
               'item')}


def verify():
    cases = json.loads((HERE / "d.json").read_text(encoding="utf-8"))
    assert len(cases) == len(CHECKS) == 20
    assert {case["name"] for case in cases} == CHECKS.keys()
    blocks = read_fixture()
    lookup = index_clues(blocks)
    prior = previous_blocks()
    seen = set()
    singles = []
    answers = []
    bands = Counter()
    families = Counter()
    for case in cases:
        name, question = case["name"], case["question"]
        first, second, target_action, answer_field = CHECKS[name]
        assert len({first[0], second[0], target_action}) == 3, name
        assert case["min_size"] == SIZE, name
        assert not re.search(r"登记码|YXB-|scale_|第\s*[0-9０-９]+\s*次", question), name
        groups = [lookup[clue] for clue in (first, second)]
        for group in groups:
            valid = {number for number in group if target_action in blocks[number]}
            distinct = answer_set(valid, blocks, target_action, answer_field)
            assert len(valid) > 1 and len(distinct) > 1, name
            singles.append(len(valid))
            answers.append(len(distinct))
        intersection = groups[0] & groups[1]
        assert len(intersection) == 1, name
        number = next(iter(intersection))
        target = blocks[number][target_action]
        assert case["versions"] == [fixture.event_id(target.index)], name
        assert SIZE // 10 <= target.index < SIZE, name
        assert number not in seen and number not in prior, name
        assert getattr(target, answer_field) not in question, name
        for _, role, person, _, _, month in (first, second):
            assert role in question and (person is None or person in question), name
            if month is not None:
                assert re.search(rf"(?<![一二三四五六七八九十]){MONTHS[abs(month)]}月", question), name
        family = case["family"]
        if family == "cross_month_link":
            assert first[-1] and second[-1] and first[-1] != second[-1], name
            for clue, other in ((first, second), (second, first)):
                assert len(lookup[(*clue[:-1], None)] & lookup[other]) > 1, name
        else:
            assert family == "linked_clues"
            assert sum(clock is not None and clock > 0 for clock in (first[-1], second[-1])) <= 1, name
        families[family] += 1
        bands[target.index // 10_000] += 1
        seen.add(number)
    assert families == {"cross_month_link": 10, "linked_clues": 10}
    assert set(bands) == set(range(1, 10))
    print(f"{len(cases)} unique targets, {SIZE:,} fixture records, no previous target-session overlap.")
    print(f"Each single clue leaves {min(singles)}–{max(singles)} sessions and "
          f"{min(answers)}–{max(answers)} distinct answers.")
    print(f"Cross-month dates each change the result in all 10 cases. Bands: {sorted(bands.items())}.")


if __name__ == "__main__":
    verify()
