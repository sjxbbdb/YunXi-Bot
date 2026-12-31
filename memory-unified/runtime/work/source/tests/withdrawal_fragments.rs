use memory_net::{Book, ChatSource, load, timestamp, write_sourced};
use std::{fs, path::PathBuf, process::Command};

const AT: &str = "2027-01-04T08:00:00+08:00";

struct Trial(PathBuf);

impl Trial {
    fn new(name: &str) -> Self {
        let parent = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance");
        fs::create_dir_all(&parent).unwrap();
        let path = parent.join(format!(
            "memory-net-fragments-{}-{name}",
            std::process::id()
        ));
        fs::create_dir(&path).unwrap();
        Self(path)
    }

    fn db(&self) -> PathBuf {
        self.0.join("fictional.mem")
    }

    fn cli(&self, args: &[&str]) -> String {
        let output = Command::new(env!("CARGO_BIN_EXE_memory-net"))
            .arg(self.db())
            .args(["--at", AT])
            .args(args)
            .output()
            .unwrap();
        assert!(output.status.success(), "{:?}: {:?}", args, output);
        String::from_utf8(output.stdout).unwrap()
    }
}

impl Drop for Trial {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn workbench_commands_do_not_store_a_standalone_full_stop_after_approved_withdrawal() {
    let trial = Trial::new("workbench");
    let at = timestamp(AT).unwrap();
    let kept = "平底锅晾在窗边";
    let chosen = "，外号叫蓝月亮";
    let text = format!("{kept}{chosen}。");
    let prefix = "这句记一下：";
    let original = format!("{prefix}{text}");
    let start = prefix.len();
    let end = original.len();
    let source = ChatSource::select("desk", "m", "user", at, &original, Some(start..end)).unwrap();
    assert!(write_sourced(&trial.db(), at, "a", &["add", &text], source).unwrap());

    let before = fs::read(trial.db()).unwrap();
    let located = trial.cli(&["locate", "a", chosen]);
    let spec = located.trim();
    let retained_end = start + kept.len();
    let plan = trial.cli(&["plan", spec]);
    assert_eq!(
        plan.lines()
            .filter(|line| line.starts_with("保留片段 "))
            .collect::<Vec<_>>(),
        [format!("保留片段 a@{start}..{retained_end}")]
    );
    assert_eq!(spec, format!("a@{retained_end}..{end}"));
    assert_eq!(fs::read(trial.db()).unwrap(), before);
    let token = plan.lines().next().unwrap().strip_prefix("token ").unwrap();
    trial.cli(&["redact", "cut", token, "--confirm", spec]);

