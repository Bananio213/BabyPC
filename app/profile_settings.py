"""Settings editor whose ownership boundary is the character, never its position."""
from copy import deepcopy
from dataclasses import replace
import sys

from PySide6.QtCore import Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from app.settings_dialog import SettingsDialog as LegacySettingsDialog
import app.model_access as model_access
from app.character_profiles import (
    GLOBAL_FIELDS, PROFILE_FIELDS, LegacyConfig, coerce_config, discover_characters,
)


TELEGRAM_FIELDS = ('telegram_enabled', 'telegram_sender_id', 'telegram_sender_name')
GLOBAL_LABELS = {
    'always_on_top': 'Поверх остальных окон',
    'start_with_windows': 'Запускать вместе с Windows',
    'selected_monitor': 'Монитор', 'language': 'Язык', 'debug_mode': 'Режим отладки',
}


def _write(control, value):
    if isinstance(control, QCheckBox):
        control.setChecked(bool(value))
    elif isinstance(control, QComboBox):
        control.setCurrentIndex(max(0, control.findData(value)))
    elif isinstance(control, QLineEdit):
        control.setText(str(value) if value else '')
    else:
        control.setValue(value)


def _read(control, name):
    if isinstance(control, QCheckBox):
        return control.isChecked()
    if isinstance(control, QComboBox):
        return control.currentData()
    if isinstance(control, QLineEdit):
        return int(control.text() or 0) if name.endswith('sender_id') else control.text()
    return control.value()


def _detach_form_row(editor, control):
    """Remove the old label as well as the widget when moving a form field."""
    forms = editor.findChildren(QFormLayout)
    if control.parentWidget():
        forms += control.parentWidget().findChildren(QFormLayout)
    for form in forms:
        if form.getWidgetPosition(control)[0] >= 0:
            row = form.takeRow(control)
            if row.labelItem and row.labelItem.widget():
                row.labelItem.widget().hide()
            return


