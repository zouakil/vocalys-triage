"""Stand-in for the LLM command line. Markers inside the report choose the behaviour:
[[level=2]] [[pathway=nurse]] [[delay=5]] [[fail]] [[garbage]] [[nolevel]]"""
import json
import os
import re
import sys
import time

prompt = sys.argv[sys.argv.index("-p") + 1]
report = prompt.rsplit("<report>", 1)[-1]


def mark(name, default=None):
    m = re.search(rf"\[\[{name}(?:=([^\]]+))?\]\]", report)
    return default if not m else (m.group(1) or True)


time.sleep(float(mark("delay", os.getenv("FAKE_AGY_SECONDS", "0.5"))))
if mark("fail"):
    sys.exit("simulated failure")
if mark("garbage"):
    print("{not json")
    sys.exit()
out = {"triage_level": mark("level", "4"), "complaint": "Cas simulé", "symptoms": ["test"], "justification": "Réponse simulée",
       "pathway": mark("pathway", "doctor"), "red_flags": [], "imaging": [], "trauma": {}, "questions": [], "atmist": {}}
if mark("nolevel"):
    del out["triage_level"]
print(json.dumps({"status": "SUCCESS", "structured_output": out}))
