"""Click-to-reply popup using each companion's authenticated Telegram Web chat.

No separate credentials, network client, or global "last chat" are used. The DOM
adapter fails closed when Telegram changes its composer or the binding changes.
"""

import json
import os
import re

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

from app.companion import Companion
from app.pet_window import PetWindow


# Selectors follow Telegram Web K's src/components/chat/input.ts and the
# application's existing telegram_dom.js. Only the chosen personal chat is used.
SEND_SCRIPT = r"""
(function(peer, text, token) {
    'use strict';
    const reply = (state, submitted=false) => JSON.stringify({state, submitted});
    if (location.origin !== 'https://web.telegram.org' || location.pathname !== '/k/')
        return reply('wrong_origin');
    if (!navigator.onLine) return reply('offline');
    const visible = node => node && !node.closest('[hidden]') &&
        getComputedStyle(node).display !== 'none' &&
        getComputedStyle(node).visibility !== 'hidden' && node.getClientRects().length;
    const records = window.__babbyReplies || (window.__babbyReplies = new Map());
    const previous = records.get(token);
    if (previous?.done) return reply('sent', true);
    const chats = [...document.querySelectorAll('.chat.tabs-tab.active[data-type="chat"]')]
        .filter(visible);
    if (chats.length !== 1) {
        if ([...document.querySelectorAll('#auth-pages, #page-auth, .page-auth')].some(visible))
            return reply('login');
        return reply(previous?.submitted ? 'uncertain' : 'loading', !!previous?.submitted);
    }
    const chat = chats[0];
    const avatar = chat.querySelector('.topbar .person-avatar[data-peer-id]');
    if (Number(avatar?.dataset.peerId) !== peer || avatar?.dataset.threadId) {
        if (previous?.submitted) return reply('uncertain', true);
        if (previous) return reply('chat_changed');
        location.hash = String(peer);
        return reply('loading');
    }
    // Telegram may canonicalize #peer to a username/route hash. The visible
    // chat's peer ID above is the recipient check, rather than its URL spelling.
    const outgoing = [...chat.querySelectorAll('.bubble.is-out[data-peer-id][data-mid]')]
        .filter(node => Number(node.dataset.peerId) === peer);
    const bodyText = bubble => {
        const body = bubble.querySelector('.bubble-content > .message');
        if (!body) return '';
        const clone = body.cloneNode(true);
        clone.querySelectorAll('.time, .message-info, .reply, .reactions, .clearfix').forEach(n => n.remove());
        return (clone.textContent || '').replace(/\u200b/g, '').trim();
    };
    if (previous?.submitted) {
        const found = outgoing.find(node => !previous.before.includes(node.dataset.mid) &&
            bodyText(node) === text);
        if (found?.classList.contains('is-error')) return reply('delivery_failed', true);
        if (found && (found.classList.contains('is-sent') || found.classList.contains('is-read'))) {
            previous.done = true; return reply('sent', true);
        }
        return reply('awaiting', true);
    }
    const editors = [...chat.querySelectorAll('.input-message-input[contenteditable="true"], ' +
        '.message-input [contenteditable="true"], .input-message-container [contenteditable="true"]')]
        .filter(node => visible(node) && !node.classList.contains('input-field-input-fake') &&
            !node.closest('[aria-hidden="true"]'));
    if (editors.length !== 1) return reply('composer_missing');
    const editor = editors[0];
    const button = chat.querySelector('.btn-send');
    if (!visible(button) || button.disabled || button.getAttribute('aria-disabled') === 'true')
        return reply('cannot_send');
    // Do not overwrite browser drafts or accidentally edit/forward another message.
    const draft = (editor.innerText || '').trim();
    if (!previous && draft && draft !== text) return reply('existing_draft');
    if (chat.querySelector('.chat-input.is-editing, .chat-input.is-forwarding, .chat-input.is-recording'))
        return reply('composer_busy');
    if (!previous) {
        if (draft !== text) {
            editor.focus();
            if (!document.execCommand('insertText', false, text)) return reply('insert_failed');
        }
        if ((editor.innerText || '').trim() !== text) return reply('insert_failed');
        editor.dispatchEvent(new InputEvent('input', {bubbles:true, inputType:'insertText', data:text}));
        records.set(token, {before:outgoing.map(node => node.dataset.mid), submitted:false});
        // Let Telegram update the send button in its own event loop first.
        return reply('prepared');
    }
    if ((editor.innerText || '').trim() !== text) return reply('draft_changed');
    if (!button.classList.contains('send')) return reply('cannot_send');
    previous.submitted = true; // Set before click: retries must never click twice.
    // Telegram's attachClickEvent listens to mousedown when touch support
    // exists, including hybrid desktops. A synthetic click alone is ignored.
    const touch = ('ontouchstart' in window) ||
        (window.DocumentTouch && document instanceof window.DocumentTouch);
    if (touch) {
        button.dispatchEvent(new MouseEvent('mousedown', {
            bubbles:true, cancelable:true, button:0, buttons:1, view:window
        }));
    } else {
        button.click();
    }
    return reply('awaiting', true);
})(__PEER__, __TEXT__, __TOKEN__);
"""

