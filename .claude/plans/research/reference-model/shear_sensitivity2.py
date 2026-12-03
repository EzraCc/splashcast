"""Redo the shear/easing sensitivity with a 100 fps drogue at every altitude.

A 100 fps drogue has beta = 49.4 instead of 12.4, so the stopping distance S is
about 4x larger at every altitude. That pushes S into the same size range as
real shear-layer thickness, which is exactly where the instant-wind assumption
should start to break.
"""
import math
from descent_model import (atmosphere, gravity, Config, WindProfile, simulate,
                           stopping_distance, CD_CANOPY, FT, MPH)

GROUND = 3906 * FT
LAT = 40.8707
MASS = 25.0


def beta_for(fps, agl_ft=1500):
    z = GROUND + agl_ft * FT
    _, _, rho, _ = atmosphere(z)
    return (fps * FT) ** 2 * rho / (2 * gravity(z))


B100 = beta_for(100)
B_MAIN = beta_for(20, 700)
DROGUE100 = Config("drogue100", MASS, MASS / B100, CD_CANOPY)
MAIN = Config("main20", MASS, MASS / B_MAIN, CD_CANOPY)
MAIN_AGL = 1500 * FT

SMOOTH = WindProfile([
    (0, 3.0, 1.0), (1500, 8.0, 3.0), (3000, 12.0, 4.0), (5000, 16.0, 4.0),
    (8000, 22.0, 3.0), (12000, 30.0, 2.0), (16000, 18.0, 0.0),
    (20000, 6.0, -2.0), (25000, -6.0, -3.0), (31000, -14.0, -3.0),
], above_ceiling="zero")

SHARP = WindProfile([
    (0, 3.0, 1.0), (500, 4.0, 1.0),
    (700, 20.0, 6.0), (1100, 21.0, 6.0), (1300, 6.0, 2.0),
    (2500, 7.0, 2.0), (2700, 16.0, 4.0),
    (8000, 22.0, 3.0), (12000, 30.0, 2.0), (15500, 28.0, 1.0),
    (16200, -8.0, -2.0), (20000, -7.0, -2.0),
    (25000, -6.0, -3.0), (31000, -14.0, -3.0),
], above_ceiling="zero")

print("100 fps drogue: beta = %.1f kg/m2   (50 fps was %.1f)" % (B100, beta_for(50)))
print("\nstopping distance S = 2b/rho:")
print("  %10s %14s %14s" % ("alt ft", "100 fps drogue", "50 fps drogue"))
for a in (1000, 3000, 5000, 10000, 15000, 20000, 30000, 40000):
    _, _, rho, _ = atmosphere(a * FT)
    print("  %10s %12.0f m %12.0f m" %
          ("{:,}".format(a), stopping_distance(B100, rho),
           stopping_distance(beta_for(50), rho)))


def compare(label, z0):
    print("\n" + "=" * 78)
    print(label)
    print("=" * 78)
    out = {}
    for pname, wind in (("smooth profile", SMOOTH), ("sharp shear", SHARP)):
        phys = simulate(z0, 0, 0, 0, [DROGUE100, MAIN],
                        [(GROUND + MAIN_AGL, 1)], wind, LAT, ground_z=GROUND,
                        dz_target=10.0, dv_target=0.5, max_time=20000)
        inst = simulate(z0, 0, 0, 0, [DROGUE100, MAIN],
                        [(GROUND + MAIN_AGL, 1)], wind, LAT, ground_z=GROUND,
                        dz_target=10.0, dv_target=0.5, max_time=20000,
                        instant_wind=True)
        d = math.hypot(phys["x"] - inst["x"], phys["y"] - inst["y"])
        out[pname] = (phys["range"], d)
        print("  %-16s physical %7.3f mi | instant %7.3f mi |"
              " EASING ERROR %6.0f m (%.0f ft)" %
              (pname, phys["range"] / 1609.34, inst["range"] / 1609.34,
               d, d / FT))
    prof_diff = abs(out["smooth profile"][0] - out["sharp shear"][0])
    print("  profile shape alone moves the landing %6.0f m (%.0f ft)" %
          (prof_diff, prof_diff / FT))


compare("A. 10,000 ft apogee, 100 fps drogue, main at 1,500 ft AGL", 10000 * FT)
compare("B. 40,000 ft apogee, 100 fps drogue", 40000 * FT)
compare("C. 370,000 ft apogee, 100 fps drogue", 370000 * FT)

print("\n" + "=" * 78)
print("EASING ERROR vs DROGUE DESCENT RATE  (40,000 ft flight, sharp shear)")
print("=" * 78)
print("  %10s %10s %12s %14s" % ("drogue fps", "beta", "S at 15k ft", "easing error"))
for fps in (20, 50, 75, 100, 150, 200, 300):
    b = beta_for(fps)
    cfg = Config("d", MASS, MASS / b, CD_CANOPY)
    phys = simulate(40000 * FT, 0, 0, 0, [cfg, MAIN], [(GROUND + MAIN_AGL, 1)],
                    SHARP, LAT, ground_z=GROUND, dz_target=10.0,
                    dv_target=0.5, max_time=20000)
    inst = simulate(40000 * FT, 0, 0, 0, [cfg, MAIN], [(GROUND + MAIN_AGL, 1)],
                    SHARP, LAT, ground_z=GROUND, dz_target=10.0,
                    dv_target=0.5, max_time=20000, instant_wind=True)
    d = math.hypot(phys["x"] - inst["x"], phys["y"] - inst["y"])
    _, _, rho15, _ = atmosphere(15000 * FT)
    print("  %10d %10.1f %10.0f m %10.0f m (%.0f ft)" %
          (fps, b, stopping_distance(b, rho15), d, d / FT))
