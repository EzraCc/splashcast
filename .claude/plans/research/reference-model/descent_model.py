"""
Reference descent model for Splashcast's extreme-altitude case (BALLS / Black Rock).

Pure stdlib Python so it ports mechanically to the client-side JS sim.
Everything here is 3-DOF point mass: no attitude, no lift, no wind shear turbulence.

Frame: local ENU at the pad. x = east (m), y = north (m), z = altitude MSL (m).
Velocity (vx, vy, vz) in m/s, inertial (ground) frame.

Naming follows the symbol key in the spec:
  SI internally, always; non-SI variables carry the unit in the name (altitudeFt).
  Greek spelled out lowercase (rho, beta, tau); subscripts become suffixes
  (T_b -> temp_base); physical constants SCREAMING_SNAKE (G0, OMEGA_E).
  Wind is (u, v, w) per meteorological convention; vehicle velocity is vx/vy/vz
  so the two never collide. Speed of sound is a_snd, never a bare `a`.
"""

import math

# ---------------------------------------------------------------- constants
G0 = 9.80665          # m/s^2, standard gravity
R_STAR = 8.31432      # J/(mol K), USSA76 value
M_AIR = 0.0289644     # kg/mol
R_AIR = R_STAR / M_AIR
GAMMA = 1.4
R_EARTH = 6356766.0   # m, USSA76 effective earth radius
OMEGA_E = 7.292115e-5 # rad/s, earth rotation rate

FT = 0.3048
MPH = 0.44704

# --------------------------------------------------- US Standard Atmosphere 1976
# (geopotential base height m, base temp K, lapse rate K/m)
_LAYERS = [
    (0.0,      288.15,  -0.0065),
    (11000.0,  216.65,   0.0),
    (20000.0,  216.65,   0.001),
    (32000.0,  228.65,   0.0028),
    (47000.0,  270.65,   0.0),
    (51000.0,  270.65,  -0.0028),
    (71000.0,  214.65,  -0.002),
    (84852.0,  186.946,  0.0),
]

def _base_pressures():
    p = [101325.0]
    for i in range(len(_LAYERS) - 1):
        hb, tb, lb = _LAYERS[i]
        ht = _LAYERS[i + 1][0]
        if lb == 0.0:
            p.append(p[i] * math.exp(-G0 * M_AIR * (ht - hb) / (R_STAR * tb)))
        else:
            p.append(p[i] * (tb / (tb + lb * (ht - hb))) ** (G0 * M_AIR / (R_STAR * lb)))
    return p

_PB = _base_pressures()
_RHO_86 = _PB[-1] * M_AIR / (R_STAR * _LAYERS[-1][1])


def geopotential(z):
    """Geometric altitude (m) -> geopotential altitude (m)."""
    return R_EARTH * z / (R_EARTH + z)


def atmosphere(z):
    """Geometric altitude (m) -> (T[K], p[Pa], rho[kg/m^3], a_sound[m/s]).

    Valid to 86 km geopotential. Above that we fall back to an exponential
    density tail (scale height 6 km). That region contributes essentially no
    drag, so its only job is to not produce NaNs or negative densities.
    """
    h = geopotential(z)
    if h >= _LAYERS[-1][0]:
        t = _LAYERS[-1][1]
        rho = _RHO_86 * math.exp(-(h - _LAYERS[-1][0]) / 6000.0)
        p = rho * R_AIR * t
        return t, p, rho, math.sqrt(GAMMA * R_AIR * t)

    for i in range(len(_LAYERS) - 1):
        hb, tb, lb = _LAYERS[i]
        if h < _LAYERS[i + 1][0]:
            break
    dh = h - hb
    t = tb + lb * dh
    if lb == 0.0:
        p = _PB[i] * math.exp(-G0 * M_AIR * dh / (R_STAR * tb))
    else:
        p = _PB[i] * (tb / t) ** (G0 * M_AIR / (R_STAR * lb))
    rho = p * M_AIR / (R_STAR * t)
    return t, p, rho, math.sqrt(GAMMA * R_AIR * t)


def gravity(z):
    """Altitude-corrected gravity. 3.7% weaker at 122 km than at the playa."""
    return G0 * (R_EARTH / (R_EARTH + z)) ** 2


# ------------------------------------------------------------------ drag model
# Cd vs Mach. These are PLACEHOLDER curves - replace with real airframe data
# (RASAero / OpenRocket / CFD). The point of carrying a curve at all is that a
# single subsonic Cd is wrong by 2-4x across a Mach 5 -> Mach 0.05 descent.
CD_STABLE = [(0.0, 0.35), (0.8, 0.38), (0.95, 0.60), (1.05, 0.78), (1.2, 0.72),
             (2.0, 0.55), (3.0, 0.47), (5.0, 0.42), (10.0, 0.40)]
