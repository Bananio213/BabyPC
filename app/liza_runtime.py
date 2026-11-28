"""Liza's own activities and reactions over the common physical simulation."""

from dataclasses import dataclass
import json
from pathlib import Path
import logging

from app.behavior_director import BehaviorDirector
from app.characters import CharacterLoader
from app.companion import Companion
from app.models import State
from app.pet_controller import PetController
from app.simulation import Simulation
from app.pet_window import PetWindow


SAFE_ACTIVITIES = (
    "activity_sit", "activity_phone", "activity_draw", "activity_read",
    "activity_yawn", "activity_dance",
)
EMOTION_COUNT = 49
NATIVE_COMMANDS = frozenset({
    "blink", "sleep", "wake", "wave", "greet", "drink", "cry", "angry",
    "call", "peek", "hide", "hang", "cling_left", "cling_right",
})
EMOTIONS = ("happy", "shy", "cry", "angry", "sleepy", "surprise", "question",
            "exclamation_reaction", "love", "sing", "eat", "drink", "tired")
DIRECTOR_ACTIONS = (
    "liza_turn", "liza_hands", "liza_hop", "liza_sit", "liza_look_user",
    "liza_walk", "liza_run", "blink", "sleep", "drink", "hang",
    "cling_left", "cling_right", "peek", "liza_happy", "liza_shy",
    *SAFE_ACTIVITIES, "liza_talk",
)
REACTION_EVENTS = {
    "Эй! Отпусти меня!": "hold", "Руки убрал! Я злюсь!": "hold",
    "Ну хватит меня таскать!": "hold",
    "Я соскальзываю! Держаться!": "slip", "Ой-ой! Я сейчас упаду!": "slip",
    "А-а! Я не удержалась!": "slip", "Эй! Куда ты меня бросаешь?!": "throw",
    "Ай! Ну ты и бросаешься!": "land", "Ай! Ну всё, стена, получай!": "wall_hit",
    "Ой! Надо сначала встать на ноги.": "stand_first",
}
EXCLUDED_MENU_TITLES = frozenset({
    "Дать снег", "Создать голубя", "Создать сугроб", "Дать веник",
    "Запустить погоню", "Позвать охрану", "Камео босса",
})


@dataclass
class PoseSequence:
    segments: list
    facing: int
    age: float = 0.0


def _is_liza(simulation):
    return simulation.config.character == "liza"


def _load_dialogue(pet):
    """Read this model's small phrase pack only when its loader changes."""
    pet._liza_lines = {}
    pet._liza_line_indices = {}
    pet._liza_reaction_line = (-1, "")
    pet._liza_suppressed_line = -1
    if not _is_liza(pet.simulation):
        return
    try:
        manifest = Path(pet.loader.manifest_path).resolve()
        package = next(parent for parent in manifest.parents if (parent / "profile.json").is_file())
        profile = json.loads((package / "profile.json").read_text(encoding="utf-8"))
        relative = profile.get("dialogue", "dialogue.json")
        source = (package / relative).resolve()
        if not source.is_relative_to(package):
            raise ValueError("Dialogue escapes the character package")
        data = json.loads(source.read_text(encoding="utf-8"))
        lines = data["lines"]
        if (type(data.get("version")) is not int or data.get("version") != 1
                or data.get("speaker") != "Лиза"
                or not isinstance(lines, dict)
                or any(not isinstance(group, list) or not group or len(group) > 20
                       or any(not isinstance(line, str) or not line.strip() or len(line) > 160
                              for line in group) for group in lines.values())):
            raise ValueError("Invalid Liza dialogue pack")
        pet._liza_lines = lines
    except (OSError, ValueError, TypeError, KeyError, AttributeError, StopIteration):
        logging.warning("Liza dialogue pack is unavailable; Telegram routing is unchanged")


def _line(pet, event):
    lines = pet._liza_lines.get(event, ())
    if not lines:
        return ""
    index = pet._liza_line_indices.get(event, 0)
    pet._liza_line_indices[event] = index + 1
    return lines[index % len(lines)]


def _say_event(simulation, event):
    pet = getattr(simulation, "_screen_pet", None)
    if pet is None or pet.speech.busy:
        return
    text = _line(pet, event)
    if text:
        simulation.reaction.say(text)
        pet._liza_reaction_line = (simulation.reaction.serial, text)


