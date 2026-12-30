"""How the voice sounds. Chosen by ear.

There was a big, deep one to choose as well, until 0.8.6: hard to understand in German and in English.
"""

# Pitch, speed, comb delay, modulation frequency and strength, by language: the voices under it differ. Picked by ear out of six each.
VOICES = {"de": dict(pitch=1.28, speed=0.92, comb_ms=2.5, ring_hz=45, mix=0.22),
          "en": dict(pitch=1.18, speed=0.98, comb_ms=4, ring_hz=45, mix=0.18)}

# For a big entrance in the tour: deeper, slower, louder, and the last syllable echoes. More echo made it unintelligible.
STYLES = {"grand": dict(pitch=0.80, comb_ms=9, ring_hz=32, mix=0.25)}
GRAND_GAIN, ECHO_S = 1.3, 0.34