    let snapshot = trial.cli(&["snapshot"]);
    assert!(snapshot.contains(kept) && !snapshot.contains(chosen));
    assert!(!snapshot.contains("cut_2"));
    let book = load(&trial.db()).unwrap();
    assert_eq!(book.entries(false).len(), 1);
    assert_eq!(book.get("#2").unwrap().text, kept);
    let source = book.source("cut_1").unwrap().unwrap();
    assert_eq!((source.start, source.end()), (start, retained_end));
    assert_eq!(source.text, kept);
    assert!(book.get("a").is_err());
    assert!(!book.graph(at).unwrap().nodes.contains_key("d-cut_2"));
}

#[test]
fn locatable_edge_debris_is_covered_by_the_new_plan_and_symbols_survive() {
    let at = timestamp(AT).unwrap();
    let mut book = Book::default();
    for (id, text) in [
        ("a", "， 去掉昵称 ¥＋🙂！"),
        ("b", "保留内容去掉昵称！?　"),
        ("c", "，？"),
        ("d", "保留内容。去掉昵称。还有内容"),
    ] {
        book.record(at, id, &["add", text]).unwrap();
    }
    let chosen = "去掉昵称";
    let leading = book.locate("a", chosen).unwrap();
    assert_eq!(leading, format!("a@0..{}", "， 去掉昵称".len()));
    let trailing = book.locate("b", chosen).unwrap();
    assert_eq!(
        trailing,
        format!("b@{}..{}", "保留内容".len(), "保留内容去掉昵称！?　".len())
    );
    assert_eq!(book.locate("c", "，").unwrap(), "c@0..3");
    let between = "保留内容。".len();
    assert_eq!(
        book.locate("d", chosen).unwrap(),
        format!("d@{between}..{}", between + chosen.len())
    );

    let old_spec = format!("a@{}..{}", "， ".len(), "， 去掉昵称".len());
    let old_token = book.preview(&[&old_spec]).unwrap().token;
    let before = book.snapshot_revision();
    assert!(
        book.record(at, "cut", &["redact", &old_token, "--confirm", &leading])
            .is_err()
    );
    assert_eq!(book.snapshot_revision(), before);
    let plan = book.preview(&[&leading]).unwrap();
    assert!(
        book.record(at, "cut", &["redact", &plan.token, &leading])
            .is_err()
    );
    assert_eq!(book.snapshot_revision(), before);
    book.record(at, "cut", &["redact", &plan.token, "--confirm", &leading])
        .unwrap();
    assert_eq!(book.get("cut_1").unwrap().text, " ¥＋🙂！");
    assert!(book.get("cut_2").is_err());
}

#[test]
fn withdrawing_the_first_sentence_does_not_leave_its_stop_on_the_next_sentence() {
    let at = timestamp(AT).unwrap();
    let mut book = Book::default();
    let chosen = "门牌上的临时访客码是七七一九";
    let kept = "接待室在北侧，走廊尽头还有电梯。";
    for separator in ["。", "！", "？"] {
        let text = format!("{chosen}{separator}{kept}");
        let mut trial = book.clone();
        trial.record(at, "note", &["add", &text]).unwrap();
        let exact = format!("note@0..{}", chosen.len());
        let exact_plan = trial.preview(&[&exact]).unwrap();
        assert_eq!(
            exact_plan.retain,
            [("note".into(), chosen.len(), text.len())]
        );
        let located = trial.locate("note", chosen).unwrap();
        assert_eq!(
            located,
            format!("note@0..{}", chosen.len() + separator.len())
        );
        let plan = trial.preview(&[&located]).unwrap();
        assert!(
            trial
                .record(
                    at,
                    "cut",
                    &["redact", &exact_plan.token, "--confirm", &located]
                )
                .is_err()
        );
        trial
            .record(at, "cut", &["redact", &plan.token, "--confirm", &located])
            .unwrap();
        assert_eq!(trial.get("cut_1").unwrap().text, kept);
    }

    for (id, before, after) in [
        ("a", "保留首句。", "。还剩第三句。"),
        ("b", "", "，好记得很。"),
        ("c", "", "！🙂请从北门进。"),
        ("d", "", "？！请从北门进。"),
        ("e", "", ".请从北门进。"),
    ] {
        let text = format!("{before}{chosen}{after}");
        book.record(at, id, &["add", &text]).unwrap();
        assert_eq!(
            book.locate(id, chosen).unwrap(),
            format!("{id}@{}..{}", before.len(), before.len() + chosen.len())
        );
    }
}

#[test]
fn v4_ledger_with_old_period_fragment_and_later_references_replays_byte_for_byte() {
    let trial = Trial::new("v4");
    // These rows and the token were produced by the CLI before fragment normalization.
    let legacy = concat!(
        "memory-net\t4\tcontrols\t0\t-\t1\n",
        "auto1|事实记忆:90:15:33\t2027-01-04T08:00:00+08:00\ta\tadd\t箱子靠窗，内部编号十七。\n",
        "-\t-\t2027-01-04T08:00:00+08:00\tcut\tredact\t27bd13fdbd1b4b11\t--confirm\ta@12..33\n",
        "-\t-\t2027-01-04T08:00:00+08:00\tp\tpin\tcut_2\n",
        "-\tauto1|工作记忆:65:0:12\t2027-01-04T08:00:00+08:00\tb\tadd\t周末取件\n",
        "-\t-\t2027-01-04T08:00:00+08:00\tm\tmute\t#4\n",
    );
    fs::write(trial.db(), legacy).unwrap();
    let book = load(&trial.db()).unwrap();
    let at = timestamp(AT).unwrap();
    assert_eq!(book.get("#2").unwrap().version, "cut_1");
    assert_eq!(book.get("#3").unwrap().version, "cut_2");
    assert_eq!(book.get("#3").unwrap().text, "。");
    assert!(book.decision(at, "#3").unwrap().pinned);
    assert_eq!(book.get("#4").unwrap().version, "b");
    assert!(book.decision(at, "#4").unwrap().muted);
    assert_eq!(fs::read(trial.db()).unwrap(), legacy.as_bytes());
}