ERRORS = {
    'wrong_origin': 'Откройте Telegram Web и войдите в аккаунт.',
    'offline': 'Нет соединения. Текст сохранён — попробуйте ещё раз.',
    'login': 'Войдите в Telegram, затем повторите отправку.',
    'composer_missing': 'Не найдено поле Telegram. Откройте чат и попробуйте ещё раз.',
    'cannot_send': 'Telegram пока не разрешает отправку. Текст сохранён.',
    'existing_draft': 'В Telegram уже есть черновик. Завершите его и повторите отправку.',
    'composer_busy': 'Завершите редактирование или запись в Telegram.',
    'insert_failed': 'Не удалось заполнить поле Telegram. Текст сохранён.',
    'chat_changed': 'Чат изменился. Откройте связанный чат и повторите отправку.',
    'draft_changed': 'Черновик в Telegram изменился. Проверьте его перед отправкой.',
    'uncertain': 'Ответ передан Telegram. Проверьте чат перед повторной отправкой.',
    'delivery_failed': 'Telegram не отправил ответ. Откройте чат и повторите отправку там.',
}


class QuickReply(QDialog):
    def __init__(self, companion):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.pet = companion
        self.peer = 0
        self.busy = False
        self.submitted = False
        self.token = ''
        self._drafts = {}
        self.setWindowTitle('Быстрый ответ')
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setMinimumWidth(330)
        self.setMaximumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        self.recipient = QLabel()
        self.recipient.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.recipient)
        self.input = QLineEdit()
        self.input.setMaxLength(4096)
        self.input.setPlaceholderText('Напишите ответ…')
        self.input.returnPressed.connect(self.send)
        layout.addWidget(self.input)
        row = QHBoxLayout()
        self.status = QLabel('Enter — отправить · Esc — закрыть')
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.status, 1)
        self.send_button = QPushButton('Отправить')
        self.send_button.setAutoDefault(False)
        self.send_button.clicked.connect(self.send)
        row.addWidget(self.send_button)
        layout.addLayout(row)
        self.telegram_button = QPushButton('Открыть связанный чат Telegram')
        self.telegram_button.setAutoDefault(False)
        self.telegram_button.clicked.connect(lambda: self.pet.controller.open_telegram(self.pet.slot))
        layout.addWidget(self.telegram_button)
        self.poll = QTimer(self)
        self.poll.setSingleShot(True)
        self.poll.timeout.connect(self._step)
        self.watchdog = QTimer(self)
        self.watchdog.setSingleShot(True)
        self.watchdog.timeout.connect(self._timeout)

    def config(self):
        return self.pet.controller.config.for_slot(self.pet.slot)

    def open_at(self, window):
        config = self.config()
        if not self.busy and not self.submitted:
            if self.peer != config.telegram_sender_id:
                self._drafts[self.peer] = self.input.text()
                self.input.setText(self._drafts.get(config.telegram_sender_id, ''))
            self.peer = config.telegram_sender_id
            bound = config.telegram_enabled and type(self.peer) is int and self.peer > 0
            self.recipient.setText(f'Ответ: {config.telegram_sender_name or self.peer}' if bound else 'Чат не связан с этой героиней')
            self.input.setEnabled(bool(bound))
            self.send_button.setEnabled(bool(bound))
            self.status.setText('Enter — отправить · Esc — закрыть' if bound else 'Откройте Telegram и привяжите нужного человека.')
        self.adjustSize()
        screen = window.screen() or QApplication.primaryScreen()
        bounds = screen.availableGeometry()
        self.move(max(bounds.left(), min(window.x(), bounds.right() - self.width() + 1)),
                  max(bounds.top(), min(window.y() - self.height() - 8,
                                        bounds.bottom() - self.height() + 1)))
        self.show()
        self.raise_()
        self.activateWindow()
        self.input.setFocus()

    def send(self):
        if self.busy or self.submitted or not self.input.isEnabled():
            return
        text = self.input.text().strip()
        if not text:
            self.status.setText('Введите сообщение, затем нажмите Enter.')
            return
        config = self.config()
        if not config.telegram_enabled or config.telegram_sender_id != self.peer or not self.peer:
            self.status.setText('Привязка изменилась. Откройте окно ответа заново.')
            return
        hub = self.pet.controller.telegram_hub
        window = hub.window(self.pet.slot) if hub is not None else None
        if window is None or not window._loaded or window._page is None:
            self.status.setText('Telegram не готов. Откройте связанный чат и войдите в аккаунт.')
            return
        reuse = (self.token and getattr(self, '_text', None) == text and
                 getattr(self, '_page', None) is window._page)
        self._window, self._page = window, window._page
        self._text = text
        if not reuse:
            self.token = os.urandom(16).hex()
        self.busy = True
        self.input.setEnabled(False)
        self.send_button.setEnabled(False)
        self.status.setText('Отправляем…')
        self.watchdog.start(20000)
        self._step()

    def _step(self):
        if not self.busy:
            return
        config = self.config()
        if (not config.telegram_enabled or config.telegram_sender_id != self.peer or
                self._window._page is not self._page or not self._window._loaded):
            self._finish('uncertain' if self.submitted else 'chat_changed')
            return
        values = {'__PEER__': str(self.peer), '__TEXT__': json.dumps(self._text),
                  '__TOKEN__': json.dumps(self.token)}
        script = re.sub(r'__(?:PEER|TEXT|TOKEN)__', lambda match: values[match[0]], SEND_SCRIPT)
        token = self.token
        self._pending = True
        try:
            self._page.runJavaScript(script, lambda result: self._result(token, result))
        except (RuntimeError, TypeError):
            self._finish('uncertain' if self.submitted else 'composer_missing')

    def _result(self, token, result):
        if not self.busy or token != self.token:
            return
        self._pending = False
        try:
            data = json.loads(result)
            state = data['state']
            self.submitted = self.submitted or bool(data.get('submitted'))
        except (ValueError, TypeError, KeyError):
            # A lost callback might follow a click; do not silently allow a duplicate.
            self.submitted = True
            self._finish('uncertain')
            return
        if state in ('loading', 'prepared', 'awaiting'):
            self.poll.start(200)
        else:
            self._finish(state)

    def _timeout(self):
        if self.busy:
            self.submitted = self.submitted or getattr(self, '_pending', False)
            self._finish('uncertain' if self.submitted else 'cannot_send')

    def _finish(self, state):
        self.poll.stop()
        self.watchdog.stop()
        self.busy = False
        if state == 'sent':
            self.input.clear()
            self._drafts.pop(self.peer, None)
            self.submitted = False
            self.token = ''
            self.status.setText('Отправлено')
            self.hide()
        else:
            self.status.setText(ERRORS.get(state, 'Не удалось отправить. Текст сохранён.'))
        self.input.setEnabled(not self.submitted)
        self.send_button.setEnabled(not self.submitted)
        if self.isVisible() and not self.submitted:
            self.input.setFocus()

    def dispose(self):
        self.busy = False
        self.poll.stop()
        self.watchdog.stop()
        self.close()


