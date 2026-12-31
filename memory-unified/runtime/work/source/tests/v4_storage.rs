use memory_net::{ChatSource, load, timestamp, write_existing, write_one, write_sourced};
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

const T: &str = "2027-01-04T08:00:00+08:00";
const NEXT: &str = "2027-01-04T08:01:00+08:00";
const V1: &str = "memory-net\t1";
const V2: &str = "memory-net\t2\ttags";
const V3: &str = "memory-net\t3\tsources";
const V4: &str = "memory-net\t4\tcontrols";
const QUOTE: &str = "虚构来源原话";

struct Trial {
    dir: PathBuf,
    db: PathBuf,
}

impl Trial {
    fn new() -> Self {
        static SEQUENCE: AtomicUsize = AtomicUsize::new(0);
        let parent = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance");
        fs::create_dir_all(&parent).unwrap();
        let dir = parent.join(format!(
            "memory-net-v4-{}-{}",
            std::process::id(),
            SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&dir).unwrap();
        let db = dir.join("fictional.mem");
        Self { dir, db }
    }

    fn backup(&self, version: u8) -> PathBuf {
        self.dir.join(format!("fictional.mem.v{version}.bak"))
    }

    fn write_control(&self) -> memory_net::Result<bool> {
        write_existing(
            &self.db,
            timestamp(NEXT).unwrap(),
            "control",
            &["mute", "old"],
        )
    }

    fn add_source(&self, id: &str) {
        let at = timestamp(NEXT).unwrap();
        let quote = ChatSource::select("room", id, "user", at, QUOTE, None).unwrap();
        assert!(write_sourced(&self.db, at, id, &["add", "虚构来源记录"], quote).unwrap());
    }
}

impl Drop for Trial {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.dir).unwrap();
    }
}

#[test]
fn first_v4_event_backs_up_each_prior_layout_and_keeps_every_old_row_byte_for_byte() {
    for (version, v1, v3, v4) in [(1, 1, "-", 1), (2, 1, "-", 2), (3, 1, "2", 3)] {
        let trial = Trial::new();
        // CRLF and Z are deliberate: migration must copy rows without normalizing them.
        fs::write(
            &trial.db,
            format!("{V1}\n2027-01-04T00:00:00Z\told\tadd\t虚构旧资料\r\n"),
        )
        .unwrap();
        if version >= 2 {
            assert!(
                write_existing(
                    &trial.db,
                    timestamp(T).unwrap(),
                    "plain",
                    &["add", "虚构普通记录"],
                )
                .unwrap()
            );
        }
        if version == 3 {
            trial.add_source("sourced");
        }
        let before = fs::read_to_string(&trial.db).unwrap();
        assert_eq!(load(&trial.db).unwrap().count(), v4);
        assert_eq!(fs::read_to_string(&trial.db).unwrap(), before);
        assert!(!trial.backup(version).exists());

        assert!(trial.write_control().unwrap());
        let after = fs::read_to_string(&trial.db).unwrap();
        let (header, rows) = after.split_once('\n').unwrap();
        assert_eq!(header, format!("{V4}\t{v1}\t{v3}\t{v4}"));
        let old_rows = before.split_once('\n').unwrap().1;
        let new_row = rows.strip_prefix(old_rows).unwrap();
        assert!(new_row.starts_with("-\t"));
        assert!(new_row.ends_with("\tcontrol\tmute\told\n"));
        assert_eq!(new_row.lines().count(), 1);
        assert_eq!(fs::read_to_string(trial.backup(version)).unwrap(), before);
        assert_eq!(load(&trial.db).unwrap().count(), v4 + 1);

        assert!(!trial.write_control().unwrap());
        assert_eq!(fs::read_to_string(&trial.db).unwrap(), after);
        trial.add_source("after");
        let with_source = fs::read_to_string(&trial.db).unwrap();
        assert!(with_source.starts_with(&after));
        let book = load(&trial.db).unwrap();
        assert_eq!(book.count(), v4 + 2);
        assert_eq!(book.source("after").unwrap().unwrap().text, QUOTE);
        if version == 3 {
            assert_eq!(book.source("sourced").unwrap().unwrap().text, QUOTE);
        }
        assert!(!trial.backup(4).exists());
    }
}

