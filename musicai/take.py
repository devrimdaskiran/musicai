"""Kayıt işi.

python -m musicai.take record <tag> : out/song.json'daki şarkıyı bir kez söyletir ve dinler -> out/take/<tag>.wav/.json
take / listen                       : bunun alt süreçleri (iş bitince bellek tamamen boşalsın diye ayrı)
"""
import json
import logging
import sys
from pathlib import Path


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if sys.argv[1] == "record":
        from . import music
        bundle = json.loads(Path("out/song.json").read_text(encoding="utf-8"))
        return music.record(bundle["song"], Path("out/take"), sys.argv[2])
    job, spec = sys.argv[1], json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    if job == "take":
        from . import music
        out = str(music.generate(spec["song"], Path(spec["out"]), seed=spec["song"].get("seed", -1)))
    else:
        from . import listen
        out = json.dumps(listen.score(Path(spec["wav"]), spec["song"]["lyrics"]), ensure_ascii=False)
    Path(spec["result"]).write_text(out, encoding="utf-8")


if __name__ == "__main__":
    main()
