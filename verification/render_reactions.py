"""Capture the actual companion render at normal scale for visual QA."""
import importlib.util
from pathlib import Path
import sys
from PIL import Image, ImageDraw
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_mouse_hold import CharacterLoader, Config, PetController, QApplication, ROOT, State
spec=importlib.util.spec_from_file_location('reaction_extension',ROOT/'app/reactions.py')
module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module);module.install()
application=QApplication.instance() or QApplication([])
canvas=Image.new('RGB',(1400,460),'#52606b');draw=ImageDraw.Draw(canvas)
for row,character in enumerate(('classic','version2')):
 controller=PetController(Config(character=character,speech_enabled=False),tray_enabled=False,telegram_autostart=False,seed=42)
 controller.timer.stop();pet=controller.companions[0];sim=pet.simulation
 previews=[]
 for name in ['girl.idle_front','girl.dragged_by_cursor','girl.angry']:
  previews.append((name,pet.loader.frame(name,1)))
 pet.command('pigeon')
 for count in (1,2,3):
  for bird in sim.pigeons:bird.set_mode('ground')
  while len(sim.pigeons)<count:
   from app.entities.pigeon import create_pigeon
   bird=create_pigeon(sim.girl.x,sim.girl.y,len(sim.pigeons)%3)
   sim.pigeons.append(bird);sim.actors.append(bird.actor)
  for bird in sim.pigeons[:count]:bird.set_mode('held')
  sim.scene=None;sim._set(State.HOLD_PIGEON)
  sim.girl.animation=['girl.hold_one_pigeon','girl.hold_two_pigeons','girl.hold_three_pigeons'][count-1]
  pet.render(.01)
  previews.append((f'Own hands: {count} pigeon(s)',pet.windows[id(sim.girl)]._pixmap))
 base=pet.loader.frame('girl.fall_loop')
 previews.append(('Tumble 120 degrees',module.tumble_pixmap(base,120)))
 for col,(name,pixmap) in enumerate(previews):
  path=ROOT/'verification'/f'qa-{character}-{col}.png';pixmap.save(str(path))
  im=Image.open(path).convert('RGBA');canvas.paste(im,(col*200,row*230),im)
  draw.text((col*200+5,row*230+175),name.removeprefix('girl.'),fill='white')
 controller.quit();application.processEvents()
canvas.save(ROOT/'verification'/'reactions-visual-qa.png')
cloud=Image.new('RGB',(1000,240),'#52606b')
for row,character in enumerate(('classic','version2')):
 for col,phase in enumerate((0,6,12,18,24)):
  p=ROOT/'verification'/f'cloud-{row}-{phase}.png';module.impact_pixmap(character,1,phase,700).save(str(p))
  im=Image.open(p).convert('RGBA');cloud.paste(im,(col*200,row*120),im)
cloud.save(ROOT/'verification'/'impact-visual-qa.png')

