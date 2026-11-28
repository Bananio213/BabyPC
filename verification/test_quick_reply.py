"""Quick reply regression tests; all Telegram pages are local HTML, no network."""

import importlib.util
import json
import os
import re
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt, QUrl
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest

from test_mouse_hold import Config, PetController, QApplication, ROOT, State
from test_reactions import install_reactions  # noqa: F401 - pytest fixture dependency

os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu --disable-logging')


@pytest.fixture(scope='session')
def quick_module(install_reactions):  # noqa: F811 - imported pytest fixture
    spec = importlib.util.spec_from_file_location('quick_reply_extension', ROOT / 'app/quick_reply.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.install()
    from test_profiles import load_profile_runtime
    load_profile_runtime()
    installed = module.Companion.render
    module.install()
    assert module.Companion.render is installed
    return module


@pytest.fixture
def pets(quick_module):
    application = QApplication.instance() or QApplication([])
    controller = PetController(Config(dual_enabled=True, speech_enabled=False,
                                      second_speech_enabled=False, telegram_enabled=True,
                                      telegram_sender_id=111, telegram_sender_name='Аня',
                                      second_telegram_enabled=True, second_telegram_sender_id=222,
                                      second_telegram_sender_name='Боря'),
                               tray_enabled=False, telegram_autostart=False, seed=42)
    controller.timer.stop()
    try:
        yield controller, application
    finally:
        controller.telegram_hub = None
        controller.quit()
        application.processEvents()


def mouse(window, kind, position, button=Qt.MouseButton.LeftButton):
    event = QMouseEvent(kind, QPointF(30, 30), QPointF(*position), button,
                        button if kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    {QEvent.Type.MouseButtonPress: window.mousePressEvent,
     QEvent.Type.MouseMove: window.mouseMoveEvent,
     QEvent.Type.MouseButtonRelease: window.mouseReleaseEvent}[kind](event)


def click(pet):
    window = pet.windows[id(pet.simulation.girl)]
    position = (window.x() + 30, window.y() + 30)
    mouse(window, QEvent.Type.MouseButtonPress, position)
    mouse(window, QEvent.Type.MouseButtonRelease, position)
    return pet._quick_reply


def wait_until(predicate, timeout=4000):
    for _ in range(timeout // 20):
        if predicate():
            return
        QTest.qWait(20)
    assert predicate(), 'Qt operation did not finish'


def test_short_click_opens_focused_input_without_dragging(pets):
    controller, application = pets
    pet = controller.companions[0]
    origin = (pet.simulation.girl.x, pet.simulation.girl.y, pet.simulation.state)
    popup = click(pet)
    application.processEvents()
    assert popup.isVisible() and popup.input.isEnabled()
    assert popup.peer == 111 and 'Аня' in popup.recipient.text()
    assert (pet.simulation.girl.x, pet.simulation.girl.y, pet.simulation.state) == origin
    QTest.keyClick(popup.input, Qt.Key.Key_Escape)
    assert not popup.isVisible()


@pytest.mark.parametrize('long_hold', [False, True])
def test_drag_and_stationary_hold_preserve_pickup_and_release(pets, long_hold):
    controller, _ = pets
    pet = controller.companions[0]
    window = pet.windows[id(pet.simulation.girl)]
    position = (window.x() + 30, window.y() + 30)
    mouse(window, QEvent.Type.MouseButtonPress, position)
    if long_hold:
        wait_until(lambda: pet.simulation.state == State.DRAGGED,
                   timeout=QApplication.startDragTime() + 1000)
    else:
        position = (position[0] + QApplication.startDragDistance() + 10, position[1] - 120)
        mouse(window, QEvent.Type.MouseMove, position)
    assert pet.simulation.state == State.DRAGGED
    mouse(window, QEvent.Type.MouseButtonRelease, position)
    assert pet.simulation.state != State.DRAGGED
    assert getattr(pet, '_quick_reply', None) is None


def test_unbound_pet_never_falls_back_to_other_chat(pets):
    controller, _ = pets
    controller.config.set_profile(controller.config.positions[1], {"telegram_sender_id": 0})
    popup = click(controller.companions[1])
    assert not popup.input.isEnabled() and not popup.send_button.isEnabled()
    assert 'не связан' in popup.recipient.text()


class FakePage:
    def __init__(self, result='offline'):
        self.result = result
        self.calls = []
        self.callback = None

    def runJavaScript(self, script, callback):
        self.calls.append(script)
        if self.result is None:
            self.callback = callback
        else:
            callback(json.dumps({'state': self.result, 'submitted': False}))


def attach(controller, pages):
    windows = [SimpleNamespace(_page=page, _loaded=True) for page in pages]
    controller.telegram_hub = SimpleNamespace(window=lambda slot: windows[slot])
    return windows


def test_enter_routes_two_companions_and_failure_retains_draft(pets):
    controller, _ = pets
    pages = [FakePage(), FakePage()]
    attach(controller, pages)
    for slot, peer in [(0, 111), (1, 222)]:
        popup = click(controller.companions[slot])
        text = 'Привет! "__TOKEN__" <b>не HTML</b>'
        popup.input.setText(text)
        QTest.keyClick(popup.input, Qt.Key.Key_Return)
        assert len(pages[slot].calls) == 1
        args = re.search(r'\}\)\((\d+), (.*), ("[a-f0-9]+")\);', pages[slot].calls[0])
        assert int(args[1]) == peer and json.loads(args[2]) == text
        assert popup.input.text() == text and popup.input.isEnabled()
        assert 'соединения' in popup.status.text()
        pages[slot].result = 'sent'
        QTest.keyClick(popup.input, Qt.Key.Key_Return)
        assert len(pages[slot].calls) == 2
        assert popup.input.text() == '' and not popup.isVisible()


def test_pending_send_ignores_repeat_enter_and_ambiguous_failure_blocks_duplicates(pets):
    controller, _ = pets
    page = FakePage(None)
    attach(controller, [page, FakePage()])
    popup = click(controller.companions[0])
    popup.input.setText('Один ответ')
    popup.send()
    popup.send()
    assert len(page.calls) == 1 and popup.busy
    popup._timeout()
    assert popup.submitted and not popup.input.isEnabled()
    popup.send()
    page.callback(json.dumps({'state': 'sent', 'submitted': True}))
    assert len(page.calls) == 1 and popup.input.text() == 'Один ответ'
    assert 'Проверьте чат' in popup.status.text()


def test_binding_change_before_enter_cannot_redirect_draft(pets):
    controller, _ = pets
    page = FakePage('sent')
    attach(controller, [page, FakePage()])
    popup = click(controller.companions[0])
    popup.input.setText('Ане')
    controller.config.set_profile(controller.config.positions[0], {"telegram_sender_id": 222})
    popup.send()
    assert not page.calls and popup.input.text() == 'Ане'
    assert 'изменилась' in popup.status.text()


def test_reopening_after_binding_change_keeps_separate_drafts(pets):
    controller, _ = pets
    pet = controller.companions[0]
    popup = click(pet)
    popup.input.setText('Личный ответ Ане')
    controller.config.set_profile(controller.config.positions[0], {"telegram_sender_id": 333})
    popup.hide()
    click(pet)
    assert popup.peer == 333 and popup.input.text() == ''
    popup.input.setText('Ответ новому человеку')
    controller.config.set_profile(controller.config.positions[0], {"telegram_sender_id": 111})
    click(pet)
    assert popup.peer == 111 and popup.input.text() == 'Личный ответ Ане'


@pytest.fixture
def dom_page(pets):
    from PySide6.QtWebEngineCore import (
        QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor,
    )
    _, application = pets

    class BlockNetwork(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            info.block(info.requestUrl().scheme() in ('http', 'https'))

    profile = QWebEngineProfile(application)  # off the record: no user account or files
    interceptor = BlockNetwork(profile)
    profile.setUrlRequestInterceptor(interceptor)
    page = QWebEnginePage(profile, application)
    html = '''<div class="chat tabs-tab active" data-type="chat">
      <div class="topbar"><span class="person-avatar" data-peer-id="111"></span></div>
      <div class="input-message-input" contenteditable="true"></div>
      <button class="btn-send record">Send</button><div class="bubbles"></div></div>
      <script>
      window.clickCount=0;
      const editor=document.querySelector('[contenteditable]'), button=document.querySelector('button');
      editor.addEventListener('input',()=>{button.className='btn-send send';});
      button.onclick=()=>{
        window.clickCount++;
        const bubble=document.createElement('div');
        bubble.className='bubble is-out is-sending';bubble.dataset.peerId=111;bubble.dataset.mid=window.clickCount;
        const content=document.createElement('div');content.className='bubble-content';
        const message=document.createElement('div');message.className='message';message.textContent=editor.innerText;
        content.append(message);bubble.append(content);document.querySelector('.bubbles').append(bubble);
        editor.innerText='';setTimeout(()=>{bubble.classList.remove('is-sending');bubble.classList.add('is-sent');},80);
      };
      </script>'''
    loaded = []
    page.loadFinished.connect(loaded.append)
    page.setHtml(html, QUrl('https://web.telegram.org/k/#111'))
    wait_until(lambda: loaded)
    assert loaded == [True]
    try:
        yield page
    finally:
        import shiboken6
        shiboken6.delete(page)
        shiboken6.delete(profile)


def js(page, script):
    output = []
    page.runJavaScript(script, output.append)
    wait_until(lambda: output)
    return output[0]


def test_actual_browser_adapter_sends_once_and_waits_for_outgoing_ack(pets, dom_page):
    controller, _ = pets
    attach(controller, [dom_page, FakePage()])
    popup = click(controller.companions[0])
    popup.input.setText('Привет, Аня! "__TEXT__"')
    popup.send()
    popup.send()
    wait_until(lambda: not popup.busy)
    assert popup.status.text() == 'Отправлено' and popup.input.text() == ''
    assert js(dom_page, 'window.clickCount') == 1
    assert js(dom_page, 'document.querySelector(".message").textContent') == 'Привет, Аня! "__TEXT__"'
    # An intentional new reply with identical text receives a new token.
    popup = click(controller.companions[0])
    popup.input.setText('Привет, Аня! "__TEXT__"')
    popup.send()
    wait_until(lambda: not popup.busy)
    assert js(dom_page, 'window.clickCount') == 2


@pytest.mark.parametrize('chat_hash', ['#111', '#@linked_person'])
def test_live_composer_shape_and_alias_route_send_once(pets, dom_page, chat_hash):
    """Web K keeps a visible fake editor beside its real message composer."""
    controller, _ = pets
    js(dom_page, '''
      const real=document.querySelector('[contenteditable]');
      real.className='input-message-input is-empty scrollable scrollable-y no-scrollbar forwards';
      const fake=real.cloneNode(true);
      fake.className='input-message-input is-empty scrollable scrollable-y no-scrollbar input-field-input-fake';
      fake.innerText='Visual placeholder';
      real.before(fake);
      window.realInputCount=0;window.fakeInputCount=0;
      real.addEventListener('input',()=>window.realInputCount++);
      fake.addEventListener('input',()=>window.fakeInputCount++);
    ''')
    js(dom_page, 'location.hash=' + json.dumps(chat_hash))
    assert js(dom_page, '''[...document.querySelectorAll('[contenteditable]')]
      .filter(node=>node.getClientRects().length).length''') == 2
    attach(controller, [dom_page, FakePage()])
    popup = click(controller.companions[0])
    text = 'Reply through the real composer'
    popup.input.setText(text)
    QTest.keyClick(popup.input, Qt.Key.Key_Return)
    QTest.keyClick(popup.input, Qt.Key.Key_Return)
    wait_until(lambda: not popup.busy)
    assert popup.input.text() == '' and not popup.isVisible()
    assert js(dom_page, 'window.clickCount') == 1
    assert js(dom_page, 'document.querySelector(".message").textContent') == text
    assert js(dom_page, 'window.realInputCount') > 0
    assert js(dom_page, 'window.fakeInputCount') == 0
    assert js(dom_page, 'document.querySelector(".input-field-input-fake").innerText') == 'Visual placeholder'


def test_alias_route_does_not_override_wrong_recipient_guard(pets, dom_page, quick_module):
    js(dom_page, '''
      location.hash='@linked_person';
      document.querySelector('.person-avatar').dataset.peerId=222;
    ''')
    values = {'__PEER__': '111', '__TEXT__': json.dumps('Bound recipient only'),
              '__TOKEN__': json.dumps('wrong-peer-alias')}
    script = re.sub(r'__(?:PEER|TEXT|TOKEN)__', lambda m: values[m[0]], quick_module.SEND_SCRIPT)
    result = json.loads(js(dom_page, script))
    assert result == {'state': 'loading', 'submitted': False}
    assert js(dom_page, 'window.clickCount') == 0
    assert js(dom_page, 'document.querySelector("[contenteditable]").innerText') == ''
    assert js(dom_page, 'window.__babbyReplies.size') == 0


def test_fake_editor_alone_never_receives_reply(pets, dom_page, quick_module):
    js(dom_page, '''
      const fake=document.querySelector('[contenteditable]');
      fake.className='input-message-input is-empty scrollable scrollable-y no-scrollbar input-field-input-fake';
      fake.innerText='Visual placeholder';
    ''')
    controller, _ = pets
    attach(controller, [dom_page, FakePage()])
    popup = click(controller.companions[0])
    popup.input.setText('Keep this reply safe')
    QTest.keyClick(popup.input, Qt.Key.Key_Return)
    wait_until(lambda: not popup.busy)
    assert popup.status.text() == quick_module.ERRORS['composer_missing']
    assert popup.input.text() == 'Keep this reply safe' and popup.input.isEnabled()
    assert js(dom_page, 'document.querySelector("[contenteditable]").innerText') == 'Visual placeholder'
    assert js(dom_page, 'window.clickCount') == 0
    assert js(dom_page, 'window.__babbyReplies.size') == 0


@pytest.mark.parametrize('touch_supported', [False, True])
def test_telegram_primary_activation_sends_once_on_desktop_and_touch(pets, dom_page, touch_supported):
    """Telegram attachClickEvent uses mousedown on touch-capable Windows hosts."""
    controller, _ = pets
    if touch_supported:
        js(dom_page, 'Object.defineProperty(window,"ontouchstart",{value:null,configurable:true})')
    else:
        assert js(dom_page, '"ontouchstart" in window') is False
    js(dom_page, '''
      const send=document.querySelector('button'), original=send.onclick;
      send.onclick=null;
      const touch=('ontouchstart' in window) ||
        (window.DocumentTouch && document instanceof window.DocumentTouch);
      window.activationEvent=touch ? 'mousedown' : 'click';
      send.addEventListener(window.activationEvent,original);
    ''')
    attach(controller, [dom_page, FakePage()])
    popup = click(controller.companions[0])
    popup.input.setText('Primary activation reply')
    QTest.keyClick(popup.input, Qt.Key.Key_Return)
    QTest.keyClick(popup.input, Qt.Key.Key_Return)
    # The old .click() implementation never reaches the touch mousedown handler.
    # Check activation promptly, without waiting for its 20-second watchdog.
    QTest.qWait(350)
    assert js(dom_page, 'window.activationEvent') == ('mousedown' if touch_supported else 'click')
    assert js(dom_page, 'window.clickCount') == 1
    wait_until(lambda: not popup.busy)
    assert popup.input.text() == '' and not popup.isVisible()
    assert js(dom_page, 'window.clickCount') == 1


def test_actual_browser_delivery_error_keeps_draft_and_never_resends(pets, dom_page):
    controller, _ = pets
    js(dom_page, '''const original=document.querySelector('button').onclick;
      document.querySelector('button').onclick=()=>{original();setTimeout(()=>{
        const bubble=document.querySelector('.bubble');
        bubble.classList.remove('is-sending','is-sent');bubble.classList.add('is-error');},90);};''')
    attach(controller, [dom_page, FakePage()])
    popup = click(controller.companions[0])
    popup.input.setText('Сохранить при ошибке')
    popup.send()
    wait_until(lambda: not popup.busy)
    assert popup.isVisible() and popup.input.text() == 'Сохранить при ошибке'
    assert 'не отправил' in popup.status.text() and popup.submitted
    popup.send()
    assert js(dom_page, 'window.clickCount') == 1


def test_existing_matching_draft_can_be_sent_after_failed_activation(pets, dom_page):
    controller, _ = pets
    text = 'Ответ, оставшийся после сбоя кнопки'
    js(dom_page, 'document.querySelector("[contenteditable]").innerText=' + json.dumps(text))
    attach(controller, [dom_page, FakePage()])
    popup = click(controller.companions[0])
    popup.input.setText(text)
    popup.send()
    wait_until(lambda: not popup.busy)
    assert popup.status.text() == 'Отправлено'
    assert js(dom_page, 'window.clickCount') == 1
    assert js(dom_page, 'document.querySelector(".message").textContent') == text


@pytest.mark.parametrize('change', ['draft', 'wrong_peer', 'offline'])
def test_actual_browser_guards_existing_draft_wrong_recipient_and_offline(pets, dom_page, quick_module, change):
    if change == 'draft':
        js(dom_page, 'document.querySelector("[contenteditable]").innerText="Черновик"')
    elif change == 'wrong_peer':
        js(dom_page, 'document.querySelector(".person-avatar").dataset.peerId=222')
    else:
        js(dom_page, 'Object.defineProperty(navigator,"onLine",{value:false})')
    values = {'__PEER__': '111', '__TEXT__': json.dumps('Ответ'), '__TOKEN__': json.dumps('guard')}
    script = re.sub(r'__(?:PEER|TEXT|TOKEN)__', lambda m: values[m[0]], quick_module.SEND_SCRIPT)
    result = json.loads(js(dom_page, script))
    assert result['state'] in ('existing_draft', 'loading', 'offline')
    assert js(dom_page, 'window.clickCount') == 0
    if change == 'draft':
        assert js(dom_page, 'document.querySelector("[contenteditable]").innerText') == 'Черновик'
