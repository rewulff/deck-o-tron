"""The two voices, apart from the code that makes them: the menu needs their names before numpy has been fetched."""

# Pitch, speed, comb delay, modulation frequency and strength. Both were chosen by ear.
EFFECTS = {
    "small": dict(pitch=1.28, speed=0.92, comb_ms=4, ring_hz=45, mix=0.30),
    "big": dict(pitch=0.84, speed=1.25, comb_ms=9, ring_hz=35, mix=0.35),
}

# For a big entrance, whichever voice is chosen: deeper, slower, louder, and the last syllable echoes. More echo made it unintelligible.
STYLES = {"grand": dict(pitch=0.80, comb_ms=9, ring_hz=32, mix=0.25)}
GRAND_GAIN, ECHO_S = 1.3, 0.34