#[test]
fn invalid_v4_writes_and_backup_conflicts_preserve_the_original() {
    let trial = Trial::new();
    let at = timestamp(T).unwrap();
    assert!(write_one(&trial.db, at, "old", &["add", "虚构旧资料"]).unwrap());
    let before = fs::read(&trial.db).unwrap();
    assert!(write_existing(&trial.db, at, "bad", &["mute", "missing"]).is_err());
    assert_eq!(fs::read(&trial.db).unwrap(), before);

    let backup = trial.backup(2);
    assert!(!backup.exists());
    fs::write(&backup, "冲突备份").unwrap();
    assert!(trial.write_control().is_err());
    assert_eq!(fs::read(&trial.db).unwrap(), before);
    assert_eq!(fs::read_to_string(&backup).unwrap(), "冲突备份");

    #[cfg(unix)]
    {
        let identical = trial.dir.join("identical.mem");
        fs::write(&identical, &before).unwrap();
        fs::remove_file(&backup).unwrap();
        std::os::unix::fs::symlink(&identical, &backup).unwrap();
        assert!(trial.write_control().is_err());
        assert_eq!(fs::read(&trial.db).unwrap(), before);
        assert_eq!(fs::read_link(&backup).unwrap(), identical);
        fs::remove_file(&backup).unwrap();
    }

    // A retry can reuse a complete backup from an earlier interrupted attempt.
    fs::write(&backup, &before).unwrap();
    assert!(trial.write_control().unwrap());
    assert_eq!(fs::read(&backup).unwrap(), before);
}

#[test]
fn fake_or_inconsistent_v4_boundaries_fail_without_rewriting_old_files() {
    let trial = Trial::new();
    let old = format!("{T}\told\tadd\t虚构旧资料\n");
    let control = format!("{NEXT}\tcontrol\tmute\told\n");
    for (header, rows) in [
        (V1.to_owned(), format!("{old}{control}")),
        (format!("{V2}\t1"), format!("{old}-\t{control}")),
        (format!("{V4}\t1\t-\t01"), format!("{old}-\t-\t{control}")),
        (format!("{V4}\t1\t-\t2"), format!("{old}-\t{control}")),
        (format!("{V4}\t1\t1\t1"), format!("{old}-\t-\t{control}")),
        (format!("{V4}\t1\t-\t1"), old.clone()),
        (
            format!("{V4}\t1\t-\t1"),
            format!("{old}-\t-\t{NEXT}\tplain\tmention\t#1\n"),
        ),
    ] {
        let raw = format!("{header}\n{rows}");
        fs::write(&trial.db, &raw).unwrap();
        assert!(load(&trial.db).is_err(), "{raw}");
        assert!(trial.write_control().is_err(), "{raw}");
        assert_eq!(fs::read_to_string(&trial.db).unwrap(), raw);
    }

    fs::write(&trial.db, format!("{V1}\n{old}")).unwrap();
    trial.add_source("historical");
    let mut v3 = fs::read_to_string(&trial.db).unwrap();
    assert!(v3.starts_with(V3));
    let source = v3.lines().nth(2).unwrap().split('\t').next().unwrap();
    let bad_source = format!("{V4}\t1\t-\t1\n{old}{source}\t-\t{control}");
    fs::write(&trial.db, &bad_source).unwrap();
    assert!(load(&trial.db).is_err());
    assert_eq!(fs::read_to_string(&trial.db).unwrap(), bad_source);

    v3.push_str(&format!("-\t-\t{control}"));
    fs::write(&trial.db, &v3).unwrap();
    assert!(load(&trial.db).is_err());
    assert_eq!(fs::read_to_string(&trial.db).unwrap(), v3);
}

