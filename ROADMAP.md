# ROADMAP — Golden Bell Client

Goal: Running Windows clients automatically install the latest published release without requiring an update-button click.

## Milestones
- [x] M1 — Automatic updates for active clients · done when: released clients check for updates automatically and install the latest release when no check-in action is in progress
  - [x] Verify automatic checks in released clients · done when: v3.6.15 and v3.6.16 source confirms checks on startup and every 30 minutes
  - [x] Verify safe restart conditions · done when: admin clients defer while a check is pending and employee clients defer while check-in dialogs are open
  - [x] Verify the current published release · done when: v3.6.16 is GitHub Latest with uploaded admin and employee executables
- [ ] M2 — Resolve missing attendance matches from paired activity groups · done when: a `/back` event from a configured activity group resolves only an unmatched employee to its paired check-in group and refreshes the current room
  - [ ] Trace `/back` identity and attendance-source data · done when: tests or source evidence confirm stable user and group identifiers and the current match lookup path
  - [ ] Add the two explicit fallback group pairs · done when: tests prove each configured activity group maps only to its paired check-in group (the pairs stay in private configuration) and only when the employee is not already found
  - [ ] Refresh attendance status after a valid fallback match · done when: tests prove the employee appears in the current room without changing existing matches
  - [ ] Verify and release the backend/client update · done when: focused tests pass and a running v3.6.16 client receives the resolved status from the published backend

## Not doing
- Immediate server-side push; existing clients check the published release every 30 minutes.
- Restarting clients during an active check-in action.

## Decisions
- 2026-12-05 — ใช้ `/back` จับคู่ตามสองกลุ่มที่ระบุ เฉพาะคนที่ยังหาไม่เจอ และไม่เปลี่ยนคนที่พบแล้ว

## Constraints
- Windows desktop clients are distributed as PyInstaller executables.
- Automatic checks can be delayed by up to 30 minutes and defer while protected check-in actions are active.
