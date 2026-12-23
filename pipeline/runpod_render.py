#!/usr/bin/env python3
"""Render the music test on rented Runpod GPUs instead of this PC. Costs real money: `up` needs --yes.

  runpod_render.py check                                   key, credit, GPU prices and stock (free)
  runpod_render.py up --pods 1 --songs 5 --max-hours 1 --yes     rent pods, send each its share of the unfinished songs
  runpod_render.py sync                                    fetch finished songs until every pod is done, then delete the pods
  runpod_render.py status                                  pods, progress, cost per hour
  runpod_render.py down                                    fetch what is finished, then delete every pod we made

API key: ~/.config/runpod/key (chmod 600). Never printed, never sent to the pods.
Safety: only pods recorded in build/yue2/pods.json are ever touched; each pod stops itself when its share is done or after
--max-hours, even if this PC is off. A stopped pod keeps its songs (small disk fee) until `sync` or `down` deletes it.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import render_yue2 as Y  # noqa: E402
from srs_common import PROJECT, ensure_main_venv  # noqa: E402

CTL = PROJECT / ".cache/yue2/bin/runpodctl"
KEY_FILE = Path.home() / ".config/runpod/key"
SSH_KEY = PROJECT / ".cache/yue2/runpod_ssh"
KNOWN = PROJECT / ".cache/yue2/runpod_known_hosts"
PODS = Y.OUT / "pods.json"
INCOMING = Y.OUT / "incoming"
IMAGE = "runpod/pytorch:3.1.1-cu1290-torch2130-ubuntu2404"
CUDA = "12.9"
DISK_GB = 70                  # models 24, ComfyUI 5, songs about 26 MB each
SECONDS_PER_SONG = {"NVIDIA RTX A5000": 145, "NVIDIA GeForce RTX 3090": 120, "NVIDIA GeForce RTX 4090": 70}   # estimates
SEND = ["pipeline/pod_setup.sh", "pipeline/pod_worker.py", "pipeline/render_yue2.py", "pipeline/render_song.py",
        "pipeline/srs_common.py", "pipeline/srs_formats.py"]
HF = "https://huggingface.co/Comfy-Org/"
ACE = HF + "ace_step_1.5_ComfyUI_files/resolve/main/split_files/"
MODELS = f"""\
96fe199377309001ed8cd26a944baeee8cc31a20ba7c36d1d3c0a7e1f4149db6 checkpoints/yue2_3b_int8_convrot.safetensors {HF}YuE2/resolve/main/checkpoints/yue2_3b_int8_convrot.safetensors
5fd960ce3df281e3f3a889d174584d88f96247711480cf96377b12d7e8b6adc5 audio_encoders/sheetsage2_bf16.safetensors {HF}YuE2/resolve/main/audio_encoders/sheetsage2_bf16.safetensors
3c05ae268353b3540fb1fd7db4fd77ffbda9802ec641b624e15648e030ecf3ce diffusion_models/acestep_v1.5_xl_sft_bf16.safetensors {ACE}diffusion_models/acestep_v1.5_xl_sft_bf16.safetensors
fd4590c82153b8ddb67e15a2e7aaa8afa8b83a858c8a9b82a4831063156aa7a7 text_encoders/qwen_0.6b_ace15.safetensors {ACE}text_encoders/qwen_0.6b_ace15.safetensors
ffe5ffb855086c2ab55e467e9859fb01894781020a0376484dd19de166b79873 text_encoders/qwen_4b_ace15.safetensors {ACE}text_encoders/qwen_4b_ace15.safetensors
6de92e3a862acd287e08b024ac90f0783a8635451b728721a33ff03565bcb2bb vae/ace_1.5_vae.safetensors {ACE}vae/ace_1.5_vae.safetensors
"""


def ctl(*args, check=True):
    if not KEY_FILE.exists():
        sys.exit(f"no API key: save it in {KEY_FILE} (chmod 600)")
    r = subprocess.run([str(CTL), *args, "--output", "json"], capture_output=True, text=True,
                       env=dict(os.environ, RUNPOD_API_KEY=KEY_FILE.read_text().strip()))
    if r.returncode:
        if check:
            raise RuntimeError(f"runpodctl {" ".join(args[:2])}: {(r.stderr or r.stdout).strip()[:600]}")
        return None
    return json.loads(r.stdout) if r.stdout.strip() else {}


def load_pods():
    return json.loads(PODS.read_text()) if PODS.exists() else {}


def address(pid):
    """(host, port) once the pod's SSH port is public, else None."""
    info = ctl("ssh", "info", pid, check=False)
    m = re.search(r"root@([\w.\-]+)[^\"]*?-p (\d+)", json.dumps(info or {}))
    return (m[1], m[2]) if m else None


