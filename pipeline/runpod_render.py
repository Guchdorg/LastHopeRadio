#!/usr/bin/env python3
"""Render the music test on rented Runpod GPUs instead of this PC. Costs real money: `up` needs --yes.

  runpod_render.py check                                   key, credit, GPU prices and stock (free)
  runpod_render.py up --pods 1 --songs 5 --max-hours 1 --yes     rent pods, send each its share of the unfinished songs
  runpod_render.py scale --pods 4 --cloud secure --max-hours 10 --yes    grow to 4 pods and share all unfinished songs
  runpod_render.py sync                                    fetch finished songs until every pod is done, then delete the pods
  runpod_render.py status                                  pods, progress, cost per hour
  runpod_render.py down                                    fetch what is finished, then delete every pod we made

API key: ~/.config/runpod/key (chmod 600). Never printed, never sent to the pods.
Safety: only pods recorded in build/yue2/pods.json are ever touched; each pod stops itself when its share is done or after
--max-hours, even if this PC is off. A stopped pod keeps its songs (small disk fee) until `sync` or `down` deletes it.
"""
import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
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
DISK_GB = 50                  # models 24, ComfyUI 5, songs about 26 MB each (a quarter of the set: 12)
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


def change_pods(fn):
    """Read, change and write pods.json under a lock (sync and scale run at the same time)."""
    with open(Y.OUT / "pods.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pods = load_pods()
        fn(pods)
        Y.write_json(PODS, pods)
    return pods


def address(pid):
    """(host, port) once the pod's SSH port is public, else None."""
    d = (pod_info(pid).get("ssh") or {}).get("direct") or {}
    return (d["host"], str(d["port"])) if d.get("host") and d.get("port") else None


def pod_info(pid):
    """The pod as REST v2 sees it ({} when gone). runpodctl's own ssh info / runtimeStatus fail with a restricted key."""
    req = urllib.request.Request(f"https://api.runpod.io/v2/pods/{pid}", headers={
        "Authorization": "Bearer " + KEY_FILE.read_text().strip(), "User-Agent": "curl/8"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except (OSError, ValueError):
        return {}


def ssh_opts(port):
    return ["-i", str(SSH_KEY), "-p", port, "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={KNOWN}", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=20", "-o", "BatchMode=yes"]


def ssh(addr, cmd, check=True):
    return subprocess.run(["ssh", *ssh_opts(addr[1]), f"root@{addr[0]}", cmd], capture_output=True, text=True, check=check).stdout


def rsync(addr, src, dst, *extra):
    subprocess.run(["rsync", "-rlt", *extra, "-e", " ".join(["ssh", *ssh_opts(addr[1])]), *src, dst], check=True)


def pc_rendering():
    return subprocess.run(["systemctl", "--user", "is-active", "-q", "lhr-yue2-render"]).returncode == 0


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
    if pc_rendering() and not a.songs:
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
                "--volume-mount-path", "/workspace", "--ports", "22/tcp", "--min-cuda-version", a.min_cuda,
                "--env", json.dumps({"PUBLIC_KEY": pub, "SSH_PUBLIC_KEY": pub}))
        if p.get("costPerHr") and p["costPerHr"] > price * 1.1:      # never pay more than was announced
            ctl("pod", "delete", p["id"])
            sys.exit(f"pod costs ${p['costPerHr']}/h instead of ${price}/h; deleted it")
        pods[p["id"]] = {"songs": [s["id"] for s in todo[i::a.pods]], "price": p.get("costPerHr", price),
                         "created": time.time(), "started": False}
        Y.write_json(PODS, pods)         # recorded at once, so `down` can always find it
        print("rented", p["id"], f"${pods[p['id']]['price']}/h", flush=True)
        new.append((p["id"], todo[i::a.pods]))
    for pid, jobs in new:
        launch(pid, jobs, pods, a.max_hours)


def launch(pid, jobs, pods, max_hours):
    for _ in range(120):
        addr = address(pid)
        if addr and subprocess.run(["ssh", *ssh_opts(addr[1]), f"root@{addr[0]}", "true"], capture_output=True).returncode == 0:
            break
        time.sleep(10)
    else:
        print(f"{pid}: not reachable after 20 min, deleting it")
        ctl("pod", "delete", pid)
        change_pods(lambda p: p.pop(pid))
        return
    ssh(addr, "mkdir -p /workspace/lhr/pipeline; command -v rsync >/dev/null || (apt-get update -qq && apt-get install -y -qq rsync) >/dev/null 2>&1")
    box = Y.OUT / f"send_{pid}"
    box.mkdir(exist_ok=True)
    (box / "jobs.json").write_text(json.dumps(jobs))
    (box / "models.txt").write_text(MODELS)
    rsync(addr, [str(PROJECT / f) for f in SEND], f"root@{addr[0]}:/workspace/lhr/pipeline/")
    rsync(addr, [str(box / "jobs.json"), str(box / "models.txt")], f"root@{addr[0]}:/workspace/lhr/")
    shutil.rmtree(box)
    ssh(addr, f"(cd /workspace/lhr; exec setsid nohup bash pipeline/pod_setup.sh {pid} {max_hours}) "
              "> /workspace/lhr/worker.log 2>&1 < /dev/null &")
    change_pods(lambda p: p[pid].update(started=True))
    print(f"{pid}: started with {len(jobs)} songs", flush=True)


def push(pid, jobs, max_hours=None):
    """Give a running pod a new song list (and time limit); it picks them up at its next song."""
    addr = address(pid)
    box = Y.OUT / f"send_{pid}"
    box.mkdir(exist_ok=True)
    (box / "jobs.json").write_text(json.dumps(jobs))
    if max_hours:
        (box / "deadline").write_text(str(int(time.time() + max_hours * 3600)))
    rsync(addr, [str(f) for f in box.iterdir()], f"root@{addr[0]}:/workspace/lhr/")
    shutil.rmtree(box)
    print(f"{pid}: now has {len(jobs)} songs", flush=True)


def spread(lists, everything):
    """{pod: [ids]} -> the same with finished songs dropped, unassigned ones added and the lengths evened out. Songs only
    ever move from the end of a list, never the ones a pod is about to render, so nothing is rendered twice."""
    left = [i for i in everything if not is_done(i)]
    ok, seen, out = set(left), set(), {}
    for pid, ids in lists.items():
        out[pid] = [i for i in ids if i in ok and i not in seen]
        seen.update(out[pid])
    for i in left:
        if i not in seen:
            min(out.values(), key=len).append(i)
    while len(big := max(out.values(), key=len)) - len(small := min(out.values(), key=len)) > 6:
        small.append(big.pop())
    return out


def reshare(songs):
    """Drop what this PC finished from the pods' lists and even them out."""
    lists = {k: p["songs"] for k, p in load_pods().items() if p["started"]}
    new = spread(lists, list(reversed(songs)))
    if sum(map(len, new.values())) < 8 * len(new):        # nearly finished: let every pod end its own list
        return
    for pid, ids in new.items():
        try:
            push(pid, [dict(songs[i], path=songs[i]["path"].name) for i in ids])
        except (subprocess.CalledProcessError, OSError, TypeError) as e:
            print(f"{pid}: no new list ({e.__class__.__name__})", flush=True)
            continue
        change_pods(lambda p: p[pid].update(songs=ids) if pid in p else None)


def scale(a):
    """This PC may keep rendering: it works from the front of the list, the pods from the back. After stopping it, run
    again with --share so the pods skip what it finished."""
    price = next((g.get(f"{a.cloud}PricePerHr") for g in ctl("gpu", "list") if g["gpuId"] == a.gpu), None)
    have = load_pods()
    want = a.pods - len(have)
    todo = [dict(s, path=s["path"].name) for s in Y.load_songs(set()) if not is_done(s["id"])][::-1]
    print(f"{len(todo)} songs, {len(have)} pods running, {want} more wanted: {a.gpu} at ${price}/h ({a.cloud})")
    if want > 0 and not price:
        print("none in stock")
        want = 0
    if not a.yes:
        sys.exit("nothing rented; add --yes to go ahead")
    new = []
    for _ in range(max(0, want)):
        try:
            new.append(rent(a, price))
        except RuntimeError as e:
            print(str(e)[:200], flush=True)
            break
    if not new and not a.share:
        return
    pods = load_pods()
    by_id = {t["id"]: t for t in todo}
    shares = {k: [by_id[i] for i in v if i in by_id] for k, v in spread({k: p["songs"] for k, p in pods.items()}, list(by_id)).items()}
    change_pods(lambda p: [p[k].update(songs=[s["id"] for s in v]) for k, v in shares.items()])
    for pid in pods:
        if pid not in new:
            push(pid, shares[pid], a.max_hours)
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda pid: launch(pid, shares[pid], None, a.max_hours), new))


def rent(a, price):
    pub = SSH_KEY.with_suffix(".pub").read_text().strip()
    p = ctl("pod", "create", "--name", f"lhr-music-{int(time.time()) % 100000}", "--image", IMAGE, "--gpu-id", a.gpu,
            "--cloud-type", a.cloud.upper(), "--container-disk-in-gb", "20", "--volume-in-gb", str(DISK_GB),
            "--volume-mount-path", "/workspace", "--ports", "22/tcp", "--min-cuda-version", a.min_cuda,
            "--env", json.dumps({"PUBLIC_KEY": pub, "SSH_PUBLIC_KEY": pub}))
    change_pods(lambda d: d.update({p["id"]: {"songs": [], "price": p.get("costPerHr", price), "created": time.time(),
                                              "started": False}}))
    if p.get("costPerHr") and p["costPerHr"] > price * 1.1:      # never pay more than was announced
        ctl("pod", "delete", p["id"])
        change_pods(lambda d: d.pop(p["id"]))
        raise RuntimeError(f"pod costs ${p['costPerHr']}/h instead of ${price}/h; deleted it")
    print("rented", p["id"], f"${p.get('costPerHr', price)}/h", flush=True)
    return p["id"]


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
    shared = time.time()
    while pods := load_pods():
        if not once and time.time() - shared > 900 and all(p["started"] for p in pods.values()):
            shared = time.time()
            reshare(songs)
            pods = load_pods()
        for pid, p in list(pods.items()):
            state, n = fetch(pid, songs)
            p = load_pods().get(pid, p)            # scale may have given it more songs meanwhile
            left = [s for s in p["songs"] if not is_done(s)]
            if n:
                print(f"{time.strftime('%H:%M')} {pid}: {len(p['songs']) - len(left)}/{len(p['songs'])}", flush=True)
            info = pod_info(pid)
            if state == "ended" or not left:
                ctl("pod", "delete", pid)
                pods = change_pods(lambda d: d.pop(pid, None))
                print(f"{pid}: deleted, {len(left)} of its songs did not finish", flush=True)
            elif info.get("status") in ("EXITED", "STOPPED"):
                print(f"{pid}: stopped with {len(left)} songs not fetched; starting it to collect them is up to you "
                      f"(runpodctl pod start {pid}), or run `down --discard`", flush=True)
        if once:
            return
        busy = sum(not is_done(s) for p in pods.values() for s in p["songs"])
        done = sum(map(is_done, songs))
        if not pc_rendering():           # otherwise this PC's own renderer reports on the page
            Y.set_state(state="rendering" if pods else "stopped", message=f"on {len(pods)} rented GPU(s)" if pods else "",
                        current={"id": "", "title": f"{busy} songs on {len(pods)} rented GPU(s)", "genre": "", "stage": "",
                                 "started": min(p["created"] for p in pods.values())} if pods else None,
                        done=done, total=len(songs))
        if pods:
            time.sleep(30)


def status(a):
    for pid, p in load_pods().items():
        i = pod_info(pid)
        h = (time.time() - p["created"]) / 3600
        print(f"{pid}: {i.get('status', 'unknown')}  {sum(map(is_done, p['songs']))}/{len(p['songs'])} fetched  "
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


def pod_args(p):
    p.add_argument("--pods", type=int, required=True)
    p.add_argument("--gpu", default="NVIDIA GeForce RTX 4090")
    p.add_argument("--cloud", choices=["secure", "community"], default="community",
                   help="community is cheaper, but a machine may have no public address; it is then deleted again")
    p.add_argument("--min-cuda", default="13.2", help="oldest driver to accept; the PyTorch we install needs 13.x")
    p.add_argument("--max-hours", type=float, required=True, help="every pod stops itself after this long")
    p.add_argument("--yes", action="store_true")


def main():
    ensure_main_venv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    p = sub.add_parser("up")
    q = sub.add_parser("scale")
    q.add_argument("--share", action="store_true", help="share out the unfinished songs again even if no pod was added")
    for p in (p, q):
        pod_args(p)
    p = sub.choices["up"]
    p.add_argument("--songs", type=int, help="only this many songs (a trial)")
    sub.add_parser("sync")
    sub.add_parser("status").add_argument("--log", action="store_true")
    sub.add_parser("down").add_argument("--discard", action="store_true", help="do not fetch finished songs first")
    a = ap.parse_args()
    {"check": check, "up": up, "scale": scale, "sync": sync, "status": status, "down": down}[a.cmd](a)


if __name__ == "__main__":
    main()
