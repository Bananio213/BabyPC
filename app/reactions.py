"""Physical/emotional reactions for the preserved archived desktop-pet runtime.

Installed as one startup hook. The archive's original physics, scene director,
Telegram queue, sprites and main entrypoint remain the owners of normal behavior.
"""

from collections import OrderedDict
from dataclasses import dataclass, replace
import math
import time

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap, QTransform
from PySide6.QtTextToSpeech import QTextToSpeech

from app.companion import Companion
from app.models import Actor, State
from app.pet_window import PetWindow
from app.physics import fall, limits
from app.simulation import Simulation
from app.speech_bubble import SpeechBubble

IMPACT_SECONDS = 0.9
HOLD_LINES = ("Эй! Отпусти меня!", "Руки убрал! Я злюсь!", "Ну хватит меня таскать!")
WALL_SLIDE_LINES = ("Я соскальзываю! Держаться!", "Ой-ой! Я сейчас упаду!")


@dataclass
class Motion:
    segments: list
    state: State
    duration: float | None
    scene: dict | None = None
    direction: int | None = None
    age: float = 0


@dataclass
class Reaction:
    hold_age: float = 0
    hold_bucket: int = -1
    wall_slide_bucket: int = -1
    angle: float = 0
    spin: float = 320
    impact_age: float = IMPACT_SECONDS
    impact_point: tuple = (0, 0)
    impact_power: float = 0
    complaint_age: float = 10
    text: str = ""
    serial: int = 0
    landed: bool = False
    last_cursor: tuple | None = None
    last_drag_time: float = 0
    last_motion: float = 0
    throw_velocity: tuple = (0, 0)
    motion: Motion | None = None

    def say(self, text):
        self.text, self.complaint_age = text, 0
        self.serial += 1

    def pickup(self, cursor):
        self.motion = None
        self.hold_age, self.hold_bucket = 0, -1
        self.angle, self.impact_age = 0, IMPACT_SECONDS
        self.text, self.complaint_age, self.landed = "", 10, False
        self.last_cursor, self.last_drag_time = tuple(cursor), time.perf_counter()
        self.last_motion, self.throw_velocity = 0, (0, 0)

    def drag(self, cursor):
        now = time.perf_counter()
        dt = now - self.last_drag_time
        dx, dy = cursor[0] - self.last_cursor[0], cursor[1] - self.last_cursor[1]
        if (dx or dy) and dt > 0:
            self.throw_velocity = (
                max(-6000, min(6000, dx / max(dt, 1 / 240))),
                max(-6000, min(6000, dy / max(dt, 1 / 240))),
            )
            self.last_motion = now
        self.last_cursor, self.last_drag_time = tuple(cursor), now

    def thrown(self, girl, text="Эй! Куда ты меня бросаешь?!"):
        direction = -1 if girl.vx < 0 else 1
        self.spin = direction * min(900, 320 + abs(girl.vx) * 0.7 + abs(girl.vy) * 0.4)
        self.angle = 0
        self.say(text)


def _cached(pet, key, build):
    cache = getattr(pet, "_reaction_cache", None)
    if cache is None:
        cache = pet._reaction_cache = OrderedDict()
    if key not in cache:
        cache[key] = build()
        while len(cache) > 128:
            cache.popitem(last=False)
    cache.move_to_end(key)
    return cache[key]


def tumble_pixmap(base, angle):
    """Rotate the complete body, expanding its canvas when required to fit."""
    # QRegion bounds excludes transparent margins; no raster deformation.
    from PySide6.QtGui import QRegion

    bounds = QRegion(base.mask()).boundingRect()
    body = base.copy(bounds).transformed(
        QTransform().rotate(angle), Qt.TransformationMode.SmoothTransformation
    )
    result = QPixmap(max(base.width(), body.width()), max(base.height(), body.height()))
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.drawPixmap(
        (result.width() - body.width()) // 2, result.height() - body.height(), body
    )
    painter.end()
    return result


