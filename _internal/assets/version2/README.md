# Version2: curly-haired girl with glasses

The original ten `version2/*.png` files are untouched. `sprites/` contains exact
copies with readable names; `data/character_v2.json` records SHA-256 provenance.
`python tools/build_v2_assets.py` reproduces the manually selected irregular
rectangles and transparent cutouts. It reuses the existing Pillow-only alpha
cleanup and masks the drawn white mouse pointers from cursor interactions.

Default uses the black hoodie, pale trousers and glasses throughout its motion,
edge, cursor, activity and emotion drawings. Every classic `girl.*` name resolves
to version2 art; unsupported semantic actions have explicit aliases. Girl pigeon
holding composites are absent: those states use sitting/reaching poses while the
simulation displays the separate pigeon. Broom motions other than the supplied
single sweep use named aliases. Torso-only emotion and mouth portraits retain
their original artwork. Edge drawings include their supplied bars. Some cursor
graphics overlap reaction effects; masking removes those covered pieces too.

The 12 `outfit_01` through `outfit_12` presets are **static outfits**. Each uses its
exact supplied front pose for every girl animation name. They move with physics
but have no pose animation. This avoids silently changing clothing when walking
or showing a reaction. `default` remains the full animation preset. The catalog
and settings labels explicitly distinguish these modes.

Girl canvases are now prepared 200x160 images with feet at (100,160), standing
height around 120px, and explicit frame durations. Chaser/guard canvases remain
100x140; pigeon canvases 64x64, boss 220x160.
The foot anchor is always the bottom center. Nearest-neighbor scaling and
reviewed drawing-family scales preserve sharp pixels without clip-wide auto-fit.
Curated fixed canvases are in normalized/ and all selected frames in qa_curated/.
Unsafe mixed-pose loops and torso-only body reactions have clean static full-body
fallbacks. Original portrait art is preserved as explicitly named portrait clips.
talk_start/talk_loop/talk_end share the neutral full body; sticker_hold uses one
clean complete raised-hands drawing. embedded_props marks baked artwork.

All ten sheets are used, including outfit, mouth portrait, bird, props and NPC
sheets. Supplied NPC sheets mostly contain run poses; idle/reach/tired/collapse
names are explicit run aliases. No female guard art is supplied, so her NPC alias
uses the provided guard. Light and white pigeons have their own idle image;
moving/effect actions reuse the gray pigeon. Existing classic props without a
version2 counterpart remain shared. The girl never falls back to classic art.

`qa/all_frames_*.jpg` displays every concrete frame, not only each first frame.
`qa/normal_postures.png` renders actual normalized runtime canvases and outfits.
`CharacterLoader.select(character, preset)` and `reload()` replace state only
after the new manifests and aliases validate; each companion owns its loader.
