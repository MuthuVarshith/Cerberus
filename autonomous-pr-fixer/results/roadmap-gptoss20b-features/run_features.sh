#!/bin/bash
# run_features.sh COMMIT TASK... : each task once per arm on this machine, free local model, no key.
# Arms: base (defaults), bm25 (--retrieval bm25), langgraph (--orchestrator langgraph). The order rotates per task.
# After a restart run the same command again: finished runs are kept, an interrupted one has no result and starts over.
set -euo pipefail
COMMIT=$1; shift; W=/root/cerberus-eval; mkdir -p $W/models $W/img; cd $W
docker info >/dev/null 2>&1 || (setsid nohup dockerd > $W/dockerd.log 2>&1 &)
for i in $(seq 60); do docker info >/dev/null 2>&1 && break; sleep 1; done; docker info >/dev/null
[ -d src ] || git -C "$(git -C "$OLDPWD" rev-parse --show-toplevel 2>/dev/null || echo /home/user/Cerberus)" worktree add -q --detach $W/src $COMMIT
git -C src checkout -q --detach $COMMIT; [ "$(git -C src rev-parse HEAD)" = "$COMMIT" ]
[ -d venv ] || { python3.11 -m venv venv; venv/bin/pip install -q -r src/autonomous-pr-fixer/requirements.lock; }
cat > fetch.py <<'PY'
import hashlib, os, sys, threading, time, queue, httpx
repo, tag, out, n = "ai/gpt-oss", "20B-MXFP4", "models/gpt-oss-20b.gguf", 12
def tok():
    return {"Authorization": "Bearer " + httpx.get("https://auth.docker.io/token", params={"service": "registry.docker.io", "scope": f"repository:{repo}:pull"}).json()["token"]}
m = httpx.get(f"https://registry-1.docker.io/v2/{repo}/manifests/{tag}", headers={**tok(), "Accept": "application/vnd.oci.image.manifest.v1+json"}).json()
l = max(m["layers"], key=lambda x: x["size"]); size, digest = l["size"], l["digest"]
if digest != "sha256:be37a636aca0fc1aae0d32325f82f6b4d21495f06823b5fbc1898ae0303e9935": sys.exit("another model file than in the first run")
part = out + ".part"; fd = os.open(part, os.O_RDWR | os.O_CREAT); os.ftruncate(fd, size)
C = 64 << 20; q = queue.Queue(); [q.put(o) for o in range(0, size, C)]; errs = []
def work():
    with httpx.Client(timeout=60, follow_redirects=True) as c:
        while True:
            try: o = q.get_nowait()
            except queue.Empty: return
            end = min(o + C, size) - 1
            for a in range(8):
                try:
                    p = o
                    with c.stream("GET", f"https://registry-1.docker.io/v2/{repo}/blobs/{digest}", headers={**tok(), "Range": f"bytes={o}-{end}"}) as r:
                        if r.status_code != 206: raise RuntimeError(f"HTTP {r.status_code}")
                        for b in r.iter_bytes(1 << 20): p += os.pwrite(fd, b, p)
                    if p != end + 1: raise RuntimeError("short read")
                    break
                except Exception as e:
                    if a == 7: errs.append(repr(e)); return
                    time.sleep(3 * (a + 1))
ts = [threading.Thread(target=work) for _ in range(n)]; [t.start() for t in ts]; [t.join() for t in ts]
if errs: sys.exit(errs[0])
h = hashlib.sha256()
with open(part, "rb") as f:
    while b := f.read(1 << 24): h.update(b)
