"""Measure per-event-type source level after the backends' 0.99 peak normalization.

Usage: uv run python measure_event_levels.py <run_root>

For every source audio file referenced by the run's scene manifests, the mono signal is
peak-normalized to 0.99 (as both backends do before applying gain_db), cut to 5 s, and two
levels are reported: RMS over the whole clip and "active" RMS over 20 ms frames within 30 dB
of the loudest frame. The per-type median active level relative to speech calibrates
source_types[].gain_db.
"""
import collections
import glob
import json
import sys

import numpy as np
import soundfile as sf
paths=collections.defaultdict(set)
for f in glob.glob(sys.argv[1]+"/metadata/manifests/scene/*.json"):
    for s in json.load(open(f))["sources"]: paths[s["event_type"]].add(s["audio_path"])
def lv(p):
    x,fs=sf.read(p); x=x.mean(1) if x.ndim>1 else x; x=x*0.99/np.max(np.abs(x))
    x=x[:int(5*fs)]
    full=10*np.log10(np.mean(x**2))
    fr=x[:len(x)//int(0.02*fs)*int(0.02*fs)].reshape(-1,int(0.02*fs)); e=10*np.log10(np.mean(fr**2,1)+1e-12)
    act=10*np.log10(np.mean(10**(e[e>e.max()-30]/10)))  # active-frame level
    return full,act
res={}
for ev,ps in paths.items():
    a=np.array([lv(p) for p in sorted(ps)]); res[ev]=a
    print(f"{ev:15s} n={len(ps):4d} RMS(5s) med={np.median(a[:,0]):6.1f} dBFS  active med={np.median(a[:,1]):6.1f} p10={np.percentile(a[:,1],10):6.1f} p90={np.percentile(a[:,1],90):6.1f}")
sp=np.median(res["speech"][:,1])
for ev in res:
    if ev!="speech": print(f"{ev}: active level - speech = {np.median(res[ev][:,1])-sp:+.1f} dB")
