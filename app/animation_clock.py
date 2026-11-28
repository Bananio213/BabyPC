"""Accepted tick time owns animation progress; redraws only present it."""

from app.companion import Companion
from app.physics import bounded_dt
from app.profiles import active


def _running(pet):
    controller = pet.controller
    if (getattr(controller, "_closed", False) or controller.paused
            or not controller.visible):
        return False
    if hasattr(controller.config, "positions") and hasattr(controller.config, "character_profiles"):
        # The controller has already validated and loaded these profiles. Use
        # the same in-memory activation gate as physics/rendering; enabled()
        # rediscovers packages and stats every resource, several times a frame.
        return active(controller.config, pet.slot)
    enabled = getattr(controller.config, "enabled", None)
    return not callable(enabled) or enabled(pet.slot)


def install():
    """Install last, retaining the archive's frame events and pose ownership.

    Simulation time cannot be the animation clock: speech deliberately suspends
    ordinary physics while its own pose keeps playing. Instead each accepted
    companion tick contributes its bounded delta. Positive presentations consume
    that budget once; explicit zero-delta synchronization never advances time.
    """
    if getattr(Companion, "_animation_clock_installed", False):
        return
    original_tick, original_render = Companion.tick, Companion.render

    def tick(self, dt, cursor):
        if not _running(self):
            self._animation_tick_time = 0.0
            if getattr(self.controller, "_closed", False):
                return
            return original_tick(self, dt, cursor)
        accepted = bounded_dt(dt)
        result = original_tick(self, dt, cursor)
        if _running(self) and not self.simulation.paused:
            self._animation_tick_time = getattr(self, "_animation_tick_time", 0.0) + accepted
        else:
            self._animation_tick_time = 0.0
        return result

    def render(self, dt):
        elapsed = 0.0
        if not _running(self) or self.simulation.paused:
            self._animation_tick_time = 0.0
        elif bounded_dt(dt) > 0:
            elapsed = getattr(self, "_animation_tick_time", 0.0)
            # Clear before rendering, including any synchronous redraw callbacks.
            self._animation_tick_time = 0.0
        return original_render(self, elapsed)

    Companion.tick, Companion.render = tick, render
    Companion._animation_clock_installed = True