if "sha256:" + h.hexdigest() != digest: sys.exit("digest mismatch")
os.rename(part, out); print("model ok", flush=True)
PY
[ -f models/gpt-oss-20b.gguf ] || venv/bin/python fetch.py
RUNNER=docker/model-runner@sha256:6ec669437f749139f3b092c149d8d574b9076410e9a054bef7f31ad23f69a091
docker pull -q $RUNNER; cp /root/.ccr/ca-bundle.crt img/ca.crt
cat > img/Dockerfile <<'DF'
FROM python@sha256:540a82a61964e04df689de5f0a278cf15e192b5689df41a252f76b46786c6867
COPY ca.crt /etc/ssl/session-ca.crt
RUN pip install --no-cache-dir --cert /etc/ssl/session-ca.crt pytest==8.4.2 pluggy==1.7.0 iniconfig==2.3.1 packaging==26.4 Pygments==2.21.0
RUN git config --system --add safe.directory '*' && git config --system user.name Cerberus && git config --system user.email cerberus@localhost && git config --system core.autocrlf false
RUN pip config --global set global.cert /etc/ssl/session-ca.crt
ENV SSL_CERT_FILE=/etc/ssl/session-ca.crt REQUESTS_CA_BUNDLE=/etc/ssl/session-ca.crt
WORKDIR /workspace
DF
docker image inspect cerberus-sandbox:py3.11-session >/dev/null 2>&1 || docker build -q --network host -t cerberus-sandbox:py3.11-session img
[ "$(swapon --show | wc -l)" -gt 0 ] || { fallocate -l 8G swapfile; chmod 600 swapfile; mkswap swapfile >/dev/null; swapon swapfile; sysctl -q vm.swappiness=10; } || echo "no swap"
docker rm -f cerberus-llm >/dev/null 2>&1 || true
docker run -d --name cerberus-llm -p 127.0.0.1:11434:8080 -v $W/models:/m:ro --entrypoint /app/llama-server $RUNNER \
  -m /m/gpt-oss-20b.gguf --alias gpt-oss-20b --host 0.0.0.0 --port 8080 -c 49152 -np 1 -t 4 --jinja --no-webui >/dev/null
for i in $(seq 200); do curl -sf -m 3 http://127.0.0.1:11434/health >/dev/null && break; sleep 3; done; curl -sf -m 5 http://127.0.0.1:11434/health
echo; echo "setup done $(date -u +%T), $(nproc) cores, $(lscpu | sed -n 's/^Model name: *//p')"
cd src/autonomous-pr-fixer
export LLM_PROVIDER=local LLM_MODEL=gpt-oss-20b LLM_BASE_URL=http://127.0.0.1:11434/v1 MAX_RUN_TIME=5400
export CERBERUS_SANDBOX_IMAGE=cerberus-sandbox:py3.11-session PYTHONUNBUFFERED=1
i=0
for TASK in "$@"; do
  case $((i++ % 3)) in 0) ARMS="base bm25 langgraph";; 1) ARMS="bm25 langgraph base";; 2) ARMS="langgraph base bm25";; esac
  for ARM in $ARMS; do
    ID=features-$ARM-$TASK; [ -f results/$ID/summary.json ] && continue
    [ -d results/$ID ] && mv results/$ID results/$ID-interrupted-$(date +%s)
    case $ARM in base) OPT="";; bm25) OPT="--retrieval bm25";; langgraph) OPT="--orchestrator langgraph";; esac
    echo "##### $ARM $TASK $(date -u +%T)"
    $W/venv/bin/python main.py agent evaluate --experiment-id $ID $OPT --only $TASK
  done
done
echo "ALL RUNS FINISHED $(date -u +%T)"
$W/venv/bin/python - "$@" <<'PY'
import base64, collections, glob, hashlib, json, lzma, sys
out = {}
for task in sys.argv[1:]:
    for arm in ("base", "bm25", "langgraph"):
        d = f"results/features-{arm}-{task}"
        run, = (json.load(open(p)) for p in glob.glob(d + "/runs/*/agent_run.json"))
        calls = run["tool_calls"]; edits = [t for t in calls if t["tool"] in ("edit_file", "apply_patch")]
        out[f"{arm}/{task}"] = {
            "config": json.load(open(d + "/config.json")), "result": json.loads(open(d + "/task-results.jsonl").read()),
            "tools": collections.Counter(t["tool"] for t in calls), "llm_calls": len(run["llm_calls"]),
            "refused_edits": [[t["tool"], t["error_code"], (t.get("error_message") or "")[:120]] for t in edits if not t["ok"]],
            "edits": len(edits), "interrupted": len(glob.glob(d + "-interrupted-*"))}
raw = json.dumps(out).encode()
print("SHA256", hashlib.sha256(raw).hexdigest()); print("RESULT", base64.b85encode(lzma.compress(raw)).decode())
PY
