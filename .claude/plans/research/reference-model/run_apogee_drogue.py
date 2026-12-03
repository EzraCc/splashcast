"""Corrected configuration: drogue deploys AT APOGEE, in vacuum.

Loads build gradually as density rises on the way down rather than arriving as
a shock, so the question is not "does it survive deployment" but "where does
peak dynamic pressure actually occur, and how long is the thing in the wind".
"""
import math
from descent_model import (atmosphere, Config, WindProfile, simulate,
                           CD_CANOPY, CD_STABLE, FT, MPH, G0)

LAT, GROUND, APOGEE = 40.8707, 3906 * FT, 400000 * FT
MASS = 25.0

WIND = WindProfile([
    (0, 2.0, 0.0), (1000, 4.0, 1.0), (3000, 8.0, 2.0), (6000, 18.0, 3.0),
    (9000, 30.0, 4.0), (12000, 40.0, 3.0), (15000, 25.0, 2.0),
    (18000, 12.0, 0.0), (20000, 6.0, -1.0), (25000, -5.0, -2.0),
    (30000, -15.0, -3.0), (31000, -18.0, -3.0),
], above_ceiling="zero")

MAIN_Z = GROUND + 1500 * FT
CFG_MAIN = Config("main", MASS, 12.0, CD_CANOPY)


def drogue(cda):
    return Config("drogue CdA=%.1f" % cda, MASS, cda, CD_CANOPY)


def peak_q(samples):
    best = (0.0, 0.0)
    for (t, z, spd, mach, rho, vrel) in samples:
        q = 0.5 * rho * vrel * vrel
        if q > best[0]:
            best = (q, z)
    return best


def hr(t):
    print("\n" + "=" * 74); print(t); print("=" * 74)


hr("1. DROGUE AT APOGEE, 400,000 ft  (25 kg, main at 1,500 ft AGL)")
print("  %-12s %9s %8s %10s %9s %10s %9s" %
      ("drogue CdA", "peak mph", "Mach", "peak g", "@ ft", "descent", "drift mi"))
for cda in (0.2, 0.5, 1.0, 2.0):
    cfg = drogue(cda)
    r = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], WIND, LAT,
                 ground_z=GROUND, dz_target=50.0, dv_target=2.0,
                 max_time=20000, sample_every=0.5)
    q, qz = peak_q(r["samples"])
    print("  %-12s %9.0f %8.2f %10.1f %9s %8.1f m %9.2f" %
          ("%.1f m2 (b=%.0f)" % (cda, MASS / cda), r["peak_speed"] / MPH,
           r["peak_mach"], r["peak_decel"] / G0,
           "{:,.0f}".format(r["peak_decel_z"] / FT), r["time"] / 60,
           r["range"] / 1609.34))
    print("      peak dynamic pressure %6.0f Pa at %s ft;  impact %.0f mph" %
          (q, "{:,.0f}".format(qz / FT), r["speed_impact"] / MPH))

hr("2. SAME FLIGHT, NO DROGUE (what apogee deployment actually buys)")
cfg = Config("bare", MASS, math.pi * 0.075 ** 2, CD_STABLE)
r = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], WIND, LAT,
             ground_z=GROUND, dz_target=50.0, dv_target=2.0,
             max_time=20000, sample_every=0.5)
q, qz = peak_q(r["samples"])
print("  bare airframe: peak %.0f mph (M%.1f), %.1f g at %s ft, descent %.1f min,"
      % (r["peak_speed"] / MPH, r["peak_mach"], r["peak_decel"] / G0,
         "{:,.0f}".format(r["peak_decel_z"] / FT), r["time"] / 60))
print("                 peak q %.0f Pa at %s ft, drift %.2f mi" %
      (q, "{:,.0f}".format(qz / FT), r["range"] / 1609.34))

hr("3. WIND COUPLING FOR THE REAL PROFILE (drogue CdA=0.5, beta=50)")
cfg = drogue(0.5)
phys = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], WIND, LAT,
                ground_z=GROUND, dz_target=50.0, dv_target=2.0, max_time=20000)
inst = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], WIND, LAT,
                ground_z=GROUND, dz_target=50.0, dv_target=2.0, max_time=20000,
                instant_wind=True)
d = math.hypot(phys["x"] - inst["x"], phys["y"] - inst["y"])
print("  physical relaxation : drift %7.2f mi,  descent %5.1f min" %
      (phys["range"] / 1609.34, phys["time"] / 60))
print("  instant 1:1 wind    : drift %7.2f mi,  descent %5.1f min" %
      (inst["range"] / 1609.34, inst["time"] / 60))
print("  landing difference  : %7.2f mi (%.0f m)" % (d / 1609.34, d))

hr("4. CORIOLIS, WITH THE REAL (LONG) DESCENT")
on = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], WIND, LAT,
              ground_z=GROUND, coriolis=True, dz_target=50.0, dv_target=2.0, max_time=20000)
off = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], WIND, LAT,
               ground_z=GROUND, coriolis=False, dz_target=50.0, dv_target=2.0, max_time=20000)
d = math.hypot(on["x"] - off["x"], on["y"] - off["y"])
print("  descent %.1f min -> coriolis shifts landing %.0f m (%.2f mi)" %
      (on["time"] / 60, d, d / 1609.34))

hr("5. WIND ABOVE THE ~100k ft DATA CEILING, WITH A DROGUE OUT UP THERE")
for mode in ("zero", "hold"):
    w = WindProfile(WIND.levels, above_ceiling=mode)
    r = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], w, LAT,
                 ground_z=GROUND, dz_target=50.0, dv_target=2.0, max_time=20000)
    print("  above ceiling = %-5s : drift %6.2f mi, landing (%8.0f, %8.0f) m" %
          (mode, r["range"] / 1609.34, r["x"], r["y"]))

hr("6. WHERE THE TIME GOES (drogue CdA=0.5)")
r = simulate(APOGEE, 0, 0, 0, [cfg, CFG_MAIN], [(MAIN_Z, 1)], WIND, LAT,
             ground_z=GROUND, dz_target=50.0, dv_target=2.0, max_time=20000,
             sample_every=1.0)
bands = [(400000, 200000), (200000, 100000), (100000, 50000),
         (50000, 30000), (30000, 10000), (10000, 3906)]
print("  %-22s %10s %10s %12s" % ("band (ft)", "minutes", "% of time", "descent mph"))
for hi, lo in bands:
    inb = [s for s in r["samples"] if lo * FT <= s[1] <= hi * FT]
    if len(inb) < 2:
        continue
    dur = inb[-1][0] - inb[0][0]
    avg = sum(s[2] for s in inb) / len(inb)
    print("  %-22s %10.1f %9.0f%% %12.0f" %
          ("%s - %s" % ("{:,}".format(hi), "{:,}".format(lo)),
           dur / 60, 100 * dur / r["time"], avg / MPH))
