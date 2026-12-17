#!/usr/bin/env python3
"""ACE-Step worker: loads the models once and renders many songs. Run with the ACE-Step venv python
(FourierMusic/engines/ACE-Step-1.5/.venv/bin/python). Called by render_song.py; reuses ace_render.song_prompt.

usage: _ace_worker.py jobs.json            jobs: {"model", "lm", "jobs": [{"id", "fms", "out", "seed": int|null}]}
       _ace_worker.py --check              only verify the ACE-Step imports resolve
Prints one JSON line per job: {"id", "ok": bool, "out"|"error"}.
"""
import json
import os
import shutil
import sys
import traceback
from pathlib import Path

FM = Path(os.environ.get("FOURIER_MUSIC", Path.home() / "ai" / "FourierMusic"))
ACE = FM / "engines" / "ACE-Step-1.5"
ACE_MIN_SECONDS = 10   # ACE-Step accepts 10..600 s; jingles shorter than this are rendered at 10 s and trimmed by render_song.py
sys.path[:0] = [str(FM), str(ACE)]


def main():
    import ace_render
    from acestep.handler import AceStepHandler
    from acestep.inference import GenerationConfig, GenerationParams, generate_music
    from acestep.llm_inference import LLMHandler
    if sys.argv[1] == "--check":
        print("ace imports ok")
        return
    spec = json.load(open(sys.argv[1]))
    dit, llm = AceStepHandler(), LLMHandler()
    dit.initialize_service(project_root=str(ACE), config_path=spec.get("model", "acestep-v15-turbo"), device="cuda")
    llm.initialize(checkpoint_dir=str(ACE / "checkpoints"), lm_model_path=spec.get("lm", "acestep-5Hz-lm-1.7B"),
                   backend="pt", device="cuda")
    for job in spec["jobs"]:
        try:
            caption, lyrics, bpm, seconds, seed = ace_render.song_prompt(Path(job["fms"]).read_text())
            if job.get("seed") is not None:
                seed = job["seed"]
            params = GenerationParams(caption=caption, lyrics=lyrics, bpm=int(round(bpm)), duration=max(ACE_MIN_SECONDS, round(seconds)),
                                      seed=seed)
            config = GenerationConfig(batch_size=1, audio_format="flac", use_random_seed=False)
            save_dir = Path(job["out"]).parent / "ace_out"
            result = generate_music(dit, llm, params, config, save_dir=str(save_dir))
            if not result.success:
                raise RuntimeError(f"generation failed: {result}")
            shutil.move(result.audios[0]["path"], job["out"])
            print(json.dumps({"id": job["id"], "ok": True, "out": job["out"], "seed": seed}), flush=True)
        except Exception as e:  # noqa: BLE001  keep going with the other songs
            traceback.print_exc()
            print(json.dumps({"id": job["id"], "ok": False, "error": str(e)}), flush=True)


if __name__ == "__main__":
    main()
