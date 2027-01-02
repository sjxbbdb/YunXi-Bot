use crate::{Result, Time, timestamp};
use chrono::Duration;

const RETENTION_THRESHOLD: f64 = 0.25;
const SECONDS_PER_DAY: f64 = 86_400.0;

#[derive(Clone, Debug, Default)]
enum Mute {
    #[default]
    Off,
    Indefinite,
    Until(Time),
}

#[derive(Clone, Debug, Default)]
pub(crate) struct Policy {
    mute: Mute,
    expires_at: Option<Time>,
    pinned: bool,
    confirmations: Vec<Time>,
}

#[derive(Debug)]
pub(crate) struct Assessment {
    pub(crate) days: usize,
    pub(crate) half_life: f64,
    pub(crate) retention: f64,
    pub(crate) eligible: bool,
    pub(crate) pinned: bool,
}

impl Policy {
    pub(crate) fn update(&mut self, at: Time, op: &str, params: &[&str]) -> Result<()> {
        match (op, params) {
            ("mute", []) => self.mute = Mute::Indefinite,
            ("mute", [raw]) => {
                let until = timestamp(raw)?;
                if until <= at {
                    return Err("禁提截止时间须晚于操作时间".into());
                }
                self.mute = Mute::Until(until);
            }
            ("unmute", []) => self.mute = Mute::Off,
            ("pin", []) => self.pinned = true,
            ("unpin", []) => self.pinned = false,
            ("expire", [raw]) => self.expires_at = Some(timestamp(raw)?),
            ("renew", []) => self.expires_at = None,
            ("confirm", []) => {
                if self.confirmations.last().is_some_and(|last| at < *last) {
                    return Err("确认时间不可倒退".into());
                }
                self.confirmations.push(at);
            }
            _ => return Err("未知记忆策略操作或参数数量不符".into()),
        }
        Ok(())
    }

    pub(crate) fn muted(&self, at: Time) -> bool {
        match self.mute {
            Mute::Off => false,
            Mute::Indefinite => true,
            Mute::Until(until) => at < until,
        }
    }

    pub(crate) fn expired(&self, at: Time) -> bool {
        self.expires_at.is_some_and(|end| at >= end)
    }

    /// Confirmations belong to the previous text even when both versions share a timestamp.
    pub(crate) fn reset_confirmations(&mut self) {
        self.confirmations.clear();
    }

    pub(crate) fn assess(&self, written: Time, at: Time, importance: f64) -> Assessment {
        if at < written || !(0.0..=1.0).contains(&importance) {
            return Assessment {
                days: 0,
                half_life: 0.0,
                retention: 0.0,
                eligible: false,
                pinned: self.pinned,
            };
        }
        let (last, days, half_life) = self.last_review(written, at, importance);
        let age = (at - last).as_seconds_f64() / SECONDS_PER_DAY;
        let retention = 2.0_f64.powf(-age / half_life);
        Assessment {
            days,
            half_life,
            retention,
            eligible: !self.muted(at)
                && !self.expired(at)
                && (self.pinned || retention >= RETENTION_THRESHOLD),
            pinned: self.pinned,
        }
    }

    fn last_review(&self, written: Time, at: Time, importance: f64) -> (Time, usize, f64) {
        let mut last = written;
        let mut days = 1;
        for &confirmation in &self.confirmations {
            if confirmation > at {
                break;
            }
            // Compare civil dates in one time zone so equivalent timestamps cannot add a day.
            let local = confirmation.with_timezone(written.offset());
            if local - last < Duration::minutes(30) || local.date_naive() == last.date_naive() {
                continue;
            }
            days += 1;
            last = local;
        }
        let half_life = (2.0 + 28.0 * importance) * (1.0 + (days as f64).log2()).min(4.0);
        (last, days, half_life)
    }

    pub(crate) fn next_control_change(&self, at: Time) -> Option<Time> {
        let unmute = match self.mute {
            Mute::Until(until) => Some(until),
            _ => None,
        };
        [self.expires_at, unmute]
            .into_iter()
            .flatten()
            .filter(|t| *t > at)
            .min()
    }