def _talk(pet, event="talk"):
    from app.messages import IncomingMessage
    from app.profiles import active

    if (pet.controller.paused or not pet.controller.visible or pet.simulation.paused
            or not active(pet.controller.config, pet.slot) or pet.speech.busy):
        return False
    text = _line(pet, event)
    if not text:
        return False
    # Synthetic sender zero is local speech. Real Telegram peers remain intact.
    return bool(pet.speech.enqueue(IncomingMessage(0, text)))


def _reaction_line(pet):
    reaction = pet.simulation.reaction
    if pet.speech.busy:
        pet._liza_suppressed_line = reaction.serial
        return ""
    if reaction.serial == pet._liza_suppressed_line:
        return ""
    if pet._liza_reaction_line[0] != reaction.serial:
        event = REACTION_EVENTS.get(reaction.text)
        pet._liza_reaction_line = (reaction.serial, _line(pet, event) if event else "")
    return pet._liza_reaction_line[1]


def _side(facing):
    return "left" if facing < 0 else "right"


def _hand_contact(pet, pixmap=None):
    """Use the authored hand joint while the core owns a hanging actor."""
    sim = pet.simulation
    if sim.state not in (State.HANG, State.CAUGHT_CURSOR):
        return None
    player = pet.players.get(id(sim.girl))
    if player is None:
        return None
    loader = pet.loader
    contacts = getattr(loader, "_liza_hand_contacts", None)
    if contacts is None:
        contacts = json.loads(Path(loader.manifest_path).read_text(encoding="utf-8")).get(
            "interaction_contacts", {})
        loader._liza_hand_contacts = contacts
    name, seen = player.name, set()
    while name in loader.aliases and name not in seen:
        seen.add(name)
        name = loader.aliases[name]
    points = contacts.get(name)
    if not points:
        return None
    x, y = points[min(player.index, len(points) - 1)]
    canvas = player.clip.canvas
    width = pixmap.width() if pixmap is not None else max(1, round(canvas[0] * pet.config.scale))
    height = pixmap.height() if pixmap is not None else max(1, round(canvas[1] * pet.config.scale))
    if sim.girl.facing < 0:
        x = canvas[0] - x
    offset = sim.geometry.height * (.8 if sim.state == State.CAUGHT_CURSOR else 1)
    return x * width / canvas[0], y * height / canvas[1] + offset


def _restore_foot_contact(pet, contact):
    width = max(1, round(256 * pet.config.scale))
    pet.simulation.girl.x += width / 2 - contact[0]
    pet.simulation.girl.y += 232 * width / 256 - contact[1]


def _emotion(simulation, name):
    """A finite in-place expression never replaces a physical interaction."""
    clip = "girl." + name
    duration = max(2, simulation.clip_duration(clip, 2))
    simulation._liza_pose = PoseSequence([(clip, duration)], simulation.girl.facing)
    simulation.girl.animation = clip


def _start(simulation, action):
    facing = -1 if simulation.girl.facing < 0 else 1
    side = _side(facing)

    def pose(name, hold=0):
        clip = f"girl.{name}_{side}"
        return clip, max(hold, simulation.clip_duration(clip, .7))

    if action == "turn":
        facing = -facing
        side = _side(facing)
        segments = [pose("turn")]
    elif action == "sit":
        segments = [pose("sit", 10), pose("stand")]
    elif action in ("look_user", "look_user_left", "look_user_right"):
        # Select the head tilt once. Its direction belongs to the viewer's
        # screen, independently of the character's original facing.
        tilt = (simulation.director.rng.choice(("left", "right"))
                if action == "look_user" else action.removeprefix("look_user_"))
        names = ((f"girl.face_user_{side}", .48),
                 (f"girl.user_tilt_{tilt}", 1.992),
                 (f"girl.return_user_{side}", .48))
        segments = [(name, simulation.clip_duration(name, fallback))
                    for name, fallback in names]
    else:
        segments = [pose(action)]
    simulation._liza_pose = PoseSequence(segments, facing)
    simulation.girl.animation = segments[0][0]


