// share.rs: Eagle Live steps aside while a browser screen-share picker is open, and keeps still for the first seconds of the share.
//
// Why (12-12, the Terac call): the window is big (a quarter of the display) and always on top, so it covered the Share / Cancel buttons of
// Chrome's picker, and the window show / move / topmost churn that ran as the share started coincided with the share dropping. Now, while
// a picker is open the window collapses to a small strip in the bottom-left corner (the picker's buttons are never under it), and from the
// picker's first sight until HOLD after the picker closes (the share's first seconds) the app makes no move, resize, show or topmost
// change at all: the 2 s keeper, the blur re-assert and the pin button wait. After HOLD the window goes back to where it was.
//
// Pure logic only (no Tauri), so it is tested on any host: `rustc --edition 2021 --test app/src/share.rs -o /tmp/share_t && /tmp/share_t`.
use std::time::{Duration, Instant};

/// How long the window stays still after the picker was last seen (the share's first seconds).
pub const HOLD: Duration = Duration::from_secs(8);

/// Chrome / Edge's picker: a window whose title starts with this (case-insensitive).
pub fn is_picker(title: &str) -> bool {
    let t = title.to_lowercase();
    t.starts_with("choose what to share") || t.starts_with("share your screen") || t.starts_with("choose what to present")
}

#[derive(Debug, PartialEq, Eq)]
pub enum Act {
    None,
    /// Shrink to the strip (remember where the window was).
    Collapse,
    /// Back to where it was.
    Restore,
}

#[derive(Default)]
pub struct Share {
    hold_until: Option<Instant>,
    pub collapsed: bool,
}

impl Share {
    /// One look at the screen: is a picker window open right now. Returns what to do to our window.
    pub fn step(&mut self, now: Instant, picker: bool) -> Act {
        if picker {
            self.hold_until = Some(now + HOLD);
            if !self.collapsed {
                self.collapsed = true;
                return Act::Collapse;
            }
            return Act::None;
        }
        if self.collapsed && !self.quiet(now) {
            self.collapsed = false;
            return Act::Restore;
        }
        Act::None
    }

    /// True from the picker's first sight until HOLD after it was last seen: no window moves or topmost changes.
    pub fn quiet(&self, now: Instant) -> bool {
        self.hold_until.map_or(false, |t| now < t)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn titles() {
        assert!(is_picker("Choose what to share with terac.com"));
        assert!(is_picker("Share your screen"));
        assert!(!is_picker("Terac - Google Chrome"));
        assert!(!is_picker("How to share your screen in Zoom - Google Chrome"));
    }

    #[test]
    fn collapses_once_stays_still_then_restores() {
        let mut s = Share::default();
        let t0 = Instant::now();
        assert_eq!(s.step(t0, false), Act::None);
        assert!(!s.quiet(t0));
        assert_eq!(s.step(t0, true), Act::Collapse);
        assert_eq!(s.step(t0 + Duration::from_millis(300), true), Act::None);
        assert!(s.quiet(t0));
        // the picker closed (Share was clicked): still collapsed and still for HOLD
        let t1 = t0 + Duration::from_secs(1);
        assert_eq!(s.step(t1, false), Act::None);
        assert!(s.quiet(t1 + Duration::from_secs(7)));
        assert_eq!(s.step(t1 + Duration::from_secs(7), false), Act::None);
        // after HOLD it goes back, once
        let t2 = t1 + HOLD + Duration::from_millis(1);
        assert!(!s.quiet(t2));
        assert_eq!(s.step(t2, false), Act::Restore);
        assert_eq!(s.step(t2 + Duration::from_secs(1), false), Act::None);
    }
}