#[test]
fn saved_controls_and_proofs_survive_restart_and_a_stale_plan_cannot_replace_the_file() {
    let trial = Trial::new();
    let db = &trial.db;
    let t = timestamp(T).unwrap();
    for (id, text) in [("a", "相对位置"), ("b", "手套位置"), ("c", "钥匙位置")] {
        write_one(db, t, id, &["add", text]).unwrap();
    }
    write_one(db, t, "d", &["derive", "c", "a+b"]).unwrap();
    write_one(db, t, "p", &["pin", "c"]).unwrap();
    write_one(db, t, "m", &["mute", "b"]).unwrap();
    let b = load(db).unwrap();
    let decision = b.decision(t, "c").unwrap();
    assert!(decision.pinned && decision.explicit && !decision.ambient);
    let old = b.preview(&["!c", "+b"]).unwrap();
    write_one(db, t, "e", &["expire", "a", NEXT]).unwrap();
    let before = fs::read(db).unwrap();
    let args = ["redact", &old.token, "--confirm", "!c", "+b"];
    assert!(write_one(db, t, "x", &args).is_err());
    assert_eq!(fs::read(db).unwrap(), before);
    let b = load(db).unwrap();
    assert!(!b.decision(timestamp(NEXT).unwrap(), "c").unwrap().explicit);
    let plan = b.preview(&["!c", "+b"]).unwrap();
    let args = ["redact", &plan.token, "--confirm", "!c", "+b"];
    assert!(write_one(db, t, "x", &args).unwrap());
    let b = load(db).unwrap();
    assert!(b.get("c").is_err() && b.history("a").is_err() && b.get("b").is_ok());
    assert!(!write_one(db, None, "x", &args).unwrap());
    let after = fs::read_to_string(db).unwrap();
    let broken = after.replace(&plan.token, "replaced");
    fs::write(db, broken).unwrap();
    assert!(load(db).is_err());
    assert!(write_one(db, t, "s", &["pin", "b"]).is_err());
}

#[test]
fn shell_requires_confirmation_for_the_chosen_target_and_does_not_store_a_stray_confirmation() {
    use std::{
        io::Write,
        process::{Command, Stdio},
    };
    let trial = Trial::new();
    let talk = |commands: &str| {
        let mut child = Command::new(env!("CARGO_BIN_EXE_memory-net"))
            .arg(&trial.db)
            .arg("talk")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(commands.as_bytes())
            .unwrap();
        let result = child.wait_with_output().unwrap();
        assert!(result.status.success());
        String::from_utf8(result.stdout).unwrap()
    };
    talk("蓝色相册藏在柜子里\n/退出\n");
    let original = fs::read(&trial.db).unwrap();
    let cancelled = talk("/撤回 1 藏在柜子里\n确认撤回 #2\n确认撤回 #1\n/退出\n");
    assert!(cancelled.contains("已取消"));
    assert_eq!(fs::read(&trial.db).unwrap(), original);
    let shown = talk("/撤回 1 藏在柜子里\n确认撤回 #1\n/列表\n/退出\n");
    assert!(shown.contains("保留「蓝色相册」") && shown.contains("已逻辑撤回"));
    assert!(!shown.contains("藏在柜子里"));
    let b = load(&trial.db).unwrap();
    assert_eq!(b.count(), 2);
    assert!(b.get("#1").is_err());
    assert_eq!(b.get("#2").unwrap().text, "蓝色相册");
    assert_eq!(fs::read(trial.backup(2)).unwrap(), original);
    let shown = talk("/禁提 2\n/置顶 2\n/策略 2\n/联想 蓝色相册\n/退出\n");
    assert!(shown.contains("主动候选 false") && shown.contains("没有可主动提起"));
    let shown = talk("/解除禁提 2\n/联想 蓝色相册\n/退出\n");
    assert!(shown.contains("蓝色相册"));
}