def impact_pixmap(model, scale, phase, power):
    """A short expanding, rising, fading dust/snow burst, never a static prop."""
    width, height = round(200 * scale), round(85 * scale)
    pixmap = QPixmap(width, height)
    pixmap.fill(Qt.GlobalColor.transparent)
    progress = phase / 26
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    cold = model == "version2"
    strength = 0.75 + min(power, 900) / 1800
    for index in range(11):
        direction = (index - 5) / 5
        x = width / 2 + direction * (12 + 52 * progress) * scale * strength
        y = (
            height
            - (5 + (1 - abs(direction) * 0.45) * 28 * math.sin(progress * math.pi / 2))
            * scale
        )
        radius = (
            (3 + 8 * math.sin(progress * math.pi)) * scale * (1 - abs(direction) * 0.3)
        )
        alpha = round(210 * (1 - progress) ** 1.4)
        painter.setBrush(
            QColor(
                225 if cold else 211, 238 if cold else 195, 250 if cold else 170, alpha
            )
        )
        painter.drawEllipse(
            QRectF(x - radius, y - radius * 1.4, 2 * radius, 2 * radius * 1.2)
        )
    for index in range(10):
        direction = (index - 4.5) / 4.5
        x = width / 2 + direction * (14 + 65 * progress) * scale
        y = height - (9 + (1 - abs(direction) * 0.6) * 52 * progress) * scale
        painter.setBrush(
            QColor(
                248 if cold else 226,
                251 if cold else 214,
                255 if cold else 189,
                round(240 * (1 - progress)),
            )
        )
        size = max(1, round((2 if cold else 1.5) * scale))
        painter.drawEllipse(QRectF(x, y, size * 2, size * 2))
    painter.end()
    return pixmap


def broom_particles(model, scale, phase, facing):
    """Small drifting particles with transparent margins around the whole cloud."""
    pixmap = QPixmap(round(320 * scale), round(100 * scale))
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    for index in range(12):
        age = (phase / 30 + index / 12) % 1
        direction = -1 if index % 2 else 1
        x = 160 + facing * direction * (28 + age * 66)
        y = 88 - (7 + index % 3 * 4) - 42 * age
        radius = (1.4 + index % 3 * .6) * scale
        alpha = round(165 * (1 - age))
        painter.setBrush(QColor(230, 239, 249, alpha) if model == "version2"
                         else QColor(228, 214, 190, alpha))
        painter.drawEllipse(QRectF(x * scale - radius, y * scale - radius,
                                   radius * 2, radius * 2))
    painter.end()
    return pixmap