def install():
    """Install after reaction hooks; call once before creating PetController."""
    if getattr(Companion, '_quick_reply_installed', False):
        return
    original_render, original_close = Companion.render, Companion.close
    original_press = PetWindow.mousePressEvent
    original_move = PetWindow.mouseMoveEvent
    original_release = PetWindow.mouseReleaseEvent
    original_double = PetWindow.mouseDoubleClickEvent

    def render(pet, dt):
        original_render(pet, dt)
        window = pet.windows.get(id(pet.simulation.girl))
        if window is not None:
            window._quick_reply_pet = pet

    def close(pet):
        popup = getattr(pet, '_quick_reply', None)
        if popup:
            popup.dispose()
        for window in pet.windows.values():
            timer = getattr(window, '_quick_hold_timer', None)
            if timer:
                timer.stop()
        original_close(pet)

    def begin_hold(window):
        point = getattr(window, '_quick_press', None)
        if point is not None and not window._dragging:
            window._dragging = True
            window.drag_started.emit(point.x(), point.y())

    def press(window, event):
        if (getattr(window, '_quick_reply_pet', None) is None or not window._interactive or
                event.button() != Qt.MouseButton.LeftButton):
            return original_press(window, event)
        window._quick_press = QPointF(event.globalPosition())
        timer = getattr(window, '_quick_hold_timer', None)
        if timer is None:
            timer = window._quick_hold_timer = QTimer(window)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: begin_hold(window))
        timer.start(QApplication.startDragTime())
        event.accept()

    def move(window, event):
        point = getattr(window, '_quick_press', None)
        if point is not None and not window._dragging:
            delta = event.globalPosition() - point
            if delta.manhattanLength() >= QApplication.startDragDistance():
                window._quick_hold_timer.stop()
                begin_hold(window)
            else:
                event.accept()
                return
        return original_move(window, event)

    def release(window, event):
        if (getattr(window, '_quick_press', None) is not None and
                event.button() == Qt.MouseButton.LeftButton):
            window._quick_hold_timer.stop()
            window._quick_press = None
            if not window._dragging:
                pet = window._quick_reply_pet
                if getattr(pet, '_quick_reply', None) is None:
                    pet._quick_reply = QuickReply(pet)
                pet._quick_reply.open_at(window)
                event.accept()
                return
        return original_release(window, event)

    def double(window, event):
        if getattr(window, '_quick_press', None) is not None:
            window._quick_hold_timer.stop()
            window._quick_press = None
        pet = getattr(window, '_quick_reply_pet', None)
        if pet and getattr(pet, '_quick_reply', None):
            pet._quick_reply.hide()
        return original_double(window, event)

    Companion.render, Companion.close = render, close
    PetWindow.mousePressEvent, PetWindow.mouseMoveEvent = press, move
    PetWindow.mouseReleaseEvent, PetWindow.mouseDoubleClickEvent = release, double
    Companion._quick_reply_installed = True