def ssh_opts(port):
    return ["-i", str(SSH_KEY), "-p", port, "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={KNOWN}", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=20", "-o", "BatchMode=yes"]


def ssh(addr, cmd, check=True):
    return subprocess.run(["ssh", *ssh_opts(addr[1]), f"root@{addr[0]}", cmd], capture_output=True, text=True, check=check).stdout


def rsync(addr, src, dst, *extra):
    subprocess.run(["rsync", "-a", *extra, "-e", " ".join(["ssh", *ssh_opts(addr[1])]), *src, dst], check=True)


def is_done(sid):
    return (Y.OUT / "songs" / sid / "info.json").exists()


def check(a):
    u = ctl("user", check=False)
    print({k: v for k, v in u.items() if re.search("balance|spend|limit", k, re.I)} if u else "balance: key may not read it")
    for g in ctl("gpu", "list"):
        if g.get("memoryInGb") == 24:
            print(f"{g['gpuId']:32} secure ${g.get('securePricePerHr')}/h  community ${g.get('communityPricePerHr')}/h  "
                  f"stock {g.get('stockStatus')}")


def up(a):
    if subprocess.run(["systemctl", "--user", "is-active", "-q", "lhr-yue2-render"]).returncode == 0 and not a.songs:
        sys.exit("this PC is still rendering; stop it first: systemctl --user stop lhr-yue2-render")
    pods = load_pods()
    taken = {s for p in pods.values() for s in p["songs"]}
    todo = [s for s in Y.load_songs(set()) if not is_done(s["id"]) and s["id"] not in taken]
    if a.songs:
        todo = todo[-a.songs:]           # from the far end, so a trial never collides with this PC's queue
    for s in todo:
        s["path"] = s["path"].name
    gpu = next((g for g in ctl("gpu", "list") if g["gpuId"] == a.gpu), None)
    price = gpu and gpu.get(f"{a.cloud}PricePerHr")
    if not price:
        sys.exit(f"{a.gpu} is not available on {a.cloud} cloud right now, see: runpod_render.py check")
    hours = len(todo) * SECONDS_PER_SONG.get(a.gpu, 120) / 3600 + 0.3 * a.pods
    print(f"{len(todo)} songs on {a.pods} x {a.gpu} at ${price}/h ({a.cloud} cloud): about {hours / a.pods:.1f} h, ${hours * price:.2f} "
          f"(never more than ${a.pods * a.max_hours * price:.2f}: every pod stops after {a.max_hours} h)")
    if not a.yes:
        sys.exit("nothing rented; add --yes to go ahead")
    if not SSH_KEY.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "lhr-runpod", "-f", str(SSH_KEY)], check=True)
    pub = SSH_KEY.with_suffix(".pub").read_text().strip()
    new = []
    for i in range(a.pods):
        p = ctl("pod", "create", "--name", f"lhr-music-{len(pods) + 1}", "--image", IMAGE, "--gpu-id", a.gpu,
                "--cloud-type", a.cloud.upper(), "--container-disk-in-gb", "20", "--volume-in-gb", str(DISK_GB),
                "--volume-mount-path", "/workspace", "--ports", "22/tcp", "--min-cuda-version", CUDA,
                "--env", json.dumps({"PUBLIC_KEY": pub, "SSH_PUBLIC_KEY": pub}))
        pods[p["id"]] = {"songs": [s["id"] for s in todo[i::a.pods]], "price": p.get("costPerHr", price),
                         "created": time.time(), "started": False}
        Y.write_json(PODS, pods)         # recorded at once, so `down` can always find it
        print("rented", p["id"], f"${pods[p['id']]['price']}/h", flush=True)
        new.append((p["id"], todo[i::a.pods]))
    for pid, jobs in new:
        launch(pid, jobs, pods, a.max_hours)


def launch(pid, jobs, pods, max_hours):
    for _ in range(90):
        addr = address(pid)
        if addr and subprocess.run(["ssh", *ssh_opts(addr[1]), f"root@{addr[0]}", "true"], capture_output=True).returncode == 0:
            break
        time.sleep(10)
    else:
        print(f"{pid}: not reachable after 15 min, deleting it")
        ctl("pod", "delete", pid)
        pods.pop(pid)
        Y.write_json(PODS, pods)
        return
    ssh(addr, "mkdir -p /workspace/lhr/pipeline; command -v rsync >/dev/null || (apt-get update -qq && apt-get install -y -qq rsync) >/dev/null 2>&1")
    box = Y.OUT / f"send_{pid}"
    box.mkdir(exist_ok=True)
    (box / "jobs.json").write_text(json.dumps(jobs))
    (box / "models.txt").write_text(MODELS)
    rsync(addr, [str(PROJECT / f) for f in SEND], f"root@{addr[0]}:/workspace/lhr/pipeline/")
    rsync(addr, [str(box / "jobs.json"), str(box / "models.txt")], f"root@{addr[0]}:/workspace/lhr/")
    shutil.rmtree(box)
    ssh(addr, f"cd /workspace/lhr && setsid nohup bash pipeline/pod_setup.sh {pid} {max_hours} > worker.log 2>&1 < /dev/null &")
    pods[pid]["started"] = True
    Y.write_json(PODS, pods)
    print(f"{pid}: started with {len(jobs)} songs", flush=True)