CD_TUMBLING = [(0.0, 1.10), (0.8, 1.15), (1.0, 1.50), (1.2, 1.45), (2.0, 1.25),
               (3.0, 1.15), (5.0, 1.10), (10.0, 1.05)]
CD_CANOPY = [(0.0, 1.00), (0.3, 1.00), (0.6, 0.90)]


def interp_cd(curve, mach):
    if mach <= curve[0][0]:
        return curve[0][1]
    if mach >= curve[-1][0]:
        return curve[-1][1]
    for i in range(len(curve) - 1):
        m0, c0 = curve[i]
        m1, c1 = curve[i + 1]
        if mach <= m1:
            return c0 + (c1 - c0) * (mach - m0) / (m1 - m0)
    return curve[-1][1]


class Config:
    """One aerodynamic configuration (ballistic body, under drogue, under main)."""

    def __init__(self, name, mass, area, cd_curve):
        self.name = name
        self.mass = mass          # kg
        self.area = area          # m^2 reference area
        self.cd_curve = cd_curve

    def beta(self, mach):
        """Ballistic coefficient m / (Cd * A), kg/m^2."""
        return self.mass / (interp_cd(self.cd_curve, mach) * self.area)


def relaxation_time(beta, rho, v_rel):
    """tau: time for air-relative velocity mismatch to decay by 1/e, seconds.

    Standard quantity in aerosol / particle dynamics.
    """
    return 2.0 * beta / (rho * v_rel)


def stopping_distance(beta, rho):
    """S = tau * V = 2*beta/rho, metres of ALTITUDE, independent of descent rate.

    How far the body must fall before it has adopted the local wind. Standard
    quantity in aerosol / particle dynamics.
    """
    return 2.0 * beta / rho


def stokes_number(beta, rho, wind_layer_thickness):
    """St = S / L. The standard test for whether something follows a flow.

    St << 1 : wind-locked, the 1:1 assumption (and quasi-terminal descent) hold.
    St >> 1 : decoupled, the body coasts on its own momentum - integrate instead.
    """
    return stopping_distance(beta, rho) / wind_layer_thickness


# -------------------------------------------------------------- wind profile
class WindProfile:
    """Piecewise-linear (u, v) vs altitude - same shape as pressure-level
    forecast data, and the same representation PADS/CARP wind tables use.

    above_ceiling: 'hold' keeps the topmost data value, 'zero' assumes still air.
    """

    def __init__(self, levels, above_ceiling="zero"):
        self.levels = sorted(levels, key=lambda r: r[0])  # (z_m, u, v)
        self.above_ceiling = above_ceiling
        self.ceiling = self.levels[-1][0]

    def at(self, z):
        lv = self.levels
        if z <= lv[0][0]:
            return lv[0][1], lv[0][2]
        if z >= self.ceiling:
            if self.above_ceiling == "hold":
                return lv[-1][1], lv[-1][2]
            return 0.0, 0.0
        for i in range(len(lv) - 1):
            if z <= lv[i + 1][0]:
                z0, u0, v0 = lv[i]
                z1, u1, v1 = lv[i + 1]
                f = (z - z0) / (z1 - z0)
                return u0 + (u1 - u0) * f, v0 + (v1 - v0) * f
        return lv[-1][1], lv[-1][2]


# ------------------------------------------------------------------- dynamics
def derivs(state, cfg, wind, lat_rad, coriolis=True, drag=True, still_air=False):
    x, y, z, vx, vy, vz = state
    t, p, rho, a_snd = atmosphere(z)
    wx, wy = (0.0, 0.0) if still_air else wind.at(z)

    rvx, rvy, rvz = vx - wx, vy - wy, vz           # air-relative velocity
    vrel = math.sqrt(rvx * rvx + rvy * rvy + rvz * rvz)
    mach = vrel / a_snd if a_snd > 0 else 0.0

    ax = ay = az = 0.0
    if drag and vrel > 0.0 and rho > 0.0:
        beta = cfg.beta(mach)
        k = rho * vrel / (2.0 * beta)              # 1/s
        ax -= k * rvx
        ay -= k * rvy
        az -= k * rvz

    az -= gravity(z)

    if coriolis:
        # a_cor = -2 * Omega x v, Omega in ENU = (0, W cos(lat), W sin(lat))
        wy_ = OMEGA_E * math.cos(lat_rad)
        wz_ = OMEGA_E * math.sin(lat_rad)
        ax -= 2.0 * (wy_ * vz - wz_ * vy)
        ay -= 2.0 * (wz_ * vx)
        az -= 2.0 * (-wy_ * vx)

    return (vx, vy, vz, ax, ay, az), rho, mach, vrel


