"""Emergency button latency while the kiosk transcription is saturated. Pass mark: under 1 second."""
import io
import sys
import threading
import time
import wave

import httpx

from .stack import start

buf = io.BytesIO()
with wave.open(buf, "wb") as w:
    w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000), w.writeframes(b"\x10\x00" * 32000)
p = start("flood", 8118, FAKE_STT_SECONDS="1")
try:
    c = httpx.Client(base_url="http://127.0.0.1:8118", timeout=90)
    tok = c.post("/api/login", json={"username": "ioa", "password": "demo"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}

    def press() -> float:
        t = time.time()
        # new connection each time, like a person arriving: reusing an idle one can hit the server's 5 s keep-alive limit
        assert httpx.post("http://127.0.0.1:8118/api/intake", data={"immediate": "true"}, timeout=90, verify=False).status_code == 201
        return time.time() - t

    calm = press()
    codes: list[int] = []
    client = httpx.Client(timeout=120, limits=httpx.Limits(max_connections=80))  # shared, so all uploads really leave together

    def upload():
        try:
            codes.append(client.post("http://127.0.0.1:8118/api/transcribe", files={"audio": ("a.wav", buf.getvalue())}).status_code)
        except httpx.HTTPError as exc:
            codes.append(type(exc).__name__)

    ts = [threading.Thread(target=upload) for _ in range(50)]
    [t.start() for t in ts]
    presses = []
    while any(t.is_alive() for t in ts):  # sample during the whole flood, not once
        presses.append(press())
        time.sleep(0.5)
    busy = max(presses)
    [t.join() for t in ts]
    vid = httpx.get("http://127.0.0.1:8118" + "/api/visits", headers=h).json()[0]["id"]
    print('server alive:', p.poll() is None)
    c = httpx.Client(base_url='http://127.0.0.1:8118', timeout=90)
    odd = [c.post("/api/intake", data={"text": "mal\x00 de tête"}).status_code,
           c.post(f"/api/visits/{vid}/tasks", json={"kind": "comfort", "label": "abc\x00def"}, headers=h).status_code,
           c.post(f"/api/visits/{vid}/tasks", content=b'{"kind":"comfort","label":"abc\\ud800def"}',
                  headers=h | {"Content-Type": "application/json"}).status_code]
    counts = {str(k): codes.count(k) for k in set(codes)}
    print(f"emergency button: calm {calm:.2f}s, during flood worst {busy:.2f}s of {len(presses)} presses; transcribe answers {counts}; odd text {odd}")
    sys.exit(busy > 1 or max(odd) >= 500)
finally:
    p.kill()
