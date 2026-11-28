"""Reachable, finite full-body activities for the second character.

Install after reactions. Activities share its motion queue, physical priority,
pause clocks, drag cancellation and natural ground approach.
"""

from types import SimpleNamespace
import random

from app.behavior_director import BehaviorDirector
from app.models import State
from app.pet_controller import PetController
from app.physics import limits
from app.simulation import Simulation


ACTIVITIES = {
    "activity_sit": ("Посидеть, обняв колени", (("girl.sit_edge", 5),)),
    "activity_phone": ("Посмотреть телефон", (("girl.phone", 6),)),
    "activity_draw": ("Порисовать", (("girl.draw", 7),)),
    "activity_read": ("Почитать", (("girl.read", 7),)),
    "activity_yawn": ("Зевнуть", (("girl.yawn", 2.4),)),
    "activity_dance": ("Радоваться и танцевать", (("girl.celebrate", 4.8),)),
    "activity_eat_snow": ("Попробовать снег", (
        ("girl.scoop_snow", 1.2), ("girl.eat_snow", 3.2),
    )),
    "activity_snowball": ("Слепить и бросить снежок", (
        ("girl.make_snowball", 2.4), ("girl.ready_throw_snowball", 1.2),
        ("girl.throw_snowball", 1.2), ("girl.celebrate", 1.6),
    )),
    "activity_snow_fall": ("Поиграть и упасть в снег", (
        ("girl.play_in_snow", 2.4), ("girl.pancake", 1.8),
    )),
}
SEATED = {"activity_sit", "activity_phone", "activity_draw", "activity_read",
          "activity_yawn", "activity_eat_snow", "activity_snowball"}
SNOW_ACTIVITIES = {"activity_eat_snow", "activity_snowball", "activity_snow_fall"}
PASSIVE_ACTIVITIES = (
    "activity_sit", "activity_phone", "activity_draw", "activity_read",
    "activity_yawn", "activity_dance",
)
SNOW_SEQUENCE = (
    ("girl.crouch", .4), ("girl.scoop_snow", 1.2), ("girl.eat_snow", 2.4),
    ("girl.make_snowball", 2.4), ("girl.ready_throw_snowball", 1.2),
    ("girl.throw_snowball", 1.2), ("girl.celebrate", 1.6),
    ("girl.play_in_snow", 2.4), ("girl.pancake", 1.8),
    ("girl.get_up", .65),
)


def _start_activity(sim, poses, *, seated=False, recover=False):
    """Queue authored poses without changing her current world position."""
    x, y = sim.girl.x, sim.girl.y
    previous = sim.state
    _, _, _, bottom = limits(sim.bounds, sim.geometry)
    segments = []

    def pose(name, seconds):
        # A once-only pose must have enough time to reach its final drawing.
        duration = max(seconds, sim.clip_duration(name, seconds))
        segments.append((x, bottom, name, 0, duration))

    if previous == State.SLEEP:
        pose("girl.wake_edge", .65)
    if y < bottom - .01:
        segments.append((x, bottom, "girl.fall_loop", 0, 0))
        pose("girl.get_up", .65)
    elif previous in (State.SIT, State.SLEEP, State.HIDE):
        pose("girl.get_up", .65)
    if seated:
        pose("girl.crouch", .4)
    for name, seconds in poses:
        pose(name, seconds)
    if seated or recover:
        pose("girl.get_up", .65)

    sim._interrupt()
    sim._set(State.WALK)
    # The preserved reaction hook consumes this structural motion contract.
    # Avoid depending on the startup hook's private module identity.
    sim.reaction.motion = SimpleNamespace(
        segments=segments, state=State.IDLE, duration=2, scene=None,
        direction=None, age=0,
    )
    sim.girl.animation = segments[0][2]


def install():
    """Install once after the shared physical reaction hook."""
    if getattr(Simulation, "_activities_installed", False):
        return
    if not getattr(Simulation, "_reactions_installed", False):
        raise RuntimeError("Install reactions before activities")
    original_command = Simulation.command
    original_snow = Simulation._update_snow
    original_menu = PetController.create_menu
    original_director = BehaviorDirector.update

    def command(self, name):
        name = str(name).lower()
        if name not in ACTIVITIES:
            return original_command(self, name)
        if self.config.character != "version2" or self.physical_busy:
            return False
        if name in SNOW_ACTIVITIES and not self.config.enable_snow:
            return False
        self.events.emit(name, self.elapsed)
        _start_activity(self, ACTIVITIES[name][1], seated=name in SEATED,
                        recover=name == "activity_snow_fall")
        return True

    def update_snow(self, dt):
        if self.config.character != "version2" or self.scene["stage"] == "start":
            return original_snow(self, dt)
        # Keep the original scene's continuous approach to its snow pile; only
        # after arrival replace the dormant/fallback poses with the real clips.
        _start_activity(self, SNOW_SEQUENCE)

    def create_menu(self, slot):
        menu = original_menu(self, slot)
        if self.config.for_slot(slot).character != "version2":
            return menu
        activities = menu.addMenu("Занятия")
        for name, (title, _) in ACTIVITIES.items():
            action = activities.addAction(title)
            action.triggered.connect(lambda checked=False, name=name: self.command(name, slot))
        activities.addSeparator()
        action = activities.addAction("Снежные игры")
        action.triggered.connect(lambda checked=False: self.command("snow", slot))
        separator = next((action for action in menu.actions() if action.isSeparator()), None)
        if separator:
            menu.insertMenu(separator, activities)
        return menu

    def direct(self, dt, simulation):
        if simulation.config.character == "version2" and simulation.physical_busy:
            return None
        choice = original_director(self, dt, simulation)
        if (simulation.config.character != "version2" or choice not in ("idle", "sit")
                or simulation.elapsed < getattr(self, "_activity_next_at", 0)):
            return choice
        if not hasattr(self, "_activity_rng"):
            # Clone, rather than consume, the seeded director's state. New
            # choices cannot perturb its existing guard/wall/cursor selection.
            self._activity_rng = random.Random()
            self._activity_rng.setstate(self.rng.getstate())
        rng = self._activity_rng
        if rng.random() >= .45:
            return choice
        last = getattr(self, "_last_activity", None)
        activities = [name for name in PASSIVE_ACTIVITIES if name != last]
        choice = rng.choice(activities)
        self._last_activity = choice
        self._activity_next_at = simulation.elapsed + rng.uniform(20, 40)
        return choice

    Simulation.command = command
    Simulation._update_snow = update_snow
    PetController.create_menu = create_menu
    BehaviorDirector.update = direct
    Simulation._activities_installed = True
