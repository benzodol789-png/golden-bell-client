# ROADMAP — Golden Bell Client

Goal: Running Windows clients automatically install the latest published release without requiring an update-button click.

## Milestones
- [x] M1 — Automatic updates for active clients · done when: released clients check for updates automatically and install the latest release when no check-in action is in progress
  - [x] Verify automatic checks in released clients · done when: v3.6.15 and v3.6.16 source confirms checks on startup and every 30 minutes
  - [x] Verify safe restart conditions · done when: admin clients defer while a check is pending and employee clients defer while check-in dialogs are open
  - [x] Verify the current published release · done when: v3.6.16 is GitHub Latest with uploaded admin and employee executables

## Not doing
- Immediate server-side push; existing clients check the published release every 30 minutes.
- Restarting clients during an active check-in action.

## Decisions

## Constraints
- Windows desktop clients are distributed as PyInstaller executables.
- Automatic checks can be delayed by up to 30 minutes and defer while protected check-in actions are active.