def rk4(state, dt, *args, **kw):
    def f(s):
        return derivs(s, *args, **kw)[0]
    k1 = f(state)
    s2 = [state[i] + 0.5 * dt * k1[i] for i in range(6)]
    k2 = f(s2)
    s3 = [state[i] + 0.5 * dt * k2[i] for i in range(6)]
    k3 = f(s3)
    s4 = [state[i] + dt * k3[i] for i in range(6)]
    k4 = f(s4)
    return [state[i] + dt / 6.0 * (k1[i] + 2 * k2[i] + 2 * k3[i] + k4[i])
            for i in range(6)]


def adaptive_dt(vz, accel, dz_target, dv_target, dt_min, dt_max):
    dt = dt_max
    if abs(vz) > 1e-6:
        dt = min(dt, dz_target / abs(vz))
    if accel > 1e-6:
        dt = min(dt, dv_target / accel)
    return max(dt_min, min(dt, dt_max))


def simulate(z0, vx0, vy0, vz0, configs, events, wind, lat_deg,
             ground_z=0.0, coriolis=True, drag=True, still_air=False,
             instant_wind=False, dz_target=100.0, dv_target=5.0,
             dt_min=0.002, dt_max=2.0, max_time=7200.0, sample_every=0.0):
    """events: list of (deploy_altitude_m, config_index), applied on the way down."""
    lat = math.radians(lat_deg)
    state = [0.0, 0.0, z0, vx0, vy0, vz0]
    ci = 0
    pending = sorted(events, key=lambda e: -e[0])
    time = 0.0
    peak_speed = 0.0
    peak_mach = 0.0
    peak_decel = 0.0
    peak_speed_z = z0
    peak_decel_z = z0
    samples = []
    next_sample = 0.0
    drag_onset_z = None

    while state[2] > ground_z and time < max_time:
        while pending and state[2] <= pending[0][0]:
            ci = pending.pop(0)[1]

        cfg = configs[ci]
        d, rho, mach, vrel = derivs(state, cfg, wind, lat, coriolis, drag, still_air)
        accel = math.sqrt(d[3] ** 2 + d[4] ** 2 + d[5] ** 2)

        speed = math.sqrt(state[3] ** 2 + state[4] ** 2 + state[5] ** 2)
        if speed > peak_speed:
            peak_speed, peak_speed_z = speed, state[2]
        peak_mach = max(peak_mach, mach)

        # drag deceleration magnitude (accel minus gravity contribution)
        if drag and rho > 0 and vrel > 0:
            k = rho * vrel / (2.0 * cfg.beta(mach))
            dmag = k * vrel
            if dmag > peak_decel:
                peak_decel, peak_decel_z = dmag, state[2]
            if drag_onset_z is None and dmag > 0.01 * G0:
                drag_onset_z = state[2]

        if sample_every and time >= next_sample:
            samples.append((time, state[2], speed, mach, rho, vrel))
            next_sample = time + sample_every

        dt = adaptive_dt(state[5], accel, dz_target, dv_target, dt_min, dt_max)
        if state[2] - ground_z < abs(state[5]) * dt:
            dt = max(dt_min, (state[2] - ground_z) / max(abs(state[5]), 1e-6))

        state = rk4(state, dt, cfg, wind, lat, coriolis, drag, still_air)
        time += dt

        if instant_wind:
            # "moves with the wind 1:1" assumption: horizontal velocity is
            # overwritten with the local wind every step.
            wx, wy = (0.0, 0.0) if still_air else wind.at(state[2])
            state[3], state[4] = wx, wy

    return {
        "time": time,
        "x": state[0], "y": state[1], "z": state[2],
        "vz_impact": state[5],
        "speed_impact": math.sqrt(state[3] ** 2 + state[4] ** 2 + state[5] ** 2),
        "peak_speed": peak_speed, "peak_speed_z": peak_speed_z,
        "peak_mach": peak_mach,
        "peak_decel": peak_decel, "peak_decel_z": peak_decel_z,
        "drag_onset_z": drag_onset_z,
        "range": math.sqrt(state[0] ** 2 + state[1] ** 2),
        "samples": samples,
    }