def _present(simulation, elapsed):
    # Keep the engine's movement, route and collision decisions. Only replace
    # its generic body name with this package's already directional artwork.
    movement = {"girl.walk_loop": "walk", "girl.run_loop": "run"}
    if simulation.girl.animation in movement:
        action = movement[simulation.girl.animation]
        simulation.girl.animation = f"girl.{action}_{_side(simulation.girl.facing)}"
    if simulation.state == State.DRAGGED:
        simulation.girl.animation = ("girl.drag_surprise" if simulation.reaction.hold_age < .35
                                     else "girl.dragged_by_cursor")
    # Surface/monitor motion, dragging, falling and incoming speech retain their
    # existing ownership. These authored idle gestures never own world position.
    if (simulation.state != State.IDLE or simulation.physical_busy
            or simulation.scene is not None):
        simulation._liza_pose = None
        return
    sequence = getattr(simulation, "_liza_pose", None)
    if sequence is not None:
        sequence.age += elapsed
        while sequence.segments and sequence.age >= sequence.segments[0][1]:
            sequence.age -= sequence.segments.pop(0)[1]
        if sequence.segments:
            simulation.girl.animation = sequence.segments[0][0]
            return
        simulation.girl.facing = sequence.facing
        simulation._liza_pose = None
    simulation.girl.animation = f"girl.idle_{_side(simulation.girl.facing)}"


