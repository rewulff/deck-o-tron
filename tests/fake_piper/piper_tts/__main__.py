"""Stands in for Piper's command line: one WAV per input line, reported on stderr like the original."""
import argparse
import logging
import os
import sys
import wave
from pathlib import Path

parser = argparse.ArgumentParser()
for name in ("--model", "--output-dir", "--length-scale"):
    parser.add_argument(name)
args = parser.parse_args()
logging.basicConfig(level=logging.INFO)
logging.info("loading")
for n, line in enumerate(sys.stdin):
    line = line.strip()
    if not line:
        continue
    if line == "die":
        sys.exit(3)
    path = Path(args.output_dir) / f"{n}.wav"
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, 1000, 0, "NONE", ""))
        # what a test can recognise: length of the text, speed, process
        w.writeframes(b"".join(v.to_bytes(2, "little") for v in (9000, len(line), round(float(args.length_scale) * 1000), os.getpid() % 30000)))
    logging.info("Wrote %s", path)
