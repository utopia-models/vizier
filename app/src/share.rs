// share.rs: Eagle Live steps aside while a browser screen-share picker is open, and keeps still for the first seconds of the share.
//
// Why (12-12, the Terac call): the window is big (a quarter of the display) and always on top, so it covered the Share / Cancel buttons of
// Chrome's picker, and the window show / move / topmost churn that ran as the share started coincided with the share dropping. Now, while
// a picker is open (see below how it is known) the window collapses to a small strip in the bottom-left corner (the picker's buttons are never under it), and from the
// picker's first sight until HOLD after the picker closes (the share's first seconds) the app makes no move, resize, show or topmost
// change at all: the 2 s keeper, the blur re-assert and the pin button wait. After HOLD the window goes back to where it was.
//
// Pure logic only (no Tauri), so it is tested on any host: `rustc --edition 2021 --test app/src/share.rs -o /tmp/share_t && /tmp/share_t`.
use std::time::{Duration, Instant};

/// How long the window stays still after the picker was last seen (the share's first seconds).
pub const HOLD: Duration = Duration::from_secs(8);

// How the picker is known (measured 12-12 on the laptop, Edge and Chrome): the picker is drawn INSIDE the browser window, so it is no
// window of its own and no title or child window names it. Two signals exist: the agent that opens it (fast.py share-screen) touches
// `share-picker.flag` beside the exe, fresh for FLAG_FRESH; and once Share is clicked the browser shows its own "... is sharing your
// screen" bar window, which starts the quiet period (no collapse: the picker is gone by then).
pub const FLAG_FRESH: Duration = Duration::from_secs(15);

/// The browser's share indicator bar: a top-level window titled like "terac.com is sharing your screen." (case-insensitive).
pub fn is_share_bar(title: &str) -> bool {
    let t = title.to_lowercase();
    t.contains("is sharing your screen") || t.contains("is sharing a window") || t.contains("is sharing a tab") || t.contains("is sharing this tab")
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
    /// One look: is the picker flag fresh, is a share bar on screen. Returns what to do to our window.
    pub fn step(&mut self, now: Instant, picker: bool, bar: bool) -> Act {
        if bar {
            self.hold_until = Some(now + HOLD);   // a share is running or just started: keep still (no collapse, the picker is gone)
        }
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
        assert!(is_share_bar("terac.com is sharing your screen."));
        assert!(is_share_bar("Meet is sharing a window."));
        assert!(!is_share_bar("Terac - Google Chrome"));
        assert!(!is_share_bar("How to share your screen in Zoom - Google Chrome"));
    }

    #[test]
    fn a_share_bar_alone_keeps_still_but_does_not_collapse() {
        let mut s = Share::default();
        let t0 = Instant::now();
        assert_eq!(s.step(t0, false, true), Act::None);
        assert!(s.quiet(t0 + Duration::from_secs(5)));
        assert!(!s.collapsed);
    }

    #[test]
    fn collapses_once_stays_still_then_restores() {
        let mut s = Share::default();
        let t0 = Instant::now();
        assert_eq!(s.step(t0, false, false), Act::None);
        assert!(!s.quiet(t0));
        assert_eq!(s.step(t0, true, false), Act::Collapse);
        assert_eq!(s.step(t0 + Duration::from_millis(300), true, false), Act::None);
        assert!(s.quiet(t0));
        // the picker closed (Share was clicked): still collapsed and still for HOLD
        let t1 = t0 + Duration::from_secs(1);
        assert_eq!(s.step(t1, false, false), Act::None);
        assert!(s.quiet(t1 + Duration::from_secs(7)));
        assert_eq!(s.step(t1 + Duration::from_secs(7), false, false), Act::None);
        // after HOLD it goes back, once
        let t2 = t1 + HOLD + Duration::from_millis(1);
        assert!(!s.quiet(t2));
        assert_eq!(s.step(t2, false, false), Act::Restore);
        assert_eq!(s.step(t2 + Duration::from_secs(1), false, false), Act::None);
    }
}
