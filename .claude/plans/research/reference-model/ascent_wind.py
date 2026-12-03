"""Wind-imparted horizontal momentum during boost and coast.

The descent model couples to wind through DRAG alone. On the way up there is a
second, much larger channel: if the body axis is not aligned with the relative
airflow, the airframe flies at an angle of attack and the fins/body generate a
NORMAL FORCE perpendicular to the axis. For a finned rocket C_N_alpha is order
10-25 per radian against Cd ~0.4, so that channel is tens of times stronger
than drag.

Written as a relaxation, the horizontal equation is the same shape either way:

    du/dt = -(rho*|v_rel| * K / (2m)) * u_rel
        K = Cd*A                      -> drag only        (S = 2*beta/rho)
        K = (Cd + C_N_alpha)*A        -> plus normal force (S smaller by
                                         (Cd + C_N_alpha)/Cd)

Three attitude assumptions bracket reality:

  FREE      vehicle weathercocks, body axis follows the relative wind, alpha=0.
            No normal force. Thrust tilts UPWIND, so the vehicle drifts upwind.
  HELD      attitude forced vertical (an orientation system). alpha persists,
            normal force acts the whole time, pushing the vehicle DOWNWIND.
  DRAG-ONLY the naive model: no attitude effect at all, drag coupling only.

They differ in SIGN, not just magnitude, which is the point.
"""
import math
from descent_model import atmosphere, gravity, FT, MPH

# --- vehicle (generic high-altitude two stage, order of magnitude) ----------------------
M0 = 60.0             # kg at liftoff
M_BURN1 = 35.0        # kg after booster drops
M_SUS = 18.0          # kg sustainer burnout
D_BODY = 0.1016       # m, 4 in sustainer
A_REF = math.pi * (D_BODY / 2) ** 2
CD = 0.40
CNA = 15.0            # per radian, finned airframe. Sensitivity shown below.

# generic two-stage profile: boost, coast, boost, coast to apogee
BURN1 = (0.0, 6.0, 1500 * FT)      # t0, t1, dv (m/s equivalent handled below)
COAST1 = (6.0, 14.0)
BURN2 = (14.0, 20.0, 2000 * FT)
DV1 = 1500 * FT * 1.0
DV2 = 2000 * FT * 1.0


def wind_at(z, jet_ft, jet_mph, width_ft=12000.0):
    """Single gaussian jet layer, blowing toward +x (east)."""
    d = (z / FT - jet_ft) / (width_ft / 2.0)
    return jet_mph * MPH * math.exp(-d * d)


def fly(mode, jet_ft=60000.0, jet_mph=120.0, cna=CNA, dt=0.01):
    """mode: 'free' | 'held' | 'dragonly' | 'nowind'"""
    z, vz, vx, t = 3906 * FT, 0.0, 0.0, 0.0
    m = M0
    while t < 400 and vz > -1:
        wx = 0.0 if mode == "nowind" else wind_at(z, jet_ft, jet_mph)
        u_rel = vx - wx
        _, _, rho, snd = atmosphere(z)
        vrel = math.hypot(u_rel, vz)
        if vrel < 1:
            vrel = 1.0

        # thrust
        thrust_a = 0.0
        if BURN1[0] <= t < BURN1[1]:
            thrust_a = DV1 / (BURN1[1] - BURN1[0])
            m = M0
        elif BURN2[0] <= t < BURN2[1]:
            thrust_a = DV2 / (BURN2[1] - BURN2[0])
            m = M_BURN1
        else:
            m = M_SUS if t > BURN2[1] else (M_BURN1 if t > BURN1[1] else M0)

        # aerodynamic horizontal coupling
        K = CD * A_REF
        if mode == "held":
            K = (CD + cna) * A_REF        # angle of attack is not corrected
        ax = -(rho * vrel * K / (2 * m)) * u_rel
        az = -gravity(z) - (rho * vrel * CD * A_REF / (2 * m)) * vz

        # thrust direction
        if thrust_a > 0:
            # Below rail-exit speed the vehicle cannot weathercock yet - the
            # rail holds it, and there is not enough airflow for fin authority.
            if mode == "free" and vrel > 30.0:
                # body axis along relative wind: thrust follows v_rel
                ax += thrust_a * (u_rel / vrel)
                az += thrust_a * (vz / vrel)
            else:
                az += thrust_a          # held vertical / naive / on the rail
        vx += ax * dt
        vz += az * dt
        z += vz * dt
        t += dt
    return {"apogee": z, "vx": vx, "t": t}


print("=" * 84)
print("HOW MUCH HORIZONTAL VELOCITY DOES A JET STREAM IMPART DURING ASCENT?")
print("=" * 84)
print("  120 mph jet, 12,000 ft thick, centred at 60,000 ft. Wind blows +x.")
print("  Positive vx = carried downwind. Negative = driven upwind.\n")
print("  %-28s %12s %14s %12s" %
      ("attitude assumption", "apogee ft", "vx at apogee", "vs no wind"))
base = fly("nowind")
for mode, label in (("nowind", "no wind at all"),
                    ("dragonly", "drag coupling only (naive)"),
                    ("free", "free weathercocking"),
                    ("held", "attitude held vertical")):
    r = fly(mode)
    print("  %-28s %12s %11.1f mph %11.1f mph" %
          (label, "{:,.0f}".format(r["apogee"] / FT), r["vx"] / MPH,
           (r["vx"] - base["vx"]) / MPH))

print("\n" + "=" * 84)
print("WHY: THE COUPLING STRENGTH RATIO")
print("=" * 84)
print("  stopping distance S = 2m/(rho*K).  Drag-only uses K = Cd*A.")
print("  A vehicle at angle of attack uses K = (Cd + C_N_alpha)*A,")
print("  which is %.0fx larger, so S is %.0fx SMALLER.\n" %
      ((CD + CNA) / CD, (CD + CNA) / CD))
print("  %10s %16s %18s" % ("alt ft", "S drag-only", "S with alpha"))
for a in (20000, 40000, 60000, 80000, 100000, 120000):
    _, _, rho, _ = atmosphere(a * FT)
    s1 = 2 * M_SUS / (rho * CD * A_REF)
    s2 = 2 * M_SUS / (rho * (CD + CNA) * A_REF)
    print("  %10s %13s ft %15s ft" %
          ("{:,}".format(a), "{:,.0f}".format(s1 / FT), "{:,.0f}".format(s2 / FT)))
print("\n  -> drag alone barely couples on the way up. Angle of attack does.")

print("\n" + "=" * 84)
print("SENSITIVITY: jet altitude, strength, and fin effectiveness")
print("=" * 84)
print("  %10s %10s %10s %14s %14s" %
      ("jet ft", "jet mph", "C_N_alpha", "free (upwind)", "held (downwind)"))
for jet_ft in (40000, 60000, 80000):
    for jet_mph in (80, 120):
        f = fly("free", jet_ft, jet_mph)
        h = fly("held", jet_ft, jet_mph)
        print("  %10s %10d %10.0f %11.1f mph %11.1f mph" %
              ("{:,}".format(jet_ft), jet_mph, CNA,
               (f["vx"] - base["vx"]) / MPH, (h["vx"] - base["vx"]) / MPH))
for cna in (8.0, 25.0):
    f = fly("free", 60000, 120, cna)
    h = fly("held", 60000, 120, cna)
    print("  %10s %10d %10.0f %11.1f mph %11.1f mph" %
          ("60,000", 120, cna, (f["vx"] - base["vx"]) / MPH,
           (h["vx"] - base["vx"]) / MPH))
