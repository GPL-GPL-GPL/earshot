//! Window placement: pill parking (bottom-right, 16px logical margin — math
//! ported from v1 `variant-b-tauri/src-tauri/src/lib.rs::park_widget`),
//! saved-position restore gated on a monitor-layout fingerprint, HUD
//! toggle/positioning, and the single-instance pill flash.

use anyhow::{anyhow, Context, Result};
use tauri::{AppHandle, Manager, PhysicalPosition, UserAttentionType};

pub const PILL: &str = "pill";
pub const HUD: &str = "hud";

const PARK_MARGIN_LOGICAL: f64 = 16.0;
const HUD_GAP_LOGICAL: f64 = 12.0;

/// Park the pill at the bottom-right of the primary monitor.
pub fn park_pill(app: &AppHandle) -> Result<()> {
    let w = app
        .get_webview_window(PILL)
        .ok_or_else(|| anyhow!("pill window missing"))?;
    let monitor = app
        .primary_monitor()
        .context("monitor query failed")?
        .or(w.current_monitor().context("monitor query failed")?)
        .ok_or_else(|| anyhow!("no monitor found"))?;
    let size = w.outer_size().context("pill outer_size")?;
    let (x, y) = corner_position(
        monitor.position().x,
        monitor.position().y,
        monitor.size().width,
        monitor.size().height,
        monitor.scale_factor(),
        size.width,
        size.height,
    );
    w.set_position(PhysicalPosition::new(x, y))
        .context("pill set_position")?;
    Ok(())
}

/// Bottom-right corner with a 16px *logical* margin, in physical pixels.
fn corner_position(
    mon_x: i32,
    mon_y: i32,
    mon_w: u32,
    mon_h: u32,
    scale: f64,
    win_w: u32,
    win_h: u32,
) -> (i32, i32) {
    let margin = (PARK_MARGIN_LOGICAL * scale) as i32;
    (
        mon_x + mon_w as i32 - win_w as i32 - margin,
        mon_y + mon_h as i32 - win_h as i32 - margin,
    )
}

/// Restore the saved pill position if the monitor layout still matches the
/// fingerprint it was saved under; otherwise park at the default corner.
pub fn restore_or_park_pill(app: &AppHandle, cfg: &crate::config::ShellConfig) {
    let current_fp = monitor_fingerprint(app);
    if let (Some((x, y)), Some(saved_fp)) = (cfg.pill_pos, cfg.monitor_fingerprint.as_deref()) {
        if current_fp.as_deref() == Some(saved_fp) {
            if let Some(w) = app.get_webview_window(PILL) {
                if w.set_position(PhysicalPosition::new(x, y)).is_ok() {
                    return;
                }
            }
        } else {
            tracing::info!("monitor layout changed — re-parking pill at default corner");
        }
    }
    if let Err(e) = park_pill(app) {
        tracing::warn!("could not park pill: {e:#}");
    }
}

/// Monitor-layout fingerprint: sorted physical rects + scale, joined.
/// Deliberately a readable string, not a hash — stable across runs and easy
/// to eyeball in shell.json. (W0 stub level per design; good enough until
/// multi-monitor edge cases demand more.)
pub fn monitor_fingerprint(app: &AppHandle) -> Option<String> {
    let monitors = app.available_monitors().ok()?;
    if monitors.is_empty() {
        return None;
    }
    let mut rects: Vec<String> = monitors
        .iter()
        .map(|m| {
            let p = m.position();
            let s = m.size();
            format!("{},{},{}x{}@{:.2}", p.x, p.y, s.width, s.height, m.scale_factor())
        })
        .collect();
    rects.sort();
    Some(rects.join("|"))
}

/// Show the HUD parked above the pill (right-aligned, 12px logical gap), or
/// hide it if it's already visible. The HUD window exists eagerly-hidden;
/// its real content is W3 — in W0 it shows the placeholder page.
pub fn toggle_hud(app: &AppHandle) {
    let Some(hud) = app.get_webview_window(HUD) else {
        return;
    };
    if hud.is_visible().unwrap_or(false) {
        let _ = hud.hide();
        return;
    }
    if let (Some(pill), Ok(hud_size)) = (app.get_webview_window(PILL), hud.outer_size()) {
        if let (Ok(pill_pos), Ok(pill_size)) = (pill.outer_position(), pill.outer_size()) {
            let scale = pill.scale_factor().unwrap_or(1.0);
            let gap = (HUD_GAP_LOGICAL * scale) as i32;
            let x = pill_pos.x + pill_size.width as i32 - hud_size.width as i32;
            let y = (pill_pos.y - gap - hud_size.height as i32).max(0);
            let _ = hud.set_position(PhysicalPosition::new(x, y));
        }
    }
    let _ = hud.show();
    let _ = hud.set_focus();
}

/// Second-instance launch: make the existing pill noticeable. The pill is a
/// non-focusable window, so "focus" means show + taskbar-flash-equivalent
/// user attention rather than actual keyboard focus.
pub fn flash_pill(app: &AppHandle) {
    if let Some(w) = app.get_webview_window(PILL) {
        let _ = w.show();
        let _ = w.request_user_attention(Some(UserAttentionType::Informational));
    }
}

#[cfg(test)]
mod tests {
    use super::corner_position;

    #[test]
    fn parks_bottom_right_at_scale_1() {
        // 1920x1080 @1.0, 320x72 window → 16px margin
        assert_eq!(corner_position(0, 0, 1920, 1080, 1.0, 320, 72), (1584, 992));
    }

    #[test]
    fn margin_scales_with_dpi() {
        // 2560x1440 @1.5 → margin 24 physical px
        assert_eq!(
            corner_position(0, 0, 2560, 1440, 1.5, 480, 108),
            (2560 - 480 - 24, 1440 - 108 - 24)
        );
    }

    #[test]
    fn respects_monitor_origin_offset() {
        // Secondary-as-primary layouts: monitor origin isn't (0,0).
        assert_eq!(
            corner_position(-1920, 200, 1920, 1080, 1.0, 320, 72),
            (-1920 + 1584, 200 + 992)
        );
    }
}
