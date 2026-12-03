Status: backlog
Priority: low
Type: new-feature
Last updated: 2026-12-03

# Multi-stage recovery as one flight

## Context
Imported 2026-12-03 from a 2026-09 planning session. High-altitude BALLS flights are
often two- or three-stage, and they can shed a guidance section as well. Every piece that
separates comes down under its own recovery somewhere different. Today splashcast predicts one
rocket. The idea is a flight made of an ordered list of stages. Each stage after the first
inherits its parent's position and velocity at separation and then descends independently, and
the recovery crew gets one map with every piece's zone labelled.

Depends on [descent-physics-upgrade.md](descent-physics-upgrade.md): it needs the
velocity-vector entry state and event handling, so every stage gets the same integrator.

## Tasks
- [ ] Data model: a flight is an ordered list of stages. Each has its own mass/CdA or rate
      profile and drogue/main segments, plus a separation trigger (altitude, time, or
      burnout/apogee).
- [ ] Each child stage inherits position and velocity from its parent at separation.
- [ ] Render all stages' zones on one map, labelled and distinguishable.
- [ ] Check whether the rocketry sim's result payload can carry per-stage separation states.
      If so, consume them instead of asking the user to enter them.

## Decisions
- Built on the descent-physics-upgrade integrator, not as N separate single-rocket runs.

## Detours
- (none yet)

## Open questions
- Is this worth building before at least one real multi-stage flight has been backtested?