def take_in(folder, songs):
    """A fetched song -> the same local processing, loudness and page entry as songs rendered here."""
    import render_song
    job = json.loads((folder / "job.json").read_text())
    words = json.loads((folder / "words.json").read_text())
    render_song.transcribe = lambda *_: words          # already done on the pod
    Y.finish(songs[job["id"]], {"save_final": folder / "render.flac", "save_step1": folder / "step1.ogg"}, job["gen_s"])
    shutil.rmtree(folder)


def fetch(pid, songs):
    """-> (pod state word or None if unreachable, songs taken in now)"""
    addr = address(pid)
    if not addr:
        return None, 0
    try:
        state, _, names = ssh(addr, "cd /workspace/lhr; cat state 2>/dev/null || echo setup; echo --; ls out 2>/dev/null; true").partition("--")
        ready = [n for n in names.split() if n in songs and not is_done(n)]
        n = 0
        for sid in ready:
            dst = INCOMING / sid
            dst.mkdir(parents=True, exist_ok=True)
            rsync(addr, [f"root@{addr[0]}:/workspace/lhr/out/{sid}/"], f"{dst}/", "--partial")
            take_in(dst, songs)
            n += 1
        return state.strip(), n
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"{pid}: {e.__class__.__name__}, will try again", flush=True)
        return None, 0


def sync(a, once=False):
    songs = {s["id"]: s for s in Y.load_songs(set())}
    while pods := load_pods():
        for pid, p in list(pods.items()):
            state, n = fetch(pid, songs)
            left = [s for s in p["songs"] if not is_done(s)]
            if n:
                print(f"{time.strftime('%H:%M')} {pid}: {len(p['songs']) - len(left)}/{len(p['songs'])}", flush=True)
            info = ctl("pod", "get", pid, check=False) or {}
            if state == "ended" or not left:
                ctl("pod", "delete", pid)
                pods.pop(pid)
                Y.write_json(PODS, pods)
                print(f"{pid}: deleted, {len(left)} of its songs did not finish", flush=True)
            elif info.get("runtimeStatus") == "stopped":
                print(f"{pid}: stopped with {len(left)} songs not fetched; starting it to collect them is up to you "
                      f"(runpodctl pod start {pid}), or run `down --discard`", flush=True)
        if once:
            return
        busy = sum(not is_done(s) for p in pods.values() for s in p["songs"])
        done = sum(map(is_done, songs))
        Y.set_state(state="rendering" if pods else "stopped", message=f"on {len(pods)} rented GPU(s)" if pods else "",
                    current={"id": "", "title": f"{busy} songs on {len(pods)} rented GPU(s)", "genre": "", "stage": "",
                             "started": min(p["created"] for p in pods.values())} if pods else None,
                    done=done, total=len(songs))
        if pods:
            time.sleep(30)


def status(a):
    for pid, p in load_pods().items():
        i = ctl("pod", "get", pid, check=False) or {}
        h = (time.time() - p["created"]) / 3600
        print(f"{pid}: {i.get('runtimeStatus', 'gone')}  {sum(map(is_done, p['songs']))}/{len(p['songs'])} fetched  "
              f"${p['price']}/h, at most ${h * p['price']:.2f} so far")
        if a.log and (addr := address(pid)):
            print(ssh(addr, "tail -n 15 /workspace/lhr/worker.log; cat /workspace/lhr/state", check=False))


def down(a):
    if not a.discard:
        sync(a, once=True)
    for pid in list(pods := load_pods()):
        ctl("pod", "delete", pid)
        pods.pop(pid)
        Y.write_json(PODS, pods)
        print("deleted", pid)


def main():
    ensure_main_venv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    p = sub.add_parser("up")
    p.add_argument("--pods", type=int, required=True)
    p.add_argument("--songs", type=int, help="only this many songs (a trial)")
    p.add_argument("--gpu", default="NVIDIA GeForce RTX 4090")
    p.add_argument("--cloud", choices=["secure", "community"], default="community",
                   help="community is cheaper, but a machine may have no public address; it is then deleted again")
    p.add_argument("--max-hours", type=float, required=True, help="every pod stops itself after this long")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("sync")
    sub.add_parser("status").add_argument("--log", action="store_true")
    sub.add_parser("down").add_argument("--discard", action="store_true", help="do not fetch finished songs first")
    a = ap.parse_args()
    {"check": check, "up": up, "sync": sync, "status": status, "down": down}[a.cmd](a)


if __name__ == "__main__":
    main()
