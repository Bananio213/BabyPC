"""Visual borders share the same validated manual-placement lifecycle as UIA."""
import pytest

from test_screen_manual_drop import hold_over
from test_screen_runtime import Provider, box, scene as scene, step
from test_mouse_hold import State


class BorderProvider(Provider):
    def __init__(self, records):
        super().__init__(records)
        self.border = None
        self.calls = []
        self.exclusions = ()
        self.released = []

    def set_visual_exclusions(self, rects):
        self.exclusions = rects

    def visual_target(self, point, monitors, *, exclude_rects=(), snap=24):
        self.calls.append(point)
        self.exclusions = exclude_rects
        self.border = box('visual:panel', (260, 280, 550, 281), kind='visual_edge',
                          owner='owner', owner_rect=(0, 0, 800, 600))
        return self.border

    def poll(self, monitors):
        return tuple(self.records) + ((self.border,) if self.border is not None else ())

    def release_visual(self, identity):
        self.released.append(identity)
        if self.border is not None and self.border['id'] == identity:
            self.border = None


def borders(scene):
    runtime, controller, records, _, _ = scene
    records[:] = [dict(box('owner', (0, 0, 800, 600)), support=False)]
    provider = BorderProvider(records)
    controller._screen_provider = provider
    runtime.refresh(controller)
    return runtime, controller, records, provider


def test_drop_uses_visual_border_when_application_exposes_no_uia_control(scene):
    runtime, controller, _, provider = borders(scene)
    pet = controller.companions[1]
    hold_over(pet, (400, 285))
    pet.simulation.end_drag()
    visit = pet._screen_visit
    assert visit is not None and visit.manual and visit.surface_id == 'visual:panel'
    assert pet.simulation.girl.y == 280 and 10 <= visit.dwell <= 15
    assert provider.calls == [(400, 285), (400, 285)]  # Live offer, then fresh release.
    assert provider.exclusions
    for _ in range(5):
        step(pet, cursor=(400, 285))
    assert pet._screen_visit is visit
    runtime._clear(pet)
    assert provider.border is None and provider.released == ['visual:panel', 'visual:panel']
    assert controller.screen_world.get('visual:panel') is None


@pytest.mark.parametrize('point', [(400, 300), (400, 280)])
def test_occupied_folder_is_not_replaced_by_a_nearby_visual_border(scene, point):
    runtime, controller, records, provider = borders(scene)
    records.append(box('folder', (370, 280, 430, 330), kind='icon', owner='owner',
                       owner_rect=(0, 0, 800, 600)))
    runtime.refresh(controller)
    first, pet = controller.companions.values()
    half, above, below, contact = runtime._base_dimensions(first)
    assert controller.screen_world.reserve(runtime._actor_id(first), 'folder', 400, half,
                                            above=above, below=below, contact_halfwidth=contact)
    hold_over(pet, point)
    pet.simulation.end_drag()
    assert pet._screen_visit is None
    assert provider.border is None
    assert controller.screen_world.get('visual:panel') is None


@pytest.mark.parametrize('point', [(400, 300), (400, 280)])
def test_uia_folder_selection_releases_unused_visual_candidate(scene, point):
    runtime, controller, records, provider = borders(scene)
    records.append(box('folder', (370, 280, 430, 330), kind='icon', owner='owner',
                       owner_rect=(0, 0, 800, 600)))
    runtime.refresh(controller)
    pet = controller.companions[1]
    hold_over(pet, point)
    pet.simulation.end_drag()
    assert pet._screen_visit.surface_id == 'folder'
    assert provider.border is None
    assert controller.screen_world.get('visual:panel') is None


def test_explicit_visual_border_is_not_an_autonomous_destination(scene):
    runtime, controller, _, provider = borders(scene)
    provider.visual_target((400, 285), controller._monitor_topology.monitors)
    runtime.refresh(controller)
    first = controller.companions[0]
    assert not runtime.request_perch(first, 'visual:panel', 400)
    assert 'visual:panel' not in {surface.id for surface in controller.screen_world.candidates('test')}


def test_missing_visual_border_releases_contact_even_when_owner_remains(scene):
    runtime, controller, _, provider = borders(scene)
    pet = controller.companions[1]
    hold_over(pet, (400, 285))
    pet.simulation.end_drag()
    assert pet._screen_visit is not None
    provider.border = None
    runtime.refresh(controller)
    step(pet)
    assert pet._screen_visit is None and pet.simulation.state == State.FALL


def test_first_profile_does_not_request_visual_capture(scene):
    _, controller, _, provider = borders(scene)
    pet = controller.companions[0]
    hold_over(pet, (400, 285))
    pet.simulation.end_drag()
    assert pet._screen_visit is None and provider.calls == []


def test_own_speech_and_other_top_level_windows_are_excluded_from_pixels(scene):
    from PySide6.QtWidgets import QWidget
    runtime, controller, _, _, _ = scene
    bubble = controller.companions[0].speech.bubble
    panel = QWidget()
    try:
        bubble.set_message('Длинное сообщение для проверки')
        bubble.move(200, 200)
        bubble.show()
        panel.setGeometry(80, 100, 150, 100)
        panel.show()
        exclusions = runtime._visual_exclusions(controller)
        for window in (bubble, panel):
            frame = window.frameGeometry()
            assert (frame.x(), frame.y(), frame.x() + frame.width(),
                    frame.y() + frame.height()) in exclusions
    finally:
        panel.close()
        bubble.hide()
