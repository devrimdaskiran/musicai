"""music.best_take'in alt süreci: tek iş yapar (söylet ya da dinle), sonucu dosyaya yazar ve belleği bırakır."""
import json
import logging
import sys
from pathlib import Path


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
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
