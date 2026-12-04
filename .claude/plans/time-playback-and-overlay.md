Status: backlog
Priority: medium
Type: new-feature
Last updated: 2026-12-03

# Time-of-day playback + on-map time overlay

## Context
Requested 2026-12-03. Two related additions:

1. **Play button** in the *By altitude* and *History* views. It auto-advances the
   time of day through the launch window and loops, so users can watch the landing
   projections move as the forecast changes over the day. The *By time of day* view
   already shows every hour at once, so it doesn't need one.
2. **Time overlay** on the map, or directly above it, showing the currently selected
   time. Today the time readout sits with the time slider below the map, which is below
   the fold on smaller screens. Users lose track of which hour the zones are for,
   especially while playback is moving.

Existing hooks: `setSliderTime(sliderEls, timeMinutes, commit)` (app.js) already rounds to
15 min, clamps to `sliderRealHours()`, updates the slider UI and calls `render()`.
Arrow keys already step ±15 min. Zone and path caches make repeated renders cheap once
each time slot has been computed.

## Tasks
- [ ] Play/pause control next to the time slider in By altitude and History. Each tick
      steps `state.timeMinutes` by one step and wraps from the last real hour back to the first.
      Drive it through `setSliderTime()` so clamping, rounding, the readout and rendering all
      stay in one place.
- [ ] Decide the step and speed: 15 min (the slider's own resolution) or one real hour per
      tick, and roughly how many seconds per tick. Consider a speed toggle.
- [ ] Stop playback on any manual time interaction (slider drag, arrow keys, clicking an hour),
      on a view/site/date switch, and when the tab is hidden. Pause rather than fighting the user.
- [ ] History: confirm what "time" means there (the hour within the launch day, across the
      selected capture) and that playback advances the same slider History already uses.
- [ ] 3D view: check that playback redraws paths smoothly (path cache) and doesn't reset
      the camera every tick.
- [ ] With an active rocketry sim: per-hour ascent prefetch exists, so make sure playback
      doesn't queue a flood of prefetch requests, or holds until each hour is ready.
- [ ] Time overlay: a compact label on the map (a corner chip like the existing altitude chip)
      showing the selected local time, e.g. "11:15 AM". Updated on every `render()`, visible in
      2D, 3D and fullscreen, and readable over both satellite and road imagery.
- [ ] Show local site time in the overlay (ties into the per-site timezone work in
      black-rock-high-altitude-site.md, so it isn't hard-wired to Chicago).
- [ ] Accessibility: the play button needs an aria-label and a pressed state. Respect
      `prefers-reduced-motion` (don't autoplay). The overlay shouldn't announce every tick
      to screen readers.
- [ ] Mobile: check that the play button and overlay fit the mobile map layout without covering
      zones or controls.
- [ ] Permalinks: playback state is not part of the URL. The current time still is, as today.
- [ ] README: mention playback and the overlay in "What it does".

## Decisions
- No play button in By time of day, since it already shows every hour at once.

## Detours
- (none yet)

## Open questions
- Step size and default speed (see the task above).
- Should playback start at the current time and loop, or always restart from the window's first hour?
- Overlay position: on the map (corner chip) or a bar directly above it?