class ProfileSettingsDialog(QDialog):
    config_saved = Signal(object)
    telegram_requested = Signal(str)
    preview_requested = Signal(str)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self._original = coerce_config(config)
        self._live_positions = list(self._original.positions)
        self.save_handler = None
        self.editors = {}
        self.profile_errors = {}
        self.enabled_controls = {}
        self.monitor_controls = {}
        self.telegram_buttons = {}
        self.controls = {}
        self.position_controls = []
        self.position_enabled_controls = []
        self.setObjectName('settings_dialog')
        self.setWindowTitle('Babby PC — Настройки')
        self.setMinimumWidth(640)
        self.resize(760, 760)

        # Installed entries, including their own presets, are populated by the
        # character loader. Unknown saved profiles remain in the draft unchanged.
        self._characters = discover_characters()
        self._installed = [key for key in self._characters if key in self._original.character_profiles]

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Персонажи и профили'))
        self.tabs = QTabWidget(self)
        self.tabs.setObjectName('settings_tabs')
        layout.addWidget(self.tabs, 1)
        self._positions_tab()
        self._profiles_tab()
        self._general_tab()

        for profile_id in self._installed:
            if not model_access.available(profile_id):
                self._add_locked_editor(profile_id)
                continue
            try:
                self._add_editor(profile_id)
            except (OSError, ValueError, KeyError, TypeError) as error:
                self._add_failed_editor(profile_id, error)
        for enabled in self.enabled_controls.values():
            enabled.toggled.connect(self._sync_position_enabled)
        if self.editors:
            first = next(iter(self.editors.values()))
            self.setStyleSheet(first.styleSheet())
            for name in GLOBAL_FIELDS:
                control = first.controls[name]
                _detach_form_row(first, control)
                control.setParent(self.general_page)
                control.show()
                if isinstance(control, QCheckBox):
                    self.global_form.addRow(control)
                else:
                    self.global_form.addRow(GLOBAL_LABELS.get(name, name), control)
                self.controls[name] = control
            self._select_profile(0)

        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet('color: #b3261e')
        layout.addWidget(self.error_label)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText('Сохранить')
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setObjectName('save_settings')
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('Отмена')
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._sync_positions()
        application = QGuiApplication.instance()
        if application is not None:
            application.screenAdded.connect(self.refresh_monitors)
            application.screenRemoved.connect(self.refresh_monitors)

    def _positions_tab(self):
        page = QWidget()
        body = QVBoxLayout(page)
        hint = QLabel('Назначьте персонажей на позиции. Настройки и включение принадлежат профилю персонажа. '
                      'При выборе занятого профиля персонажи меняются позициями.')
        hint.setWordWrap(True)
        body.addWidget(hint)
        form = QFormLayout()
        body.addLayout(form)
        for slot in range(2):
            combo = QComboBox()
            combo.setObjectName(f'position_{slot}')
            combo.setAccessibleName(f'Персонаж на позиции {slot + 1}')
            combo.addItem('Не назначен', None)
            for profile_id in self._installed:
                allowed = model_access.available(profile_id)
                combo.addItem(self._characters[profile_id]['label'] + ('' if allowed else ' — нужен ключ'), profile_id)
                combo.model().item(combo.count() - 1).setEnabled(allowed)
            for profile_id in self._original.positions:
                if profile_id and profile_id not in self._installed and combo.findData(profile_id) < 0:
                    combo.addItem(f'{profile_id} — не установлен', profile_id)
                    combo.model().item(combo.count() - 1).setEnabled(False)
            combo.currentIndexChanged.connect(lambda _, s=slot: self._assign(s))
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(combo, 1)
            enabled = QCheckBox('Включён')
            enabled.setObjectName(f'position_enabled_{slot}')
            enabled.setAccessibleName(f'Включить персонажа на позиции {slot + 1}')
            enabled.toggled.connect(lambda value, s=slot: self._set_position_enabled(s, value))
            row_layout.addWidget(enabled)
            form.addRow(f'Позиция {slot + 1}', row)
            self.position_controls.append(combo)
            self.position_enabled_controls.append(enabled)
        body.addStretch()
        self.tabs.addTab(page, 'Позиции')

    def _profiles_tab(self):
        page = QWidget()
        body = QVBoxLayout(page)
        self.profile_selector = QComboBox()
        self.profile_selector.setObjectName('profile_selector')
        self.profile_selector.setAccessibleName('Профиль персонажа')
        for profile_id in self._installed:
            self.profile_selector.addItem(self._characters[profile_id]['label']
                                          + ('' if model_access.available(profile_id) else ' — нужен ключ'), profile_id)
        self.profile_selector.currentIndexChanged.connect(self._select_profile)
        body.addWidget(self.profile_selector)
        hint = QLabel('Каждый персонаж хранит свои настройки, анимации и пресеты. '
                      'Отключённые и неназначенные профили также можно настраивать.')
        hint.setWordWrap(True)
        body.addWidget(hint)
        self.profile_pages = QStackedWidget()
        scroll = QScrollArea()
        scroll.setObjectName('profile_content_scroll')
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.profile_pages)
        # QScrollArea enables filling its child's background by default;
        # retain the dialog's styled background behind transparent profile pages.
        self.profile_pages.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        body.addWidget(scroll, 1)
        self.tabs.addTab(page, 'Профили')

    def _general_tab(self):
        self.general_page = QWidget()
        body = QVBoxLayout(self.general_page)
        self.global_form = QFormLayout()
        body.addLayout(self.global_form)
        body.addStretch()
        self.tabs.addTab(self.general_page, 'Общие')

    def _add_locked_editor(self, profile_id):
        page = QWidget()
        body = QVBoxLayout(page)
        label = self._characters[profile_id]['label']
        hint = QLabel(f'Модель «{label}» закрыта. Введите её ключ, чтобы открыть настройки и выбрать модель.')
        hint.setWordWrap(True)
        body.addWidget(hint)
        key = QLineEdit()
        key.setObjectName(f'model_key_{profile_id}')
        key.setPlaceholderText('Ключ этой модели')
        key.setAccessibleName(f'Ключ модели {label}')
        key.setEchoMode(QLineEdit.EchoMode.Password)
        body.addWidget(key)
        unlock = QPushButton('Открыть модель')
        unlock.setObjectName(f'unlock_model_{profile_id}')
        body.addWidget(unlock)
        status = QLabel()
        status.setWordWrap(True)
        status.setObjectName(f'model_key_status_{profile_id}')
        body.addWidget(status)
        body.addStretch()
        unlock.clicked.connect(lambda: self._unlock_profile(profile_id, page, key, status))
        key.returnPressed.connect(unlock.click)
        self.profile_pages.addWidget(page)

    def _unlock_profile(self, profile_id, page, key, status):
        try:
            if not model_access.activate(profile_id, key.text()):
                status.setText('Ключ не подходит для этой модели.')
                return
        except OSError:
            status.setText('Не удалось сохранить активацию. Проверьте доступ к папке настроек.')
            return
        key.clear()
        index = self.profile_pages.indexOf(page)
        try:
            self._add_editor(profile_id)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self._add_failed_editor(profile_id, error)
        replacement = self.profile_pages.widget(self.profile_pages.count() - 1)
        self.profile_pages.removeWidget(replacement)
        self.profile_pages.removeWidget(page)
        self.profile_pages.insertWidget(index, replacement)
        page.deleteLater()
        self.enabled_controls[profile_id].toggled.connect(self._sync_position_enabled)
        label = self._characters[profile_id]['label']
        self.profile_selector.setItemText(self.profile_selector.findData(profile_id), label)
        for combo in self.position_controls:
            item = combo.findData(profile_id)
            combo.setItemText(item, label)
            combo.model().item(item).setEnabled(True)
        self._select_profile(self.profile_selector.currentIndex())
        self._sync_positions()

    def _add_editor(self, profile_id):
        entry = self._original.character_profiles[profile_id]
        values = {name: getattr(self._original, name) for name in GLOBAL_FIELDS}
        values.update({name: value for name, value in entry['settings'].items() if name in PROFILE_FIELDS})
        values.update(character=profile_id, dual_enabled=False, second_character=profile_id)
        editor = LegacySettingsDialog(LegacyConfig(**values), self)
        editor.hide()
        self.editors[profile_id] = editor
        page = QWidget()
        body = QVBoxLayout(page)
        header = QHBoxLayout()
        preview = editor.previews[0]
        header.addWidget(preview)
        details = QVBoxLayout()
        enabled = QCheckBox('Профиль включён')
        enabled.setObjectName(f'profile_enabled_{profile_id}')
        enabled.setChecked(entry['enabled'])
        self.enabled_controls[profile_id] = enabled
        details.addWidget(enabled)
        details.addWidget(QLabel('Пресет персонажа'))
        preset = editor.controls['character_preset']
        preset.setAccessibleName('Пресет персонажа')
        self._filter_presets(profile_id, preset)
        details.addWidget(preset)
        details.addWidget(QLabel('Включение и настройки сохраняются независимо от позиции.'))
        header.addLayout(details, 1)
        body.addLayout(header)
        self._add_monitor_controls(profile_id, body)

        # The existing editor keeps voice enumeration, ranges, event switches,
        # and sprite preview behavior. Only position-dependent UI is removed.
        editor.tabs.removeTab(5)  # Debug is a global preference.
        editor.tabs.removeTab(0)  # Character identity is immutable in a profile.
        editor.tabs.setTabText(1, 'Внешний вид и звук')
        body.addWidget(editor.tabs, 1)
        for group in editor._secondary_groups:
            group.hide()
        for name in GLOBAL_FIELDS:
            control = editor.controls[name]
            _detach_form_row(editor, control)
            control.hide()
        for group in editor.tabs.findChildren(QGroupBox):
            if group.title() == 'Диалог компаньона 1':
                group.setTitle('Telegram и голос персонажа')
        for label in editor.tabs.findChildren(QLabel):
            if 'обоим компаньонам' in label.text():
                label.setText('Масштаб, звук и физика относятся только к этому персонажу.')
            elif 'Каждый компаньон читает' in label.text():
                label.setText('Этот персонаж читает выбранный личный диалог. Вход в Telegram общий.')
        editor.controls['speech_voice'].setAccessibleName('Голос персонажа')
        telegram = editor.tabs.findChild(QPushButton, 'open_telegram_0')
        telegram.clicked.disconnect()
        telegram.clicked.connect(lambda _=False, p=profile_id: self.telegram_requested.emit(p))
        self.telegram_buttons[profile_id] = telegram
        voice = editor.tabs.findChild(QPushButton, 'preview_voice_0')
        voice.clicked.disconnect()
        voice.clicked.connect(lambda _=False, p=profile_id: self.preview_requested.emit(p))
        self.profile_pages.addWidget(page)
        preview.show()
        preset.show()

    def _add_monitor_controls(self, profile_id, body):
        from app.monitor_topology import read_monitors

        monitors = read_monitors()
        settings = self._original.character_profiles[profile_id]['settings']
        group = QGroupBox('Мониторы и окружение')
        form = QFormLayout(group)
        monitor = QComboBox()
        monitor.setObjectName(f'profile_monitor_{profile_id}')
        monitor.setAccessibleName('Монитор персонажа')
        form.addRow('Монитор персонажа', monitor)
        crossing = QCheckBox('Разрешить переходы между экранами')
        crossing.setObjectName(f'profile_monitor_crossing_{profile_id}')
        crossing.setChecked(settings['allow_monitor_crossing'])
        form.addRow(crossing)
        exploration = QCheckBox('Исследовать окна, папки и элементы экрана')
        exploration.setObjectName(f'profile_screen_interaction_{profile_id}')
        exploration.setChecked(settings['screen_interaction'])
        exploration.setToolTip('Персонаж может забираться на доступные края и сидеть на них. '
                               + ('Настю можно взять левой кнопкой мыши и перетащить, даже когда она сидит.'
                                  if profile_id == 'version2' else
                                  'На опоре он пропускает нажатия мыши; Alt позволяет его перетащить.'))
        form.addRow(exploration)
        controls = {'monitor_id': monitor, 'allow_monitor_crossing': crossing,
                    'screen_interaction': exploration}
        if profile_id != 'classic' and (profile_id == 'version2' or settings['screen_activity'] != 'legacy'):
            self._add_screen_behavior_controls(profile_id, settings, form, controls)
        self.monitor_controls[profile_id] = controls
        self._refresh_monitor_control(controls, monitors, settings['monitor_id'])
        body.addWidget(group)

    @staticmethod
    def _add_screen_behavior_controls(profile_id, settings, form, controls):
        activity = QComboBox()
        activity.setObjectName(f'profile_screen_activity_{profile_id}')
        activity.setAccessibleName('Активность на экране')
        for label, value in (('Спокойная', 'calm'), ('Обычная', 'balanced'), ('Подвижная', 'lively')):
            activity.addItem(label, value)
        # Preserve an explicitly saved compatibility mode when merely opening
        # and saving the dialog. New Nastya profiles start with balanced habits.
        if settings['screen_activity'] == 'legacy':
            activity.addItem('Прежняя', 'legacy')
        activity.setCurrentIndex(activity.findData(settings['screen_activity']))
        form.addRow('Активность на экране', activity)
        controls['screen_activity'] = activity
        for name, label in (('screen_sit_min', 'Сидеть от'), ('screen_sit_max', 'Сидеть до')):
            duration = QDoubleSpinBox()
            duration.setObjectName(f'profile_{name}_{profile_id}')
            duration.setAccessibleName(label)
            duration.setRange(10, 300)
            duration.setDecimals(2)
            duration.setSuffix(' с')
            duration.setValue(settings[name])
            form.addRow(label, duration)
            controls[name] = duration
        minimum, maximum = controls['screen_sit_min'], controls['screen_sit_max']
        minimum.valueChanged.connect(lambda value: maximum.setValue(max(value, maximum.value())))
        maximum.valueChanged.connect(lambda value: minimum.setValue(min(value, minimum.value())))
        habit_controls = (activity, minimum, maximum)

        def enable_habits(enabled):
            for control in habit_controls:
                control.setEnabled(enabled)

        controls['screen_interaction'].toggled.connect(enable_habits)
        enable_habits(controls['screen_interaction'].isChecked())

    @staticmethod
    def _refresh_monitor_control(controls, monitors, selected):
        monitor = controls['monitor_id']
        blocked = monitor.blockSignals(True)
        monitor.clear()
        monitor.addItem('По общему выбору', '')
        for item in monitors:
            monitor.addItem(item.label, item.key)
        if selected and monitor.findData(selected) < 0:
            monitor.addItem(f'{selected} — недоступен', selected)
        monitor.setCurrentIndex(max(0, monitor.findData(selected)))
        monitor.blockSignals(blocked)
        crossing = controls['allow_monitor_crossing']
        crossing.setEnabled(len(monitors) > 1)
        crossing.setToolTip('Персонаж может бегать, карабкаться и падать через общую границу соседних экранов.'
                            if len(monitors) > 1 else
                            'Для переходов подключите второй монитор. Сохранённое разрешение не сбрасывается.')

    def refresh_monitors(self, *_args):
        """Update hardware choices while retaining each character's live draft."""
        from app.monitor_topology import read_monitors

        monitors = read_monitors()
        for controls in self.monitor_controls.values():
            self._refresh_monitor_control(controls, monitors, controls['monitor_id'].currentData() or '')

    def _add_failed_editor(self, profile_id, error):
        editor = self.editors.pop(profile_id, None)
        if editor is not None:
            editor.close()
            editor.deleteLater()
        self.profile_errors[profile_id] = str(error)
        page = QWidget()
        body = QVBoxLayout(page)
        enabled = QCheckBox('Профиль включён')
        enabled.setObjectName(f'profile_enabled_{profile_id}')
        enabled.setChecked(self._original.character_profiles[profile_id]['enabled'])
        self.enabled_controls[profile_id] = enabled
        body.addWidget(enabled)
        warning = QLabel(f'Не удалось загрузить ресурсы этого персонажа: {error}\n'
                         'Настройки и назначенная позиция сохранены. Проверьте или переустановите пакет персонажа.')
        warning.setObjectName(f'profile_load_error_{profile_id}')
        warning.setWordWrap(True)
        warning.setStyleSheet('color: #b3261e')
        body.addWidget(warning)
        self._add_monitor_controls(profile_id, body)
        body.addStretch()
        self.profile_pages.addWidget(page)

    @staticmethod
    def _filter_presets(profile_id, combo):
        # The wardrobe extension advertises planned looks as well as installed
        # artwork. A profile should only offer usable installed packs.
        wardrobe = sys.modules.get('app.wardrobe')
        if profile_id != 'version2' or wardrobe is None:
            return
        if not getattr(wardrobe.CharacterLoader, '_wardrobe_installed', False):
            return
        installed = {'default', *wardrobe._read_artwork()}
        selected = combo.currentData()
        blocked = combo.blockSignals(True)
        for index in reversed(range(combo.count())):
            if combo.itemData(index) not in installed:
                combo.removeItem(index)
        combo.setCurrentIndex(max(0, combo.findData(selected)))
        combo.blockSignals(blocked)

    def _select_profile(self, index):
        if index < 0:
            return
        self.profile_pages.setCurrentIndex(index)
        profile_id = self.profile_selector.itemData(index)
        # Compatibility for callers that inspect the currently edited settings.
        global_controls = {name: control for name, control in self.controls.items() if name in GLOBAL_FIELDS}
        editor = self.editors.get(profile_id)
        self.controls = dict(editor.controls) if editor is not None else {}
        self.controls.update(global_controls)

    def _assign(self, slot):
        identity = self.position_controls[slot].currentData()
        if identity is not None and not model_access.available(identity):
            self._sync_positions()
            return
        self._original.assign(slot, identity)
        self._sync_positions()

    def _set_position_enabled(self, slot, enabled):
        profile_id = self._original.positions[slot]
        if profile_id in self._installed and profile_id in self.enabled_controls:
            self.enabled_controls[profile_id].setChecked(enabled)
        self._sync_position_enabled()

    def _sync_position_enabled(self, _checked=False):
        for slot, checkbox in enumerate(self.position_enabled_controls):
            profile_id = self._original.positions[slot]
            profile_control = self.enabled_controls.get(profile_id)
            available = (profile_id in self._installed and profile_control is not None
                         and model_access.available(profile_id))
            blocked = checkbox.blockSignals(True)
            checkbox.setEnabled(available)
            checkbox.setChecked(available and profile_control.isChecked())
            checkbox.blockSignals(blocked)

    def _sync_positions(self):
        for slot, combo in enumerate(self.position_controls):
            blocked = combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(self._original.positions[slot])))
            combo.blockSignals(blocked)
        self._sync_position_enabled()
        for profile_id, button in self.telegram_buttons.items():
            assigned = profile_id in self._live_positions
            button.setEnabled(assigned)
            button.setToolTip('' if assigned else 'Сначала назначьте профиль на позицию и сохраните настройки.')

    def current_config(self):
        updated = deepcopy(self._original)
        for name in GLOBAL_FIELDS:
            if name in self.controls:
                setattr(updated, name, _read(self.controls[name], name))
        for profile_id, editor in self.editors.items():
            entry = updated.character_profiles[profile_id]
            for name in PROFILE_FIELDS:
                if name in editor.controls:
                    entry['settings'][name] = _read(editor.controls[name], name)
        for profile_id, enabled in self.enabled_controls.items():
            updated.character_profiles[profile_id]['enabled'] = enabled.isChecked()
        for profile_id, controls in self.monitor_controls.items():
            for name, control in controls.items():
                updated.character_profiles[profile_id]['settings'][name] = _read(control, name)
        return coerce_config(updated)

    def set_config(self, config):
        """Refresh live Telegram selection by identity without replacing drafts."""
        incoming = coerce_config(config)
        self._live_positions = list(incoming.positions)
        for profile_id, baseline in self._original.character_profiles.items():
            entry = incoming.character_profiles.get(profile_id)
            if entry is None:
                continue
            values = {name: entry['settings'][name] for name in TELEGRAM_FIELDS
                      if entry['settings'][name] != baseline['settings'][name]}
            editor = self.editors.get(profile_id)
            for name, value in values.items():
                baseline['settings'][name] = value
                if editor is not None:
                    _write(editor.controls[name], value)
            if editor is not None and values:
                editor._original = replace(editor._original, **values)
        self._sync_positions()

    def accept(self):
        try:
            updated = self.current_config()
            if self.save_handler is not None and not self.save_handler(updated):
                self.error_label.setText('Не удалось сохранить настройки. Проверьте данные и повторите попытку.')
                return
        except (ValueError, TypeError, OSError) as error:
            self.error_label.setText(f'Не удалось сохранить настройки: {error}')
            return
        self.config_saved.emit(updated)
        super().accept()


def install():
    import app.pet_controller as controller
    controller.SettingsDialog = ProfileSettingsDialog