def install():
    """Install after common simulation hooks and before the presentation clock."""
    from app.liza_presentation import install as install_presentation, prepare_sprite

    install_presentation()
    if getattr(Simulation, "_liza_runtime_installed", False):
        return
    original_director = BehaviorDirector.update
    original_command = Simulation.command
    original_update = Simulation.update
    original_pickup = Simulation.begin_drag
    original_init_pet = Companion.__init__
    original_apply = Companion.apply_config
    original_pet_command = Companion.command
    original_greet = Companion.greet
    original_receive = PetController.receive_telegram_message
    original_preview = PetController.preview_speech
    original_frame = CharacterLoader.frame
    original_render = Companion.render
    original_menu = PetController.create_menu
    original_sprite = PetWindow.set_sprite
    rendering = []

    def direct(self, dt, simulation):
        if not _is_liza(simulation):
            return original_director(self, dt, simulation)
        self.remaining -= dt
        if (self.remaining > 0 or simulation.state != State.IDLE
                or simulation.physical_busy or simulation.scene is not None
                or getattr(getattr(simulation, "_screen_pet", None), "_screen_pending_command", None)
                or getattr(simulation, "_liza_pose", None) is not None):
            return None
        self.remaining = self.rng.uniform(8, 14)
        # A positive list also excludes broom, which has no feature flag in the
        # archived chooser. Cursor catching is distinct from the NPC chase.
        choices = DIRECTOR_ACTIONS
        if simulation.cursor.position is not None and simulation.config.cursor_sensitivity:
            choices += ("call",)
        return self.rng.choice(choices)

    def command(self, name):
        if not _is_liza(self):
            return original_command(self, name)
        name = str(name).lower()
        if name in ("pause", "reset", "idle"):
            if name != "pause":
                self._liza_pose = None
            return original_command(self, name)
        if self.paused:
            return False
        if name == "liza_talk":
            pet = getattr(self, "_screen_pet", None)
            return pet is not None and _talk(pet, "idle")
        if name in SAFE_ACTIVITIES:
            if self.physical_busy:
                return False
            from app.activities import ACTIVITIES, SEATED, _start_activity

            self._liza_pose = None
            self.events.emit(name, self.elapsed)
            _start_activity(self, ACTIVITIES[name][1], seated=name in SEATED)
            _say_event(self, name.removeprefix("activity_"))
            return True
        if name in NATIVE_COMMANDS:
            if self.physical_busy:
                return False
            self._liza_pose = None
            accepted = original_command(self, name)
            if accepted and name in ("sleep", "wake", "call", "peek", "greet", "wave"):
                _say_event(self, "greet" if name == "wave" else name)
            return accepted
        expression = name.removeprefix("liza_") if name.startswith("liza_") else ""
        numeric = (expression.startswith("emotion_") and len(expression) == 10
                   and expression[8:].isascii() and expression[8:].isdigit()
                   and 0 <= int(expression[8:]) < EMOTION_COUNT)
        if name == "pet" or expression in EMOTIONS or numeric:
            if (self.state != State.IDLE or self.physical_busy or self.scene is not None
                    or name != "pet" and getattr(self, "_liza_pose", None) is not None):
                return False
            self.events.emit(name, self.elapsed)
            _emotion(self, "love" if name == "pet" else expression)
            if name == "pet":
                _say_event(self, "pet")
            return True
        movement = name.removeprefix("liza_")
        kind, _, direction = movement.partition("_")
        if kind in ("walk", "run") and direction in ("", "left", "right"):
            if (self.paused or self.state != State.IDLE or self.physical_busy
                    or self.scene is not None or getattr(self, "_liza_pose", None) is not None):
                return False
            # The archived command chooses randomly and owns its finite state
            # duration. Choose facing once here, rather than on each update.
            facing = (-1 if direction == "left" else 1 if direction == "right"
                      else -1 if self.girl.facing < 0 else 1)
            result = original_command(self, kind)
            if result:
                self._walk_direction = self.girl.facing = facing
                self.girl.animation = f"girl.{kind}_{_side(facing)}"
            return result
        actions = {
            "liza_turn": "turn", "liza_hands": "hands", "liza_hop": "hop",
            "liza_sit": "sit", "sit": "sit", "happy_jump": "hop",
            "liza_look_user": "look_user",
            "liza_look_user_left": "look_user_left",
            "liza_look_user_right": "look_user_right",
        }
        action = actions.get(name)
        if (action is None or self.paused or self.state != State.IDLE
                or self.physical_busy or self.scene is not None
                or getattr(self, "_liza_pose", None) is not None):
            return False
        _start(self, action)
        return True

    def update(self, dt, cursor=None):
        before = self.elapsed
        pet = getattr(self, "_screen_pet", None)
        contact = _hand_contact(pet) if _is_liza(self) and pet is not None else None
        result = original_update(self, dt, cursor)
        if _is_liza(self):
            if contact is not None and self.state not in (State.HANG, State.CAUGHT_CURSOR):
                # Keep the visible origin when feet regain physics ownership.
                # Otherwise changing from a hand anchor makes release jump.
                _restore_foot_contact(pet, contact)
            _present(self, max(0, self.elapsed - before))
        return result

    def set_sprite(self, pixmap, actor, *args, **kwargs):
        if rendering:
            pet = rendering[-1]
            if self is pet.windows.get(id(pet.simulation.girl)):
                contact = _hand_contact(pet, pixmap)
                if contact is not None:
                    kwargs["presentation_contact"] = contact
        return original_sprite(self, pixmap, actor, *args, **kwargs)

    def pickup(self, cursor):
        if _is_liza(self):
            pet = getattr(self, "_screen_pet", None)
            contact = _hand_contact(pet) if pet is not None else None
            if contact is not None:
                _restore_foot_contact(pet, contact)
            self._liza_pose = None
        result = original_pickup(self, cursor)
        if _is_liza(self):
            self.girl.animation = "girl.drag_surprise"
        return result

    def frame(self, name, index=0, scale=1, facing=1):
        # The package already contains authored left/right drawings. Applying
        # the engine's normal mirror again would reverse the requested turn.
        directional = ("idle", "hands", "hop", "sit", "stand", "turn", "walk", "run",
                       "face_user", "return_user", "user_tilt")
        if (self.character == "liza" and name in {
                f"girl.{action}_{side}" for action in directional for side in ("left", "right")}):
            facing = 1
        sprite = original_frame(self, name, index, scale, facing)
        return prepare_sprite(self, sprite) if self.character == "liza" else sprite

    def render(self, dt):
        if not _is_liza(self.simulation):
            return original_render(self, dt)
        player = getattr(self, "_body_player", None)
        animation = self.simulation.girl.animation
        if player is not None and player.name != animation:
            # The archive queues background changes until its current idle
            # loop ends. A short turn would otherwise expire unseen while the
            # previous four-second idle keeps playing.
            self._restart_body = True
        # Keep Liza's own wording; the shared reaction presenter owns voice,
        # message priority and bubble placement. Foreign impact art stays off.
        reaction = self.simulation.reaction
        text, impact = reaction.text, reaction.impact_age
        reaction.text, reaction.impact_age = _reaction_line(self), max(impact, 1.0)
        rendering.append(self)
        try:
            result = original_render(self, dt)
            bubble = getattr(self, "_reaction_bubble", None)
            if bubble is not None and bubble.sender_name != "Лиза":
                bubble.sender_name = "Лиза"
                bubble.update()
            current = self.speech.current
            if current is not None and current.sender_id == 0 and not current.is_sticker:
                if self.speech.bubble.sender_name != "Лиза":
                    self.speech.bubble.sender_name = "Лиза"
                    self.speech.bubble.update()
            return result
        finally:
            rendering.pop()
            reaction.text, reaction.impact_age = text, impact

    def initialize_pet(self, *args, **kwargs):
        original_init_pet(self, *args, **kwargs)
        _load_dialogue(self)

    def apply_config(self, *args, **kwargs):
        loader = self.loader
        result = original_apply(self, *args, **kwargs)
        if self.loader is not loader:
            _load_dialogue(self)
        return result

    def pet_command(self, name):
        if _is_liza(self.simulation) and str(name).lower() == "liza_talk":
            return _talk(self)
        return original_pet_command(self, name)

    def greet(self):
        if not _is_liza(self.simulation):
            return original_greet(self)
        if _talk(self, "greet"):
            self.greeting_index += 1
            self.controller.render(0)

    def receive(self, message, slot=0):
        from app.profiles import active

        pet = self.companions.get(slot)
        if pet is not None and _is_liza(pet.simulation) and active(self.config, slot):
            config = pet.config
            current = pet.speech.current
            if (config.telegram_enabled and message.sender_id == config.telegram_sender_id
                    and message.has_content
                    and not (message.message_id and
                             (message.sender_id, message.message_id) in pet.speech._seen)):
                # Suspend puts an interrupted local phrase back at the head of
                # the queue. Drop that stale phrase too, including while hidden.
                queued = [item for item in pet.speech._queue if item.sender_id != 0]
                pet.speech._queue.clear()
                pet.speech._queue.extend(queued)
                # Stop only local speech, preserving Telegram deduplication and
                # queued real messages. Incoming content always has priority.
                if current is not None and current.sender_id == 0:
                    pet.speech._reset_current()
        return original_receive(self, message, slot)

    def preview(self, slot=0):
        pet = self.companions.get(slot)
        if pet is not None and _is_liza(pet.simulation):
            _talk(pet, "greet")
            return self.render(0)
        return original_preview(self, slot)

    def create_menu(self, slot=0):
        menu = original_menu(self, slot)
        if self.config.for_slot(slot).character != "liza":
            return menu
        # These titles belong to the fixed archived scene commands. Match
        # identities rather than positions: other hooks may insert submenus.
        for action in menu.actions():
            if action.text() in EXCLUDED_MENU_TITLES:
                menu.removeAction(action)
        activities = menu.addMenu("Действия Лизы")
        from app.activities import ACTIVITIES

        choices = [(name, ACTIVITIES[name][0]) for name in SAFE_ACTIVITIES]
        choices.insert(0, ("liza_talk", "Поговорить"))
        choices += [("liza_look_user", "Посмотреть на пользователя"),
                    ("liza_walk", "Ходить"), ("liza_run", "Бегать"),
                    ("hang", "Повисеть на верхнем краю"),
                    ("cling_left", "Залезть на левый край"),
                    ("cling_right", "Залезть на правый край")]
        for command_name, title in choices:
            action = activities.addAction(title)
            action.setData(command_name)
            action.triggered.connect(
                lambda checked=False, name=command_name: self.command(name, slot))
        expressions = activities.addMenu("Эмоции")
        for index in range(EMOTION_COUNT):
            name = f"liza_emotion_{index:02}"
            action = expressions.addAction(f"Эмоция {index + 1}")
            action.setData(name)
            action.triggered.connect(lambda checked=False, name=name: self.command(name, slot))
        first_separator = next((a for a in menu.actions() if a.isSeparator()), None)
        if first_separator is not None:
            menu.insertMenu(first_separator, activities)
        return menu

    BehaviorDirector.update = direct
    Simulation.command = command
    Simulation.update = update
    Simulation.begin_drag = pickup
    Companion.__init__ = initialize_pet
    Companion.apply_config = apply_config
    Companion.command = pet_command
    Companion.greet = greet
    PetController.receive_telegram_message = receive
    PetController.preview_speech = preview
    CharacterLoader.frame = frame
    Companion.render = render
    PetController.create_menu = create_menu
    PetWindow.set_sprite = set_sprite
    Simulation._liza_runtime_installed = True
