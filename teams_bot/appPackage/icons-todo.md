# Teams app icons — TODO (WI-11)

The Teams app manifest references two icon assets that are NOT yet in the
repository:

* `color.png` — 192×192 px full-color icon.
* `outline.png` — 32×32 px transparent outline icon (white on transparent).

Add these before publishing the Teams app package. Until then, `atk validate`
will warn about missing icons but the rest of the pipeline (Bicep provisioning,
Container App deploy, bot endpoint) is unblocked.

Tracking: WI-11 (Phase 1 follow-up).