def _render_reaction(pet):
    sim, controller = pet.simulation, pet.controller
    reaction = sim.reaction
    girl = sim.girl
    key = id(girl)
    if key not in pet.windows or key not in pet.players:
        return
    player, window = pet.players[key], pet.windows[key]
    base = player.pixmap(scale=pet.config.scale, facing=girl.facing)
    sweeping = player.name.startswith("girl.broom_swing_")
    if sweeping and controller.visible and not controller.paused and girl.visible:
        if not hasattr(pet, "_broom_effect"):
            pet._broom_effect = PetWindow()
            pet._broom_effect.set_interactive(False)
        phase = int(sim.elapsed * 30) % 30
        pixmap = _cached(pet, ("broom-dust", pet.config.character, pet.config.scale, phase, girl.facing),
                         lambda: broom_particles(pet.config.character, pet.config.scale, phase, girl.facing))
        effect = pet._broom_effect
        effect.set_topmost(pet.config.always_on_top)
        effect.set_sprite(pixmap, Actor(kind="prop", x=girl.x, y=girl.y))
        effect.show()
    elif hasattr(pet, "_broom_effect"):
        pet._broom_effect.hide()
    # Liza's own fall cycle is already registered to its feet. The legacy
    # bottom-packed tumble would move it by the transparent lower margin.
    if sim.state == State.FALL and pet.config.character != 'liza':
        angle = round(reaction.angle / 12) * 12 % 360
        sprite = _cached(
            pet, ("tumble", base.cacheKey(), angle), lambda: tumble_pixmap(base, angle)
        )
        window.set_sprite(
            sprite, girl, debug=pet.config.debug_mode, state=sim.state.value,
            presentation_contact=(sprite.width() / 2, sprite.height()),
        )

    held = [bird.actor for bird in sim.pigeons if bird.mode == "held"]
    baked = "pigeon" in player.clip.embedded_props
    if held and baked:
        for bird in held:
            if id(bird) in pet.windows:
                pet.windows[id(bird)].hide()
        # One native bird is already nested in her real palms. Additional small
        # birds rest beside it on the same forearms, never introduce human hands.
        if len(held) > 1:
            count = min(3, len(held))

            def group():
                sprite = QPixmap(base)
                painter = QPainter(sprite)
                for index in range(count - 1):
                    bird = held[index + 1]
                    color = ("gray", "light", "white")[bird.variant % 3]
                    pixmap = pet.loader.frame(
                        f"pigeon.{color}.idle", index=0, scale=1, facing=bird.facing
                    )
                    from PySide6.QtGui import QRegion

                    pixmap = pixmap.copy(QRegion(pixmap.mask()).boundingRect())
                    pixmap = pixmap.scaledToHeight(
                        round(19 * pet.config.scale),
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    x = (114 if pet.config.character == "classic" else 100) + (
                        -13 if index == 0 else 13
                    )
                    y = 138 if pet.config.character == "classic" else 132
                    if girl.facing < 0:
                        x = 200 - x
                    painter.drawPixmap(
                        round(x * pet.config.scale - pixmap.width() / 2),
                        round(y * pet.config.scale) - pixmap.height(),
                        pixmap,
                    )
                painter.end()
                return sprite

            sprite = _cached(
                pet,
                (
                    "bird-group",
                    base.cacheKey(),
                    count,
                    tuple(b.variant for b in held[:3]),
                ),
                group,
            )
            window.set_sprite(
                sprite, girl, debug=pet.config.debug_mode, state=sim.state.value
            )

    if reaction.impact_age < IMPACT_SECONDS:
        if not hasattr(pet, "_reaction_effect"):
            pet._reaction_effect = PetWindow()
            pet._reaction_effect.set_interactive(False)
        effect = pet._reaction_effect
        effect.set_topmost(pet.config.always_on_top)
        phase = min(25, int(reaction.impact_age / IMPACT_SECONDS * 26))
        power = round(reaction.impact_power / 100) * 100
        pixmap = _cached(
            pet,
            ("impact", pet.config.character, pet.config.scale, phase, power),
            lambda: impact_pixmap(pet.config.character, pet.config.scale, phase, power),
        )
        actor = Actor(
            kind="prop", x=reaction.impact_point[0], y=reaction.impact_point[1]
        )
        effect.set_sprite(pixmap, actor)
        effect.setVisible(controller.visible and girl.visible)
    elif hasattr(pet, "_reaction_effect"):
        pet._reaction_effect.hide()

    message_priority = pet.config.character in ('version2', 'liza') and pet.speech.busy
    if message_priority and not getattr(pet, '_reaction_message_priority', False):
        voice = getattr(pet, '_reaction_voice', None)
        if voice is not None:
            voice.stop()
    pet._reaction_message_priority = message_priority
    show = bool(
        reaction.text
        and reaction.complaint_age < 2.4
        and controller.visible
        and not controller.paused
        and girl.visible
        and not message_priority
    )
    if show:
        if not hasattr(pet, "_reaction_bubble"):
            pet._reaction_bubble = SpeechBubble()
            pet._reaction_serial = -1
        bubble = pet._reaction_bubble
        bubble.set_topmost(pet.config.always_on_top)
        if pet._reaction_serial != reaction.serial:
            bubble.set_message(reaction.text, "Девочка")
            pet._reaction_serial = reaction.serial
            if (
                pet.config.speech_enabled
                and not pet.config.mute
                and not controller.paused
            ):
                if not hasattr(pet, "_reaction_voice"):
                    pet._reaction_voice = QTextToSpeech(controller)
                    voices = pet._reaction_voice.availableVoices()
                    voice = next(
                        (v for v in voices if v.name() == pet.config.speech_voice), None
                    )
                    voice = voice or next(
                        (v for v in voices if v.locale().name().startswith("ru")), None
                    )
                    if voice:
                        pet._reaction_voice.setLocale(voice.locale())
                        pet._reaction_voice.setVoice(voice)
                pet._reaction_voice.setVolume(pet.config.speech_volume)
                pet._reaction_voice.setRate(pet.config.speech_rate)
                pet._reaction_voice.say(reaction.text)
        bounds = controller.screen_bounds()
        x = min(
            bounds.right - bubble.width(), max(bounds.left, girl.x - bubble.width() / 2)
        )
        y = girl.y - window.height() - bubble.height() - 6
        bubble.tail_up = y < bounds.top
        if bubble.tail_up:
            y = girl.y + 6
        y = min(bounds.bottom - bubble.height(), max(bounds.top, y))
        bubble.move(round(x), round(y))
        bubble.setVisible(True)
    elif hasattr(pet, "_reaction_bubble"):
        pet._reaction_bubble.hide()


def install():
    """Install exactly once, for source QA and for the executable startup hook."""
    if getattr(Simulation, "_reactions_installed", False):
        return
    original_init, original_pickup = Simulation.__init__, Simulation.begin_drag
    original_drag = Simulation.drag_to
    original_release, original_state = Simulation.end_drag, Simulation._update_state
    original_render, original_close = Companion.render, Companion.close
    original_tick = Companion.tick
    original_command, original_step = Simulation.command, Simulation._step
    original_set = Simulation._set
    original_busy = Simulation.physical_busy.fget
    original_sprite = PetWindow.set_sprite
    rendering = []

    def set_sprite(self, pixmap, actor, *args, **kwargs):
        # A later pose owner can keep the archived animation/speech updates
        # while suppressing this window's intermediate native presentation.
        if getattr(self, '_sprite_write_suspended', False):
            return
        # The archived window positions sprites by their bottom centre. Convert
        # the presentation coordinates before its one native move, rather than
        # moving the window back after Windows has already seen the wrong pose.
        contact = kwargs.pop('presentation_contact', None)
        if contact is not None and not pixmap.isNull():
            actor = replace(actor, x=round(actor.x - contact[0]) + pixmap.width() // 2,
                            y=round(actor.y - contact[1]) + pixmap.height())
        elif rendering and not pixmap.isNull():
            pet = rendering[-1]
            key = next((identity for identity, window in pet.windows.items() if window is self), None)
            if key in pet.players:
                player = pet.players[key]
                canvas, anchor = player.clip.canvas, player.clip.anchor
                geometry = getattr(pet.loader, 'presentation_geometry', None)
                if geometry is not None:
                    canvas, anchor = geometry(player.name, player.index)
                anchor_x, anchor_y = anchor
                if actor.facing < 0:
                    anchor_x = canvas[0] - anchor_x
                anchor_x *= pixmap.width() / canvas[0]
                anchor_y *= pixmap.height() / canvas[1]
                actor = replace(
                    actor,
                    x=round(actor.x - anchor_x) + pixmap.width() // 2,
                    y=round(actor.y - anchor_y) + pixmap.height(),
                )
        return original_sprite(self, pixmap, actor, *args, **kwargs)

    def start_motion(sim, segments, state, duration, scene=None, direction=None):
        sim.reaction.motion = Motion(segments, state, duration, scene, direction)
        sim.scene = None
        original_set(sim, State.WALK)
        sim.girl.animation = segments[0][2]

    def command(self, name):
        name = str(name).lower()
        if name == "reset":
            self.reaction.motion = None
        position = self.girl.x, self.girl.y
        previous_state = self.state
        result = original_command(self, name)
        if not result or name in ("pause", "reset"):
            return result
        target_x, target_y = self.girl.x, self.girl.y
        state, duration, scene = self.state, self.machine.duration, self.scene
        self.girl.x, self.girl.y = position
        left, right, top, bottom = limits(self.bounds, self.geometry)
        speed = max(1, self.config.pet_speed)
        segments = []
        if previous_state == State.SLEEP:
            segments.append((position[0], position[1], "girl.wake_edge", 0,
                             self.clip_duration("girl.wake_edge", .65)))
        if previous_state in (State.SIT, State.SLEEP, State.HIDE):
            segments.append((position[0], position[1], "girl.get_up", 0,
                             self.clip_duration("girl.get_up", .65)))
        if position[1] < bottom - 0.01 and target_y >= bottom:
            segments.extend([(position[0], bottom, "girl.fall_loop", 0, 0),
                             (position[0], bottom, "girl.get_up", 0, self.clip_duration("girl.get_up", .65))])
        if state in (State.CLING_LEFT, State.CLING_RIGHT, State.HANG, State.PEEK):
            direction = (-1 if state == State.CLING_LEFT else 1 if state == State.CLING_RIGHT
                         else -1 if position[0] - left <= right - position[0] else 1)
            wall = left if direction < 0 else right
            if state in (State.HANG, State.PEEK):
                target_y = top
                if state == State.PEEK:
                    target_x = wall
            # Reach the wall along the floor, then climb it. Hanging can
            # continue hand-over-hand along the top to the original X.
            if position[1] < bottom - .01:
                segments.extend([(position[0], bottom, "girl.fall_loop", 0, 0),
                                 (position[0], bottom, "girl.get_up", 0, self.clip_duration("girl.get_up", .65))])
            segments.append((wall, bottom, "girl.run_loop", speed * 1.8, 0))
            segments.append((wall, target_y, "girl.climb_wall", speed, 0))
            if abs(target_x - wall) > .01:
                segments.append((target_x, target_y, "girl.climb_wall", speed, 0))
            start_motion(self, segments, state, duration, scene, direction)
        else:
            if state in (State.SIT, State.SLEEP, State.HIDE):
                segments.append((position[0], bottom, "girl.crouch", 0, .3))
            if segments:
                start_motion(self, segments, state, duration, scene)
        return result

    def advance_motion(sim, dt):
        motion = sim.reaction.motion
        target_x, target_y, animation, speed, hold = motion.segments[0]
        girl = sim.girl
        girl.animation = animation
        motion.age += dt
        arrived = False
        if animation == "girl.fall_loop":
            impact = fall(girl, dt, sim.config.gravity, sim.bounds, sim.geometry)
            arrived = impact is not None
            if arrived:
                reaction = sim.reaction
                reaction.impact_age = 0
                reaction.impact_point = girl.x, girl.y
                reaction.impact_power = impact
                reaction.say("Ой! Надо сначала встать на ноги.")
        elif speed:
            dx, dy = target_x - girl.x, target_y - girl.y
            distance = math.hypot(dx, dy)
            step = min(distance, speed * dt)
            if distance:
                girl.x += dx / distance * step
                girl.y += dy / distance * step
            if animation == "girl.run_loop" and dx:
                girl.facing = -1 if dx < 0 else 1
            elif motion.direction:
                girl.facing = motion.direction
            arrived = distance <= speed * dt + 1e-8
        else:
            arrived = motion.age >= hold
        if arrived:
            motion.segments.pop(0)
            motion.age = 0
            if motion.segments:
                girl.animation = motion.segments[0][2]
            else:
                sim.reaction.motion = None
                sim.scene = motion.scene
                original_set(sim, motion.state, motion.duration)
                if motion.direction:
                    girl.facing = motion.direction
                    sim._walk_direction = motion.direction

    def step(self, dt):
        if self.reaction.motion:
            self.elapsed += dt
            for actor in self.actors:
                actor.age += dt
            self.reaction.complaint_age += dt
            self.reaction.impact_age = min(IMPACT_SECONDS, self.reaction.impact_age + dt)
            self._update_pigeons(dt)
            advance_motion(self, dt)
            self._follow_broom()
            return
        left, right, _, bottom = limits(self.bounds, self.geometry)
        scene = self.scene
        pursuit_direction = scene.get("direction", 0) if scene else 0
        pursuit_wall = left if pursuit_direction < 0 else right
        pursuit_hit = (scene and scene.get("name") in ("chase", "guards")
                       and scene["age"] < scene["duration"]
                       and 0 <= (pursuit_wall - self.girl.x) * pursuit_direction
                       <= max(3, self.config.pet_speed * 1.65 * dt))
        if pursuit_hit:
            self.girl.x = pursuit_wall
            scene["direction"] = -pursuit_direction
            direction = pursuit_direction
        else:
            direction = self.girl.facing
        previous = self.state
        had_turn = self._turn is not None
        if not pursuit_hit:
            original_step(self, dt)
        if (previous == State.RUN and not had_turn and self._turn) or pursuit_hit:
            direction = -1 if self.girl.x <= left + .01 else 1
            self.girl.facing = direction
            self.reaction.say("Ай! Ну всё, стена, получай!")
            scene = self.scene
            target_state = self.state if scene else State.WALK
            wall = left if direction < 0 else right
            start_motion(self, [
                (wall, bottom, "girl.wall_hit", 0, .5),
                (wall, bottom, "girl.wall_punch", 0, 1.84),
            ], target_state, 2 if not scene else self.machine.duration, scene, -direction)
            # Keep her facing the wall until the outburst has finished.
            self.girl.facing = direction
        elif previous in (State.SIT, State.WAKE, State.HIDE) and self.state == State.IDLE:
            start_motion(self, [(self.girl.x, self.girl.y, "girl.get_up", 0,
                                 self.clip_duration("girl.get_up", .65))], State.IDLE, 2)

    def physical_busy(self):
        return bool(self.reaction.motion) or original_busy(self)

    def initialize(self, *args, **kwargs):
        self.reaction = Reaction()
        original_init(self, *args, **kwargs)

    def pickup(self, cursor):
        self.reaction.pickup(cursor)
        original_pickup(self, cursor)

    def drag(self, cursor):
        if self.state == State.DRAGGED:
            self.reaction.drag(cursor)
        original_drag(self, cursor)

    def release(self):
        held = self.state == State.DRAGGED
        if (
            held
            and self.reaction.last_motion
            and time.perf_counter() - self.reaction.last_motion < 0.09
        ):
            self.cursor.velocity = self.reaction.throw_velocity
        original_release(self)
        if held and self.state == State.FALL:
            self.reaction.thrown(self.girl)

    def update_state(self, dt):
        reaction = self.reaction
        previous, vy = self.state, self.girl.vy
        reaction.complaint_age += dt
        reaction.impact_age = min(IMPACT_SECONDS, reaction.impact_age + dt)
        original_state(self, dt)
        on_wall = self.state in (State.CLING_LEFT, State.CLING_RIGHT)
        if on_wall and self.girl.animation == "girl.slide_down":
            self.girl.facing = -1 if self.state == State.CLING_LEFT else 1
            bucket = int(max(0, self.machine.elapsed - 1.5) / 1.4)
            if bucket != reaction.wall_slide_bucket:
                reaction.wall_slide_bucket = bucket
                reaction.say(WALL_SLIDE_LINES[bucket % len(WALL_SLIDE_LINES)])
        else:
            reaction.wall_slide_bucket = -1
        if self.state == State.DRAGGED:
            reaction.hold_age += dt
            bucket = int(max(0, reaction.hold_age - 0.25) / 2.8)
            if reaction.hold_age >= 0.25 and bucket > reaction.hold_bucket:
                reaction.hold_bucket = bucket
                reaction.say(HOLD_LINES[bucket % len(HOLD_LINES)])
        elif self.state == State.FALL:
            if previous != State.FALL:
                if previous in (State.CLING_LEFT, State.CLING_RIGHT):
                    reaction.thrown(self.girl, "А-а! Я не удержалась!")
                else:
                    reaction.thrown(self.girl)
            reaction.angle += reaction.spin * dt
        if previous == State.FALL and self.state != State.FALL:
            reaction.impact_age = 0
            reaction.impact_point = (self.girl.x, self.girl.y)
            reaction.impact_power = abs(vy) + self.config.gravity * dt
            reaction.landed = True
            reaction.say("Ай! Ну ты и бросаешься!")
        if reaction.landed and self.state == State.DIZZY:
            self.girl.animation = "girl.angry"
        if reaction.landed and previous == State.SIT and self.state == State.IDLE:
            self._set(State.ANGRY, 1.4)
        if self.state == State.IDLE:
            reaction.landed = False

    def tick(self, dt, cursor):
        if self.controller.paused or not self.controller.visible:
            self.speech.suspend(True)
            if hasattr(self, "_reaction_voice"):
                self._reaction_voice.stop()
            return
        original_tick(self, dt, cursor)
        if hasattr(self, "_reaction_voice") and (
            self.config.mute or not self.config.speech_enabled
        ):
            self._reaction_voice.stop()
        reaction = self.simulation.reaction
        reacting = self.simulation.physical_busy or (
            reaction.landed and self.simulation.state == State.ANGRY
        )
        # Physical ownership keeps the event/seat pose and its simulation
        # running; it must not also silence Nastya's independent message queue.
        self.speech.suspend(
            (reacting and self.config.character not in ('version2', 'liza'))
            or self.controller.paused or not self.controller.visible
        )
        if (self.controller.paused or not self.controller.visible) and hasattr(
            self, "_reaction_voice"
        ):
            self._reaction_voice.stop()

    def render(self, dt):
        if self.controller.paused or not self.controller.visible:
            dt = 0
        primary = self.windows.get(id(self.simulation.girl))
        tumbling = (self.simulation.state == State.FALL and primary is not None
                    and self.config.character != 'liza')
        previous = getattr(primary, '_sprite_write_suspended', False) if tumbling else False
        rendering.append(self)
        try:
            if tumbling:
                primary._sprite_write_suspended = True
            try:
                # Advance the archived renderer without committing its upright
                # pose before the final rotated frame. Preserve an outer pose
                # owner's suspension when restoring this nested scope.
                original_render(self, dt)
            finally:
                if tumbling:
                    primary._sprite_write_suspended = previous
            _render_reaction(self)
        finally:
            rendering.pop()

    def close(self):
        for name in ("_reaction_bubble", "_reaction_effect", "_broom_effect"):
            window = getattr(self, name, None)
            if window is not None:
                window.close()
                window.deleteLater()
        voice = getattr(self, "_reaction_voice", None)
        if voice is not None:
            voice.stop()
            voice.deleteLater()
        getattr(self, "_reaction_cache", {}).clear()
        original_close(self)

    Simulation.__init__, Simulation.begin_drag = initialize, pickup
    Simulation.command, Simulation._step = command, step
    Simulation.physical_busy = property(physical_busy)
    Simulation.drag_to = drag
    Simulation.end_drag, Simulation._update_state = release, update_state
    Companion.tick, Companion.render, Companion.close = tick, render, close
    PetWindow.set_sprite = set_sprite
    Simulation._reactions_installed = True


if __name__ == "__main__":
    install()
