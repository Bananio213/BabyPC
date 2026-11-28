"""Native frozen Qt timer verification; injected only into the check executable."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
from PySide6.QtGui import QImage, QMouseEvent, QRegion
from PySide6.QtWidgets import QApplication
from app.config import Config
from app.models import State
from app.pet_controller import PetController
from app.physics import limits

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
application = QApplication(sys.argv[:1])
application.setQuitOnLastWindowClosed(False)
controller = PetController(Config(dual_enabled=True,speech_enabled=False,second_speech_enabled=False),
                           tray_enabled=False,telegram_autostart=False,seed=42)
root = Path(sys.executable).parent
report_path = root / 'verification' / 'native-reactions-report.json'
started = time.perf_counter()
checks = {}
reply_checks = {}
wall = os.environ.get('BABBY_QA_WALL')
broom_mode = wall == 'broom'
wall = wall if wall in ('cling_left', 'cling_right', 'run_left', 'run_right') else None
collision = bool(wall and wall.startswith('run_'))
for slot, pet in controller.companions.items():
    sim = pet.simulation
    sim.director.remaining = 10000
    sim.director.look_remaining = 10000
    if broom_mode:
        sim.command('broom')
    elif wall:
        if collision:
            left, right, _, _ = limits(sim.bounds, sim.geometry)
            direction = -1 if wall == 'run_left' else 1
            sim.girl.x = (left if direction < 0 else right) - direction * 8
            sim.command('run')
            sim._walk_direction = direction
        else:
            sim.command(wall)
    else:
        cursor = (sim.girl.x,sim.girl.y-60)
        pet.begin_drag(*cursor)
        pet.drag_to(cursor[0],cursor[1]-340)
    checks[slot] = dict(held=set(),travel=set(),climb=set(),hit=set(),punch=set(),slide=set(),fall=set(),impact=set(),angry=set(),broom=set(),dust=set(),padded=True,feet=True,complaint=False,released=False)

def digest(pixmap):
    im=pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    return hashlib.sha256(im.bits().tobytes()).hexdigest()

def sample():
    try:
        elapsed=time.perf_counter()-started
        for slot,pet in controller.companions.items():
            sim=pet.simulation
            check=checks[slot]
            sprite=pet.windows[id(sim.girl)]._pixmap
            if pet.players[id(sim.girl)].name.startswith('girl.broom_swing_'):
                check['broom'].add(digest(sprite))
                bounds = QRegion(sprite.mask()).boundingRect()
                check['padded'] &= (bounds.left() > 0 and bounds.top() > 0 and
                                    bounds.right() < sprite.width()-1 and bounds.bottom() < sprite.height()-1)
                check['feet'] &= abs(pet.windows[id(sim.girl)].y() + round(224 * pet.config.scale) - sim.girl.y) <= 1
                effect = getattr(pet, '_broom_effect', None)
                if effect and effect.isVisible():
                    check['dust'].add(digest(effect._pixmap))
            if slot not in reply_checks:
                window = pet.windows[id(sim.girl)]
                point = QPointF(window.x() + 30, window.y() + 30)
                before = sim.state, sim.girl.x, sim.girl.y
                for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
                    event = QMouseEvent(kind, QPointF(30, 30), point, Qt.MouseButton.LeftButton,
                                        Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
                                        Qt.KeyboardModifier.NoModifier)
                    (window.mousePressEvent if kind == QEvent.Type.MouseButtonPress else window.mouseReleaseEvent)(event)
                popup = getattr(pet, '_quick_reply', None)
                reply_checks[slot] = bool(popup and popup.isVisible() and not popup.send_button.isEnabled()
                                          and before == (sim.state, sim.girl.x, sim.girl.y))
                if popup:
                    popup.hide()
            phase = {'girl.run_loop': 'travel', 'girl.climb_wall': 'climb',
                     'girl.wall_hit': 'hit', 'girl.wall_punch': 'punch'}.get(sim.girl.animation)
            if phase:
                check[phase].add(digest(sprite))
            if sim.state in (State.CLING_LEFT, State.CLING_RIGHT) and sim.girl.animation == 'girl.slide_down':
                check['slide'].add(digest(sprite))
                check['complaint'] |= sim.reaction.text in ('Я соскальзываю! Держаться!', 'Ой-ой! Я сейчас упаду!')
            if sim.state==State.DRAGGED:
                check['held'].add(digest(sprite))
                check['complaint'] |= bool(sim.reaction.text)
                if elapsed>.75 and not check['released']:
                    sim.end_drag()
                    check['released']=True
            if sim.state==State.FALL:
                check['fall'].add(digest(sprite))
            if sim.reaction.impact_age<.9 and hasattr(pet,'_reaction_effect'):
                check['impact'].add(digest(pet._reaction_effect._pixmap))
            if pet.players[id(sim.girl)].name=='girl.angry':
                check['angry'].add(digest(sprite))
        if elapsed >= (12 if broom_mode else 5 if collision else 20 if wall else 6):
            sample_timer.stop()
            result={}
            for slot,check in checks.items():
                result[controller.companions[slot].config.character]={
                    key:len(value) if isinstance(value,set) else value for key,value in check.items()}
            if broom_mode:
                ok = all(c['broom'] >= 8 and c['dust'] >= 8 and c['padded'] and c['feet'] for c in result.values())
                ok &= all(p.simulation.scene is None and not getattr(p, '_broom_effect', None).isVisible()
                          for p in controller.companions.values())
            elif collision:
                ok = all(c['hit'] >= 4 and c['punch'] >= 4 for c in result.values())
            else:
                ok=all(c['slide' if wall else 'held']>=4 and c['fall']>=4 and c['impact']>=4 and c['angry']>=4 and c['complaint']
                       and (not wall or c['travel'] >= 2 and c['climb'] >= 4) for c in result.values())
            ok = ok and all(reply_checks.values()) and len(reply_checks) == len(checks)
            report_path.write_text(json.dumps(dict(ok=ok,quick_reply=reply_checks,scenario='broom' if broom_mode else wall or 'held',frozen=bool(getattr(sys,'frozen',False)),
                                                  characters=result),ensure_ascii=False,indent=2),encoding='utf8')
            controller.quit()
    except Exception as error:
        report_path.write_text(json.dumps(dict(ok=False,error=repr(error)),indent=2),encoding='utf8')
        controller.quit()

sample_timer=QTimer()
sample_timer.timeout.connect(sample)
sample_timer.start(30)
QTimer.singleShot(15000 if broom_mode else 23000 if wall and not collision else 9000,controller.quit)
application.exec()
sys.exit(0)
