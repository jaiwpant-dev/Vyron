"""Orb widget: VYRON's living state indicator.

Alpha 0.14: a futuristic, 3D-looking animated orb painted entirely
with QPainter - a layered radial-gradient sphere (nebula blobs,
inner swirl arcs, wireframe meridians, fresnel rim, specular
highlight, glowing nucleus) wrapped in three tilted gyroscope rings
and depth-sorted orbiting particles, inside a rotating HUD bracket
frame. Every state has its own motion, eased smoothly into the next
(colour included), so the orb never jumps or looks like a stuck
spinner:

- standby:   subtle idle - slow breathe, lazy orbit, dim glow
- waiting:   slow, deeper breathe (mic open, waiting for "hey VYRON")
- listening: expanding ripples rolling out from the sphere
- thinking:  fast particle orbit with trails, rapid inner swirl
- executing: a bright sweep racing around the outer ring
- reporting: the core pulses like a voice while VYRON speaks
- stopped / outcome (done, error, stopped): settles to a calm,
  slow drift in the semantic outcome colour until the next task

The state is always also shown as text, so colour is never the only
signal. Animation runs on one ~30 fps timer while the widget is
visible and pauses when hidden; a frame is only a few dozen cheap
shapes at hero size (fewer at the floating widget's compact size),
so idle CPU stays negligible on a modest laptop.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from vyron.app.theme import THEME
from vyron.core.models import SessionState

_OUTCOME_TEXT = {"done": "DONE", "error": "ERROR", "stopped": "STOPPED"}
# States that mean "new work started": they clear the last outcome.
_ACTIVE = (
    SessionState.WAITING_FOR_WAKE_WORD,
    SessionState.LISTENING,
    SessionState.THINKING,
    SessionState.EXECUTING,
)

# Motion targets per state. Current values ease toward these every
# frame, so state changes feel like one continuous organism.
#   orbit/ring/swirl: angular speeds (rad/s)
#   glow:             halo + particle brightness, 0..1
#   pulse_amp/hz:     sphere breathing depth and rate
#   core:             nucleus pulse depth (reporting = speaking)
#   ripple/sweep:     strength of the listening ripples / executing
#                     outer sweep, 0..1 (fades in and out)
_MOTION: dict[SessionState, dict[str, float]] = {
    SessionState.STANDBY: dict(
        orbit=0.18, ring=0.12, swirl=0.25, glow=0.38,
        pulse_amp=0.012, pulse_hz=0.18, core=0.04, ripple=0.0, sweep=0.0,
    ),
    SessionState.WAITING_FOR_WAKE_WORD: dict(
        orbit=0.38, ring=0.22, swirl=0.45, glow=0.58,
        pulse_amp=0.035, pulse_hz=0.28, core=0.07, ripple=0.0, sweep=0.0,
    ),
    SessionState.LISTENING: dict(
        orbit=0.95, ring=0.55, swirl=0.90, glow=0.88,
        pulse_amp=0.030, pulse_hz=1.10, core=0.10, ripple=1.0, sweep=0.0,
    ),
    SessionState.THINKING: dict(
        orbit=2.70, ring=1.35, swirl=2.40, glow=0.92,
        pulse_amp=0.020, pulse_hz=1.60, core=0.08, ripple=0.0, sweep=0.0,
    ),
    SessionState.EXECUTING: dict(
        orbit=1.45, ring=0.80, swirl=1.10, glow=0.95,
        pulse_amp=0.025, pulse_hz=1.30, core=0.09, ripple=0.0, sweep=1.0,
    ),
    SessionState.REPORTING: dict(
        orbit=0.80, ring=0.45, swirl=0.70, glow=0.90,
        pulse_amp=0.030, pulse_hz=2.10, core=0.28, ripple=0.45, sweep=0.0,
    ),
    SessionState.STOPPED: dict(
        orbit=0.08, ring=0.05, swirl=0.12, glow=0.45,
        pulse_amp=0.008, pulse_hz=0.15, core=0.02, ripple=0.0, sweep=0.0,
    ),
}
_OUTCOME_MOTION: dict[str, dict[str, float]] = {
    "done": dict(
        orbit=0.25, ring=0.16, swirl=0.35, glow=0.70,
        pulse_amp=0.020, pulse_hz=0.50, core=0.08, ripple=0.0, sweep=0.0,
    ),
    "error": dict(
        orbit=0.06, ring=0.04, swirl=0.10, glow=0.55,
        pulse_amp=0.008, pulse_hz=0.15, core=0.02, ripple=0.0, sweep=0.0,
    ),
    "stopped": dict(
        orbit=0.08, ring=0.05, swirl=0.12, glow=0.45,
        pulse_amp=0.008, pulse_hz=0.15, core=0.02, ripple=0.0, sweep=0.0,
    ),
}


@dataclass(frozen=True)
class _Ring:
    """One tilted gyroscope ring around the sphere."""

    radius: float        # fraction of the widget half-size
    squash: float        # ellipse minor/major ratio (the tilt depth)
    tilt: float          # base rotation of the ellipse, radians
    dash: tuple[float, ...]  # dash pattern, in pen-width units
    width: float
    alpha: int
    speed: float         # dash/node travel, signed multiple of ring speed
    wobble_phase: float


_RINGS = (
    _Ring(0.90, 0.34, -0.32, (7.0, 3.5), 2.2, 205, 1.0, 0.0),
    _Ring(0.80, 0.44, 0.42, (0.1, 3.2), 2.6, 150, -0.7, 2.1),
    _Ring(0.74, 0.30, 1.15, (11.0, 5.0), 1.6, 115, 0.55, 4.2),
)


@dataclass(frozen=True)
class _Particle:
    radius: float        # fraction of the widget half-size
    squash: float
    tilt: float
    speed: float         # signed multiple of the orbit speed
    phase: float
    size: float          # core radius at hero size, px
    twinkle: float


def _make_particles(count: int = 14) -> tuple[_Particle, ...]:
    rng = random.Random(202614)  # fixed seed: same sky every launch
    particles = []
    for _ in range(count):
        direction = -1.0 if rng.random() < 0.2 else 1.0
        particles.append(
            _Particle(
                radius=rng.uniform(0.66, 0.96),
                squash=rng.uniform(0.30, 0.92),
                tilt=rng.uniform(-0.6, 0.6),
                speed=direction * rng.uniform(0.55, 1.25),
                phase=rng.uniform(0.0, 2 * math.pi),
                size=rng.uniform(0.9, 2.6),
                twinkle=rng.uniform(0.0, 2 * math.pi),
            )
        )
    return tuple(particles)


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    """Blend two colours; t=0 is ``a``, t=1 is ``b``."""
    return QColor.fromRgbF(
        a.redF() + (b.redF() - a.redF()) * t,
        a.greenF() + (b.greenF() - a.greenF()) * t,
        a.blueF() + (b.blueF() - a.blueF()) * t,
    )


def _alpha(colour: QColor, alpha: float) -> QColor:
    result = QColor(colour)
    result.setAlpha(max(0, min(255, int(alpha))))
    return result


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass
class _Frame:
    """Per-paint geometry and palette, computed once per frame."""

    cx: float
    cy: float
    radius: float        # widget half-size
    sphere: float        # sphere radius, breathing included
    width_scale: float   # pen widths shrink with the widget
    detail: bool         # False at compact size: fewer ornaments
    pulse: float         # -1..1 breathing value this frame
    glow: float          # effective glow this frame
    base: QColor
    light: QColor
    pale: QColor
    deep: QColor


class OrbWidget(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = SessionState.STANDBY
        self._outcome: Optional[str] = None
        self._motion = dict(_MOTION[SessionState.STANDBY])
        self._colour = QColor(THEME.orb_colours[SessionState.STANDBY])
        self._particles = _make_particles()
        self._time = 0.0
        self._orbit = 0.0
        self._ring = 0.0
        self._swirl = 0.0
        self._sweep = 0.0
        self._ripple = 0.0        # 0..1 cycle for expanding ripples
        self._pulse_phase = 0.0
        self.setFixedSize(THEME.orb_size, THEME.orb_size)
        self.setToolTip("VYRON state: standby")
        self._elapsed = QElapsedTimer()
        self._elapsed.start()
        # ~30 fps is plenty for this motion and keeps idle CPU tiny.
        # The timer only runs while the widget is visible (see
        # showEvent/hideEvent); standby still gets its subtle idle
        # animation instead of freezing like the old orb.
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._timer.timeout.connect(self._tick)

    # -- public API ---------------------------------------------------

    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def outcome(self) -> Optional[str]:
        return self._outcome

    @property
    def display_text(self) -> str:
        if self._outcome:
            return _OUTCOME_TEXT[self._outcome]
        return self._state.value.upper()

    def set_state(self, state: SessionState) -> None:
        self._state = state
        if state in _ACTIVE:
            self._outcome = None  # new work clears the last outcome
        self.setToolTip(f"VYRON state: {self.display_text.lower()}")
        self.update()

    def set_outcome(self, kind: Optional[str]) -> None:
        """Show a finished task's outcome: 'done', 'error', or 'stopped'."""
        self._outcome = kind if kind in _OUTCOME_TEXT else None
        self.setToolTip(f"VYRON state: {self.display_text.lower()}")
        self.update()

    # -- animation ----------------------------------------------------

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._elapsed.restart()  # no time jump after being hidden
        if not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().hideEvent(event)
        self._timer.stop()  # pause while hidden: zero idle cost

    def _target_motion(self) -> dict[str, float]:
        if self._outcome:
            return _OUTCOME_MOTION[self._outcome]
        return _MOTION[self._state]

    def _target_colour(self) -> QColor:
        if self._outcome:
            return QColor(THEME.orb_outcome_colours[self._outcome])
        return QColor(THEME.orb_colours[self._state])

    def _tick(self) -> None:
        dt = min(self._elapsed.restart() / 1000.0, 0.1)
        if dt <= 0.0 or not self.isVisible() or self.window().isMinimized():
            return
        # Ease motion and colour toward the state's targets.
        ease = 1.0 - math.exp(-dt * 3.5)
        for key, target in self._target_motion().items():
            self._motion[key] += (target - self._motion[key]) * ease
        colour_ease = 1.0 - math.exp(-dt * 5.0)
        self._colour = _mix(self._colour, self._target_colour(), colour_ease)

        motion = self._motion
        self._time += dt
        self._orbit += dt * motion["orbit"]
        self._ring += dt * motion["ring"]
        self._swirl += dt * motion["swirl"]
        # The sweep accelerates in and coasts out with its strength.
        self._sweep += dt * 2.4 * motion["sweep"]
        self._ripple = (self._ripple + dt * 0.5 * (0.3 + 0.7 * motion["ripple"])) % 1.0
        self._pulse_phase += dt * 2 * math.pi * motion["pulse_hz"]
        self.update()

    # -- painting -----------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        frame = self._make_frame()
        self._draw_glow(painter, frame)
        self._draw_shadow(painter, frame)
        self._draw_ripples(painter, frame)
        if frame.detail:
            self._draw_brackets(painter, frame)
        # Back halves first, sphere over them, then front halves:
        # that layering is what sells the 3D depth.
        self._draw_rings(painter, frame, front=False)
        self._draw_particles(painter, frame, front=False)
        self._draw_sphere(painter, frame)
        self._draw_rings(painter, frame, front=True)
        self._draw_particles(painter, frame, front=True)
        self._draw_sweep(painter, frame)
        painter.end()

    def _make_frame(self) -> _Frame:
        side = min(self.width(), self.height())
        radius = side / 2.0
        pulse = math.sin(self._pulse_phase)
        motion = self._motion
        white = QColor(THEME.orb_highlight)
        return _Frame(
            cx=self.width() / 2.0,
            cy=self.height() / 2.0,
            radius=radius,
            sphere=radius * 0.575 * (1.0 + motion["pulse_amp"] * pulse),
            width_scale=_clamp(side / THEME.orb_size, 0.55, 1.15),
            detail=side >= 110,
            pulse=pulse,
            glow=_clamp(motion["glow"] * (1.0 + 0.35 * motion["core"] * pulse), 0.0, 1.15),
            base=QColor(self._colour),
            light=_mix(self._colour, white, 0.55),
            pale=_mix(self._colour, white, 0.85),
            deep=_mix(self._colour, QColor(THEME.orb_core_deep), 0.72),
        )

    @staticmethod
    def _ellipse_point(
        cx: float, cy: float, radius: float, squash: float, tilt: float, angle: float
    ) -> QPointF:
        x = radius * math.cos(angle)
        y = radius * squash * math.sin(angle)
        cos_t, sin_t = math.cos(tilt), math.sin(tilt)
        return QPointF(cx + x * cos_t - y * sin_t, cy + x * sin_t + y * cos_t)

    def _arc_path(
        self, frame: _Frame, radius: float, squash: float, tilt: float,
        start: float, span: float, steps: int = 36,
    ) -> QPainterPath:
        path = QPainterPath()
        for i in range(steps + 1):
            angle = start + span * i / steps
            point = self._ellipse_point(frame.cx, frame.cy, radius, squash, tilt, angle)
            if i == 0:
                path.moveTo(point)
            else:
                path.lineTo(point)
        return path

    def _draw_glow(self, painter: QPainter, frame: _Frame) -> None:
        """Ambient halo behind everything, breathing with the orb."""
        halo_radius = frame.radius * (0.94 + 0.06 * frame.pulse)
        halo = QRadialGradient(frame.cx, frame.cy, halo_radius)
        halo.setColorAt(0.0, _alpha(frame.base, 78 * frame.glow))
        halo.setColorAt(0.55, _alpha(frame.base, 42 * frame.glow))
        halo.setColorAt(1.0, _alpha(frame.base, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawEllipse(QRectF(
            frame.cx - frame.radius, frame.cy - frame.radius,
            2 * frame.radius, 2 * frame.radius,
        ))

    def _draw_shadow(self, painter: QPainter, frame: _Frame) -> None:
        """Soft contact shadow under the sphere grounds it in space."""
        width = frame.sphere * 1.55
        height = frame.sphere * 0.30
        cy = frame.cy + frame.sphere * 0.95
        shadow = QRadialGradient(frame.cx, cy, width / 2.0)
        shadow.setColorAt(0.0, QColor(0, 0, 0, 95))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.save()
        painter.translate(frame.cx, cy)
        painter.scale(1.0, height / width)
        painter.translate(-frame.cx, -cy)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shadow)
        painter.drawEllipse(QRectF(frame.cx - width / 2, cy - width / 2, width, width))
        painter.restore()

    def _draw_ripples(self, painter: QPainter, frame: _Frame) -> None:
        """Listening (and softly, reporting): rings rolling outward."""
        strength = self._motion["ripple"]
        if strength < 0.02:
            return
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(3):
            frac = (self._ripple + i / 3.0) % 1.0
            radius = frame.sphere * (1.04 + 0.64 * frac)
            alpha = strength * (1.0 - frac) ** 1.5 * 155
            width = (2.6 * (1.0 - frac) + 0.8) * frame.width_scale
            painter.setPen(QPen(_alpha(frame.light, alpha), width))
            painter.drawEllipse(QRectF(
                frame.cx - radius, frame.cy - radius, 2 * radius, 2 * radius,
            ))

    def _draw_brackets(self, painter: QPainter, frame: _Frame) -> None:
        """Slowly rotating HUD corner arcs framing the orb."""
        painter.setBrush(Qt.BrushStyle.NoBrush)
        pen = QPen(
            _alpha(frame.base, 55 + 75 * frame.glow),
            2.0 * frame.width_scale,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
        )
        painter.setPen(pen)
        start = self._ring * 0.35
        for i in range(4):
            path = self._arc_path(
                frame, frame.radius * 0.965, 1.0, 0.0,
                start + i * math.pi / 2.0, 0.62, steps=18,
            )
            painter.drawPath(path)

    def _draw_rings(self, painter: QPainter, frame: _Frame, front: bool) -> None:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Front half is the lower half of the ellipse (sin > 0 in
        # screen coordinates); the back half passes behind the sphere.
        start, span = (0.0, math.pi) if front else (math.pi, math.pi)
        for ring in _RINGS:
            tilt = ring.tilt + 0.10 * math.sin(self._time * 0.23 + ring.wobble_phase)
            radius = frame.radius * ring.radius
            path = self._arc_path(frame, radius, ring.squash, tilt, start, span)
            depth_alpha = 1.0 if front else 0.55
            # Wide faint pass = glow, thin pass = the ring itself.
            for width_factor, alpha_factor in ((3.2, 0.16), (1.0, 1.0)):
                pen = QPen(
                    _alpha(frame.base, ring.alpha * depth_alpha * alpha_factor
                           * (0.45 + 0.55 * frame.glow)),
                    ring.width * width_factor * frame.width_scale,
                    Qt.PenStyle.CustomDashLine,
                    Qt.PenCapStyle.RoundCap,
                )
                pen.setDashPattern(list(ring.dash))
                # Travelling dashes make the ring read as rotating.
                pen.setDashOffset(-self._ring * 9.0 * ring.speed)
                painter.setPen(pen)
                painter.drawPath(path)
            # A bright node travelling along each ring, sized and
            # dimmed by depth, drawn only in its own layer.
            for offset in (0.0, math.pi):
                angle = self._ring * 1.4 * ring.speed + ring.wobble_phase + offset
                if (math.sin(angle) > 0) != front:
                    continue
                point = self._ellipse_point(
                    frame.cx, frame.cy, radius, ring.squash, tilt, angle,
                )
                depth = (math.sin(angle) + 1.0) / 2.0
                size = (1.6 + 1.8 * depth) * frame.width_scale
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_alpha(frame.pale, 60 + 170 * depth * frame.glow))
                painter.drawEllipse(QRectF(
                    point.x() - size, point.y() - size, 2 * size, 2 * size,
                ))
                painter.setBrush(Qt.BrushStyle.NoBrush)

    def _draw_particles(self, painter: QPainter, frame: _Frame, front: bool) -> None:
        particles = self._particles if frame.detail else self._particles[:8]
        # Trails appear as orbit speed rises (thinking most of all).
        trail_strength = _clamp((self._motion["orbit"] - 0.7) / 1.6, 0.0, 1.0)
        painter.setPen(Qt.PenStyle.NoPen)
        for particle in particles:
            angle = particle.phase + self._orbit * particle.speed
            if (math.sin(angle) > 0) != front:
                continue
            depth = (math.sin(angle) + 1.0) / 2.0  # 0 far, 1 near
            twinkle = 0.75 + 0.25 * math.sin(self._time * 2.0 + particle.twinkle)
            alpha = (55 + 165 * frame.glow) * (0.35 + 0.65 * depth) * twinkle
            size = particle.size * frame.width_scale * (0.6 + 0.65 * depth)
            radius = frame.radius * particle.radius
            steps = 4 if (trail_strength > 0.05 and frame.detail) else 1
            for step in range(steps - 1, -1, -1):
                trail_angle = angle - math.copysign(step * 0.07, particle.speed)
                point = self._ellipse_point(
                    frame.cx, frame.cy, radius, particle.squash,
                    particle.tilt, trail_angle,
                )
                fade = 1.0 if step == 0 else trail_strength * 0.38 / step
                dot = size * (1.0 - 0.18 * step)
                # Halo (near side only; far particles are dim anyway),
                # then the bright core of the particle.
                if front and step == 0:
                    painter.setBrush(_alpha(frame.base, alpha * 0.28))
                    painter.drawEllipse(QRectF(
                        point.x() - dot * 2.6, point.y() - dot * 2.6,
                        dot * 5.2, dot * 5.2,
                    ))
                painter.setBrush(_alpha(frame.pale, alpha * fade))
                painter.drawEllipse(QRectF(
                    point.x() - dot, point.y() - dot, 2 * dot, 2 * dot,
                ))

    def _draw_sphere(self, painter: QPainter, frame: _Frame) -> None:
        cx, cy, sphere = frame.cx, frame.cy, frame.sphere
        rect = QRectF(cx - sphere, cy - sphere, 2 * sphere, 2 * sphere)

        # Base body: light falls from the top-left, the far side
        # falls off to near-black - the core of the 3D illusion.
        body = QRadialGradient(
            cx - sphere * 0.38, cy - sphere * 0.42, sphere * 1.55,
            cx - sphere * 0.18, cy - sphere * 0.20,
        )
        body.setColorAt(0.0, _mix(frame.base, QColor(THEME.orb_highlight), 0.38))
        body.setColorAt(0.30, frame.base)
        body.setColorAt(0.62, _mix(frame.base, QColor(THEME.orb_core), 0.55))
        body.setColorAt(0.88, frame.deep)
        body.setColorAt(1.0, QColor(THEME.orb_core_deep))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(body)
        painter.drawEllipse(rect)

        # Everything inside the glass is clipped to the sphere.
        painter.save()
        clip = QPainterPath()
        clip.addEllipse(rect)
        painter.setClipPath(clip)
        self._draw_nebula(painter, frame)
        if frame.detail:
            self._draw_wireframe(painter, frame)
        self._draw_swirl(painter, frame)
        self._draw_core(painter, frame)
        # Fresnel rim: the edge of the glass catches the light.
        rim = QRadialGradient(cx, cy, sphere)
        rim.setColorAt(0.72, _alpha(frame.base, 0))
        rim.setColorAt(0.92, _alpha(frame.base, 85 * frame.glow))
        rim.setColorAt(1.0, _alpha(frame.pale, 165 * frame.glow))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rim)
        painter.drawEllipse(rect)
        painter.restore()

        # Crisp edge, a reflected-light arc along the bottom, and
        # the specular highlight that sells the glossy surface.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_alpha(frame.light, 120 + 80 * frame.glow),
                            1.4 * frame.width_scale))
        painter.drawEllipse(rect)
        painter.setPen(QPen(
            _alpha(frame.light, 170 * frame.glow), 2.2 * frame.width_scale,
            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
        ))
        painter.drawPath(self._arc_path(
            frame, sphere * 0.985, 1.0, 0.0, math.radians(35), math.radians(110),
            steps=28,
        ))
        self._draw_specular(painter, frame)

    def _draw_nebula(self, painter: QPainter, frame: _Frame) -> None:
        """Slow-drifting energy clouds inside the sphere."""
        blobs = (
            (frame.light, 0.34, 0.75, 0.6, 0.0, 54),
            (frame.deep, 0.42, 0.85, -0.45, 2.2, 110),
            (frame.base, 0.30, 0.65, 0.85, 4.1, 66),
        )
        painter.setPen(Qt.PenStyle.NoPen)
        for colour, orbit_frac, size_frac, speed, phase, alpha in blobs:
            angle = self._swirl * speed + phase
            bx = frame.cx + frame.sphere * orbit_frac * math.cos(angle)
            by = frame.cy + frame.sphere * orbit_frac * math.sin(angle) * 0.8
            blob_radius = frame.sphere * size_frac
            gradient = QRadialGradient(bx, by, blob_radius)
            gradient.setColorAt(0.0, _alpha(colour, alpha * (0.5 + 0.5 * frame.glow)))
            gradient.setColorAt(1.0, _alpha(colour, 0))
            painter.setBrush(gradient)
            painter.drawEllipse(QRectF(
                bx - blob_radius, by - blob_radius, 2 * blob_radius, 2 * blob_radius,
            ))

    def _draw_wireframe(self, painter: QPainter, frame: _Frame) -> None:
        """Faint latitude lines and a rotating meridian, globe-style."""
        painter.setBrush(Qt.BrushStyle.NoBrush)
        sphere = frame.sphere
        for offset, alpha in ((0.0, 30), (-0.45, 18), (0.45, 18)):
            lat_radius = sphere * math.sqrt(max(0.05, 1.0 - offset * offset))
            painter.setPen(QPen(_alpha(frame.pale, alpha * frame.glow),
                                1.0 * frame.width_scale))
            painter.drawEllipse(QRectF(
                frame.cx - lat_radius,
                frame.cy + offset * sphere - lat_radius * 0.32,
                2 * lat_radius, 2 * lat_radius * 0.32,
            ))
        # The meridian's squash oscillates, as if a wireframe globe
        # were turning inside the glass.
        meridian = abs(math.cos(self._swirl * 0.45))
        painter.setPen(QPen(_alpha(frame.pale, 26 * frame.glow),
                            1.0 * frame.width_scale))
        painter.drawEllipse(QRectF(
            frame.cx - sphere * meridian, frame.cy - sphere,
            2 * sphere * meridian, 2 * sphere,
        ))

    def _draw_swirl(self, painter: QPainter, frame: _Frame) -> None:
        """Energy arcs spiralling inside the sphere."""
        painter.setBrush(Qt.BrushStyle.NoBrush)
        arcs = (
            (0.34, 1.0, 0.0, 2.4, 0.085, 95),
            (0.52, -0.7, 1.9, 2.0, 0.065, 75),
            (0.70, 0.5, 3.8, 1.7, 0.050, 58),
        )
        for radius_frac, speed, phase, span, width_frac, alpha in arcs:
            start = self._swirl * speed + phase
            painter.setPen(QPen(
                _alpha(frame.light, alpha * (0.4 + 0.6 * frame.glow)),
                frame.sphere * width_frac,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            ))
            painter.drawPath(self._arc_path(
                frame, frame.sphere * radius_frac, 0.92, -0.25, start, span,
                steps=30,
            ))

    def _draw_core(self, painter: QPainter, frame: _Frame) -> None:
        """The glowing nucleus; reporting pulses it like a voice."""
        core_radius = frame.sphere * 0.34 * (
            1.0 + self._motion["core"] * frame.pulse
        )
        core = QRadialGradient(frame.cx, frame.cy, core_radius)
        core.setColorAt(0.0, _alpha(QColor(THEME.orb_highlight), 245))
        core.setColorAt(0.35, _alpha(frame.light, 205 * frame.glow + 40))
        core.setColorAt(0.70, _alpha(frame.base, 110 * frame.glow))
        core.setColorAt(1.0, _alpha(frame.base, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(core)
        painter.drawEllipse(QRectF(
            frame.cx - core_radius, frame.cy - core_radius,
            2 * core_radius, 2 * core_radius,
        ))
        dot = max(2.5, frame.sphere * 0.07 * (1.0 + 0.4 * self._motion["core"] * frame.pulse))
        painter.setBrush(_alpha(QColor(THEME.orb_highlight), 235))
        painter.drawEllipse(QRectF(frame.cx - dot, frame.cy - dot, 2 * dot, 2 * dot))

    def _draw_specular(self, painter: QPainter, frame: _Frame) -> None:
        """Glossy highlight, top-left, shimmering very slightly."""
        sphere = frame.sphere
        hx = frame.cx - sphere * 0.38
        hy = frame.cy - sphere * 0.46
        highlight_radius = sphere * 0.42
        shimmer = 0.9 + 0.1 * math.sin(self._time * 0.8)
        gradient = QRadialGradient(hx, hy, highlight_radius)
        gradient.setColorAt(
            0.0, _alpha(QColor(THEME.orb_highlight),
                        (105 + 75 * frame.glow) * shimmer),
        )
        gradient.setColorAt(1.0, _alpha(QColor(THEME.orb_highlight), 0))
        painter.save()
        painter.translate(hx, hy)
        painter.rotate(-32)
        painter.scale(1.0, 0.55)
        painter.translate(-hx, -hy)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawEllipse(QRectF(
            hx - highlight_radius, hy - highlight_radius,
            2 * highlight_radius, 2 * highlight_radius,
        ))
        painter.restore()
        # Tiny hot spot inside the highlight.
        dot = max(1.8, sphere * 0.045)
        painter.setBrush(_alpha(QColor(THEME.orb_highlight), 215))
        painter.drawEllipse(QRectF(
            frame.cx - sphere * 0.44 - dot, frame.cy - sphere * 0.52 - dot,
            2 * dot, 2 * dot,
        ))

    def _draw_sweep(self, painter: QPainter, frame: _Frame) -> None:
        """Executing: a bright comet sweep around the outer ring."""
        strength = self._motion["sweep"]
        if strength < 0.02:
            return
        radius = frame.radius * 0.925
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(_alpha(frame.base, 38 * strength),
                            2.0 * frame.width_scale))
        painter.drawEllipse(QRectF(
            frame.cx - radius, frame.cy - radius, 2 * radius, 2 * radius,
        ))
        segments = 22
        span = 2.1  # radians of fading trail behind the head
        for i in range(segments):
            frac = i / (segments - 1)  # 0 at the tail, 1 at the head
            start = self._sweep - (1.0 - frac) * span
            colour = _mix(frame.base, QColor(THEME.orb_highlight), frac * 0.6)
            painter.setPen(QPen(
                _alpha(colour, strength * frac ** 2 * 215),
                (1.0 + 2.6 * frac) * frame.width_scale,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            ))
            painter.drawPath(self._arc_path(
                frame, radius, 1.0, 0.0, start, span / segments + 0.02, steps=3,
            ))
        head = self._ellipse_point(frame.cx, frame.cy, radius, 1.0, 0.0, self._sweep)
        size = 4.2 * frame.width_scale
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_alpha(frame.base, 90 * strength))
        painter.drawEllipse(QRectF(head.x() - size * 2, head.y() - size * 2,
                                   size * 4, size * 4))
        painter.setBrush(_alpha(QColor(THEME.orb_highlight), 240 * strength))
        painter.drawEllipse(QRectF(head.x() - size / 2, head.y() - size / 2,
                                   size, size))