    pub(crate) fn next_cooling_change(
        &self,
        written: Time,
        at: Time,
        importance: f64,
    ) -> Option<Time> {
        if self.pinned || self.muted(at) || self.expired(at) {
            return None;
        }
        let (last, _, half_life) = self.last_review(written, at, importance);
        let age = (at - last).as_seconds_f64() / SECONDS_PER_DAY;
        if 2.0_f64.powf(-age / half_life) < RETENTION_THRESHOLD {
            return None;
        }
        // Round toward an earlier rebuild, before the first instant disallowed by assess.
        // A microsecond also covers floating-point rounding at the retention boundary.
        let seconds = -RETENTION_THRESHOLD.log2() * half_life * SECONDS_PER_DAY;
        let micros = (seconds * 1_000_000.0).floor() as i64 - 1;
        Some(
            last.checked_add_signed(Duration::microseconds(micros))
                .map_or(at, |t| t.max(at)),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn time(raw: &str) -> Time {
        timestamp(raw).unwrap()
    }

    fn close(actual: f64, expected: f64) {
        assert!((actual - expected).abs() < 1e-10, "{actual} != {expected}");
    }

    #[test]
    fn natural_decay_uses_prototype_threshold_and_importance() {
        let written = time("2026-01-01T00:00:00Z");
        let policy = Policy::default();
        let boundary = time("2026-01-05T00:00:00Z");
        let result = policy.assess(written, boundary, 0.0);
        assert_eq!(result.days, 1);
        close(result.half_life, 2.0);
        close(result.retention, 0.25);
        assert!(result.eligible);
        assert!(
            !policy
                .assess(written, boundary + Duration::seconds(1), 0.0)
                .eligible
        );
        let aged = policy.assess(written, time("2026-02-15T00:00:00Z"), 0.35);
        close(aged.half_life, 11.8);
        assert!(!aged.eligible);
    }

    #[test]
    fn confirmations_share_the_write_day_and_skip_near_midnight_repeats() {
        let mut policy = Policy::default();
        let written = time("2026-01-01T23:50:00+08:00");
        for confirmation in [
            "2026-01-01T23:55:00+08:00",
            "2026-01-02T00:10:00+08:00",
            "2026-01-01T16:20:00Z",
            "2026-01-02T21:30:00+08:00",
        ] {
            policy.update(time(confirmation), "confirm", &[]).unwrap();
        }
        let before = policy.assess(written, time("2026-01-02T00:19:59+08:00"), 0.0);
        assert_eq!(before.days, 1);
        let result = policy.assess(written, time("2026-01-03T00:20:00+08:00"), 0.0);
        assert_eq!(result.days, 2);
        close(result.half_life, 4.0);
        close(result.retention, 2.0_f64.powf(-0.25));
    }

    #[test]
    fn confirmations_spread_over_days_extend_life_and_cap_the_multiplier() {
        let mut policy = Policy::default();
        let written = time("2026-01-01T00:00:00Z");
        for date in 2..=9 {
            policy
                .update(written + Duration::days(date - 1), "confirm", &[])
                .unwrap();
        }
        let fourth_day = policy.assess(written, written + Duration::days(3), 0.35);
        assert_eq!(fourth_day.days, 4);
        close(fourth_day.half_life, 35.4);
        let aged = policy.assess(written, time("2026-02-15T00:00:00Z"), 0.35);
        assert_eq!(aged.days, 9);
        close(aged.half_life, 47.2);
        assert!(aged.eligible);
    }

    #[test]
    fn expiration_and_muting_override_a_pin_and_end_at_exact_deadlines() {
        let mut policy = Policy::default();
        let written = time("2026-01-01T00:00:00Z");
        let old = time("2026-03-01T00:00:00Z");
        let deadline = "2026-04-01T00:00:00+08:00";
        policy.update(old, "pin", &[]).unwrap();
        assert!(policy.assess(written, old, 0.0).eligible);
        policy.update(old, "mute", &[deadline]).unwrap();
        assert!(policy.muted(time(deadline) - Duration::seconds(1)));
        assert!(!policy.assess(written, old, 0.0).eligible);
        assert!(!policy.muted(time(deadline)));
        assert!(policy.assess(written, time(deadline), 0.0).eligible);
        policy.update(old, "expire", &[deadline]).unwrap();
        assert!(!policy.expired(time(deadline) - Duration::seconds(1)));
        assert!(policy.expired(time(deadline)));
        let expired = policy.assess(written, time(deadline), 0.0);
        assert!(expired.pinned);
        assert!(!expired.eligible);
        policy.update(time(deadline), "renew", &[]).unwrap();
        assert!(policy.assess(written, time(deadline), 0.0).eligible);
        policy.update(time(deadline), "unpin", &[]).unwrap();
        assert!(!policy.assess(written, time(deadline), 0.0).eligible);
    }

    #[test]
    fn revision_resets_confirmation_evidence_but_preserves_scope_controls() {
        let mut policy = Policy::default();
        let first = time("2026-01-01T00:00:00Z");
        let revised = time("2026-01-03T00:00:00Z");
        policy.update(first, "mute", &[]).unwrap();
        policy.update(first, "pin", &[]).unwrap();
        policy
            .update(first, "expire", &["2026-01-04T00:00:00Z"])
            .unwrap();
        policy.update(revised, "confirm", &[]).unwrap();
        assert_eq!(policy.assess(first, revised, 0.0).days, 2);
        policy.reset_confirmations();
        let now = time("2026-01-05T00:00:00Z");
        let result = policy.assess(revised, now, 0.0);
        assert_eq!(result.days, 1);
        close(result.retention, 0.5);
        assert!(result.pinned);
        assert!(policy.muted(now));
        assert!(policy.expired(now));
        policy.update(now, "unmute", &[]).unwrap();
        assert!(!policy.muted(now));
        assert!(!policy.assess(revised, now, 0.0).eligible);
    }

    #[test]
    fn invalid_operations_leave_existing_controls_and_confirmation_intact() {
        let mut policy = Policy::default();
        let first = time("2026-01-01T00:00:00Z");
        let now = time("2026-01-05T00:00:00Z");
        policy.update(now, "confirm", &[]).unwrap();
        policy.update(now, "mute", &[]).unwrap();
        policy.update(now, "pin", &[]).unwrap();
        policy
            .update(now, "expire", &["2026-01-04T00:00:00Z"])
            .unwrap();
        for (op, params) in [
            ("mute", &["2026-01-05T00:00:00Z"][..]),
            ("mute", &["2026-02-30T00:00:00Z"]),
            ("mute", &["until", "2026-01-10T00:00:00Z"]),
            ("expire", &["2026-01-06T00:00:00"]),
            ("expire", &[]),
            ("renew", &["extra"]),
            ("unmute", &["extra"]),
            ("unpin", &["extra"]),
            ("confirm", &["extra"]),
            ("unknown", &[]),
        ] {
            assert!(policy.update(now, op, params).is_err(), "{op} {params:?}");
        }
        let result = policy.assess(first, now, 1.0);
        assert_eq!(result.days, 2);
        assert!(result.pinned);
        assert!(!result.eligible);
        assert!(policy.muted(now));
        assert!(policy.expired(now));
    }

    #[test]
    fn invalid_measurements_cannot_make_even_a_pin_eligible() {
        let mut policy = Policy::default();
        let written = time("2026-01-01T00:00:00Z");
        policy.update(written, "pin", &[]).unwrap();
        for importance in [f64::NAN, f64::INFINITY, -0.1, 1.1] {
            assert!(!policy.assess(written, written, importance).eligible);
        }
        assert!(
            !policy
                .assess(written, written - Duration::seconds(1), 0.5)
                .eligible
        );
    }
}
