#!/usr/bin/env python3
"""NLVC: a small, offline timeline-to-FFmpeg compiler (Python 3.6+)."""
import argparse
import json
import math
import os
import re
import shlex
import subprocess
import sys
from fractions import Fraction
from pathlib import Path


class Invalid(ValueError):
    pass


def require(ok, msg):
    if not ok:
        raise Invalid(msg)


def load(path):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, "duplicate JSON key: " + k)
            result[k] = v
        return result
    with open(str(path), encoding="utf-8") as f:
        return json.load(f, object_pairs_hook=pairs,
                         parse_constant=lambda s: (_ for _ in ()).throw(Invalid("non-finite JSON: " + s)))


def dump(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def obj(v, allowed, where, required=()):
    require(isinstance(v, dict), where + ": expected object")
    require(not (set(v) - set(allowed)), where + ": unknown keys " + str(sorted(set(v) - set(allowed))))
    require(not (set(required) - set(v)), where + ": missing keys " + str(sorted(set(required) - set(v))))
    return v


def arr(v, where):
    require(isinstance(v, list), where + ": expected array")
    return v


def num(v, where, lo=None, hi=None):
    require(type(v) in (int, float) and math.isfinite(v), where + ": expected finite number")
    require(lo is None or v >= lo, where + ": below minimum " + str(lo))
    require(hi is None or v <= hi, where + ": above maximum " + str(hi))
    return v


def integer(v, where, lo=0, hi=None):
    require(type(v) is int, where + ": expected integer")
    return num(v, where, lo, hi)


def string(v, where):
    require(isinstance(v, str) and bool(v) and "\x00" not in v, where + ": expected nonempty string")
    return v


def token(v, where, pattern=r"[a-zA-Z0-9_.+-]+"):
    require(isinstance(v, str) and re.fullmatch(pattern, v) is not None, where + ": invalid token")
    return v


def f(v):
    return format(float(v), ".12g")


def time(v, where):
    return num(v, where, 0)


def snap(t, rate):
    return int(Fraction(str(t)) * rate + Fraction(1, 2))


def quote(expr):
    # Expressions are compiler-generated from validated numeric values only.
    return "'" + expr + "'"


def animation(v, where, clock, duration, lo=None, hi=None):
    """Return (FFmpeg expression, is animated, extrema)."""
    if not isinstance(v, dict):
        x = num(v, where, lo, hi)
        return f(x), False, [x]
    obj(v, ("keys", "interpolation"), where, ("keys",))
    interpolation = v.get("interpolation", "linear")
    require(interpolation in ("linear", "hold", "smooth"), where + ": invalid interpolation")
    keys = arr(v["keys"], where + ".keys")
    require(1 <= len(keys) <= 128, where + ": expected 1..128 keyframes")
    values = []
    for k in keys:
        require(isinstance(k, list) and len(k) == 2, where + ": keyframe is [seconds,value]")
        t, x = time(k[0], where), num(k[1], where, lo, hi)
        require(t <= duration + 1e-8 and (not values or t > values[-1][0]),
                where + ": key times must strictly increase within the clip")
        values.append((t, x))
    expr = f(values[-1][1])
    for (a, x), (b, y) in reversed(list(zip(values, values[1:]))):
        p = "clip(({}-{})/{},0,1)".format(clock, f(a), f(b-a))
        blend = p if interpolation == "linear" else "({0}*{0}*(3-2*{0}))".format(p)
        segment = f(x) if interpolation == "hold" else "({}+({})*{})".format(f(x), f(y-x), blend)
        expr = "if(lt({},{}),{},{})".format(clock, f(b), segment, expr)
    expr = "if(lt({},{}),{},{})".format(clock, f(values[0][0]), f(values[0][1]), expr)
    return expr, len(values) > 1, [x for _, x in values]


def run(cmd, capture=False):
    if capture:
        return subprocess.check_output(cmd, universal_newlines=True)
    subprocess.check_call(cmd)


def probe(path, ffprobe):
    return json.loads(run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], True))


def parse_filter_names(listing):
    # FFmpeg 4–7 used three flags (T/S/C); newer releases omit C.
    # Identify a data row by its media-pad signature, not the flag width.
    return sorted(set(re.findall(
        r"^[ \t]*[A-Z.]+[ \t]+([\w-]+)[ \t]+[A-Z|?]+->[A-Z|?]+(?:[ \t]|$)",
        listing, re.M)))


def capabilities(ffmpeg):
    version = run([ffmpeg, "-version"], True).splitlines()[0]
    filters = run([ffmpeg, "-hide_banner", "-filters"], True)
    encoders = run([ffmpeg, "-hide_banner", "-encoders"], True)
    names = parse_filter_names(filters)
    if not names:
        print("nlvc: no filters detected; inspect the raw output of "
              + shlex.quote(ffmpeg) + " -hide_banner -filters "
              "(libavfilter may be disabled or the listing format unrecognized)",
              file=sys.stderr)
    return {"version": version,
            "filters": names,
            "encoders": sorted(set(re.findall(r"^\s*[VAS.][A-Z.]{5}\s+([\w-]+)\s+", encoders, re.M)))}


def profile(p):
    obj(p, ("version", "video", "audio", "container", "threads", "filter_threads", "background", "master_gain_db"),
        "profile", ("version", "video", "audio", "container"))
    require(type(p["version"]) is int and p["version"] == 1, "profile version must be 1")
    v = obj(p["video"], ("width", "height", "fps", "codec", "pixel_format", "bitrate", "crf", "preset", "gop"),
            "profile.video", ("width", "height", "fps", "codec", "pixel_format"))
    for k in ("width", "height"):
        integer(v[k], k, 2, 16384)
        require(v[k] % 2 == 0, k + " must be even")
    require(type(v["fps"]) in (int, float, str), "fps must be number or rational string")
    try:
        fps = Fraction(str(v["fps"]))
    except (ValueError, ZeroDivisionError):
        raise Invalid("invalid fps")
    require(0 < fps <= 240, "fps must be in (0,240]")
    for k in ("codec", "pixel_format", "preset"):
        if k in v:
            token(v[k], k)
    if "bitrate" in v:
        token(v["bitrate"], "video bitrate", r"[0-9]+[kKmM]?")
    if "crf" in v:
        num(v["crf"], "crf", 0, 63)
    if "gop" in v:
        integer(v["gop"], "gop", 1)
    a = obj(p["audio"], ("codec", "sample_rate", "channels", "bitrate"), "profile.audio",
            ("codec", "sample_rate", "channels"))
    token(a["codec"], "audio codec")
    integer(a["sample_rate"], "sample_rate", 8000, 192000)
    require(type(a["channels"]) is int and a["channels"] in (1, 2), "audio channels must be 1 or 2")
    if "bitrate" in a:
        token(a["bitrate"], "audio bitrate", r"[0-9]+[kKmM]?")
    token(p["container"], "container")
    for k in ("threads", "filter_threads"):
        integer(p.get(k, 1), k, 0, 256)
    token(p.get("background", "black"), "background", r"(?:[A-Za-z]+|0x[0-9A-Fa-f]{6})")
    num(p.get("master_gain_db", 0), "master_gain_db", -120, 60)
    return fps


def raw_filters(v, where):
    result = []
    for s in arr(v, where):
        string(s, where)
        # A trusted FFmpeg escape hatch, but prevent graph wiring here.
        require("\n" not in s and "\r" not in s and not any(c in s for c in ";[]"),
                where + ": each entry must be one unlabelled filter (no ; or brackets)")
        require(re.match(r"^[a-zA-Z0-9_]+(?:=|$)", s), where + ": invalid filter")
        result.append(s)
    return result


class Compiler:
    def __init__(self, project, settings, base, ffmpeg="ffmpeg", ffprobe="ffprobe", inspect=True):
        self.p, self.s, self.base = project, settings, Path(base)
        self.ffmpeg, self.ffprobe, self.inspect = ffmpeg, ffprobe, inspect
        self.fps = profile(settings)
        self.rate = str(self.fps)
        self.v, self.a = settings["video"], settings["audio"]
        self.w, self.h = self.v["width"], self.v["height"]
        self.sr, self.channels = self.a["sample_rate"], self.a["channels"]
        self.layout = "mono" if self.channels == 1 else "stereo"
        self.graph, self.inputs, self.assets, self.probes = [], [], {}, {}
        self.filters = set()
        self.parse()

    def add(self, expression):
        self.graph.append(expression)
        # Strip quoted expressions before finding filter tokens.
        plain = re.sub(r"'[^']*'", "''", expression)
        for k in re.findall(r"(?:^|\]|,)([a-zA-Z][a-zA-Z0-9_]*)(?==|,|\[|$)", plain):
            self.filters.add(k)

    def parse(self):
        p = obj(self.p, ("version", "duration", "assets", "video_tracks", "audio_tracks"),
                "project", ("version", "assets"))
        require(type(p["version"]) is int and p["version"] == 1, "project version must be 1")
        require(isinstance(p["assets"], dict), "assets must be object keyed by ID")
        for name, a in p["assets"].items():
            string(name, "asset ID")
            obj(a, ("path", "kind", "description", "moments"), "asset " + name, ("path",))
            kind = a.get("kind", "media")
            require(kind in ("media", "image"), "asset kind must be media or image")
            path = (self.base / string(a["path"], "asset path")).resolve()
            require(not self.inspect or path.is_file(), "missing asset: " + str(path))
            self.assets[name] = (path, kind)
        self.clips = {"video": [], "audio": []}
        max_end = 0
        max_ticks = Fraction(0)
        for medium in ("video", "audio"):
            for ti, track in enumerate(arr(p.get(medium + "_tracks", []), medium + "_tracks")):
                fields = ["name", "clips"] + (["gain_db"] if medium == "audio" else [])
                obj(track, fields, medium + " track", ("clips",))
                gain = num(track.get("gain_db", 0), "track gain_db", -120, 60)
                for ci, clip in enumerate(arr(track["clips"], "clips")):
                    where = "{} track {} clip {}".format(medium, ti, ci)
                    fields = ["asset", "at", "in", "duration", "speed", "stream", "filters", "fade_in", "fade_out"]
                    fields += ["transform", "crop", "opacity", "matrix"] if medium == "video" else ["gain_db", "denoise_db"]
                    obj(clip, fields, where, ("asset", "at", "duration"))
                    asset = string(clip["asset"], where + ".asset")
                    require(asset in self.assets, where + ": unknown asset " + asset)
                    at = time(clip["at"], where + ".at")
                    duration = num(clip["duration"], where + ".duration", 0.000001)
                    start = time(clip.get("in", 0), where + ".in")
                    speed = num(clip.get("speed", 1), where + ".speed", 0.125, 8)
                    stream = integer(clip.get("stream", 0), where + ".stream")
                    path, kind = self.assets[asset]
                    require(kind != "image" or (medium == "video" and start == 0 and speed == 1),
                            where + ": images are video-only with in=0 and speed=1")
                    if medium == "video":
                        start_tick, end_tick = snap(at, self.fps), snap(at+duration, self.fps)
                        require(end_tick > start_tick, where + ": shorter than one output frame")
                        actual_at = float(start_tick/self.fps)
                        actual_duration = float((end_tick-start_tick)/self.fps)
                    else:
                        start_tick, end_tick = snap(at, self.sr), snap(at+duration, self.sr)
                        require(end_tick > start_tick, where + ": shorter than one audio sample")
                        actual_at = start_tick/self.sr
                        actual_duration = (end_tick-start_tick)/self.sr
                    if self.inspect:
                        if path not in self.probes:
                            self.probes[path] = probe(path, self.ffprobe)
                        data = self.probes[path]
                        streams = [s for s in data.get("streams", []) if s.get("codec_type") == medium]
                        require(stream < len(streams), where + ": selected stream does not exist in " + str(path))
                        length = streams[stream].get("duration") or data.get("format", {}).get("duration")
                        if kind != "image" and length not in (None, "N/A"):
                            tolerance = max(0.1, float(1/self.fps))
                            require(start+duration*speed <= float(length)+tolerance,
                                    where + ": source interval exceeds reported duration of " + str(path))
                    for k in ("fade_in", "fade_out"):
                        num(clip.get(k, 0), where + "." + k, 0, duration)
                    require(clip.get("fade_in", 0)+clip.get("fade_out", 0) <= duration+1e-8,
                            where + ": fades overlap")
                    self.clips[medium].append((clip, path, kind, start, speed, stream, start_tick,
                                               end_tick-start_tick, actual_at, actual_duration, duration, gain, where))
                    max_end = max(max_end, at+duration, actual_at+actual_duration)
                    max_ticks = max(max_ticks, Fraction(end_tick)/ (self.fps if medium == "video" else self.sr))
        seconds = num(p.get("duration", max_end), "project duration", 0.000001)
        # Explicit project duration may not truncate a clip; one output frame may be rounded up.
        require(seconds + float(1/self.fps) >= max_end, "project duration shorter than its clips")
        if "duration" in p:
            for clips in self.clips.values():
                for c in clips:
                    require(c[0]["at"]+c[10] <= seconds+1e-8, "project duration shorter than " + c[-1])
        end = max(Fraction(str(p["duration"])) if "duration" in p else Fraction(0), max_ticks)
        self.frames = int(math.ceil(end*self.fps))
        self.duration = float(self.frames/self.fps)

    def input(self, path, kind, start, source_duration):
        i = len(self.inputs)
        args = ["-threads", str(self.s.get("threads", 1))]
        if kind == "image":
            args += ["-loop", "1", "-framerate", self.rate]
        elif start:
            args += ["-ss", f(start)]
        # Limit decoding; allow a little extra input after the requested interval for filters.
        args += ["-t", f(source_duration+max(1, float(2/self.fps))), "-i", str(path)]
        self.inputs.append(args)
        return i

    def video_clip(self, c, j, canvas):
        clip, path, kind, start, speed, stream, tick, count, at, duration, declared, _, where = c
        i = self.input(path, kind, start, duration*speed)
        chain = ["setpts=(PTS-STARTPTS)/"+f(speed), "fps="+self.rate,
                 "trim=end_frame="+str(count), "setpts=PTS-STARTPTS", "format=yuva444p"]
        if "crop" in clip:
            crop = obj(clip["crop"], ("width", "height", "x", "y"), where+".crop", ("width","height"))
            w = integer(crop["width"], "crop.width", 1)
            h = integer(crop["height"], "crop.height", 1)
            x = animation(crop.get("x", 0), "crop.x", "t", declared, 0)[0]
            y = animation(crop.get("y", 0), "crop.y", "t", declared, 0)[0]
            chain += ["crop={}:{}:{}:{}:exact=1".format(w,h,quote(x),quote(y))]
        chain += raw_filters(clip.get("filters", []), where+".filters")
        # Square pixels, contain in output canvas. Work in alpha-capable 4:4:4
        # to avoid chroma subsampling rounding layer coordinates to even pixels.
        chain += ["scale=w={}:h={}:force_original_aspect_ratio=decrease".format(self.w,self.h), "setsar=1", "format=yuva444p"]
        opacity, anim, values = animation(clip.get("opacity",1),"opacity","T",declared,0,1)
        if anim or values[0]!=1:
            chain += ["format=yuva444p", "geq=lum='lum(X,Y)':cb='cb(X,Y)':cr='cr(X,Y)':a="+quote("alpha(X,Y)*("+opacity+")")]
        for k, direction in (("fade_in","in"),("fade_out","out")):
            length = clip.get(k,0)
            if length:
                chain += ["fade=t={}:st={}:d={}:alpha=1".format(direction, f(0 if direction=="in" else max(0,duration-length)),f(length))]
        tr = obj(clip.get("transform", {}), ("x","y","scale","rotation"), where+".transform")
        require("matrix" not in clip or not tr, where+": matrix and transform are mutually exclusive")
        if "matrix" in clip:
            # Static arbitrary 2x3 affine on the centered, transparent project canvas.
            # Inverse map using stock geq (slow; use normal transforms whenever possible).
            m = arr(clip["matrix"], where+".matrix")
            require(len(m)==6, where+": matrix must be [a,b,tx,c,d,ty]")
            a,b,tx,c0,d,ty = [num(x, "matrix coefficient") for x in m]
            det = a*d-b*c0
            require(math.isfinite(det) and abs(det)>1e-9, "singular matrix")
            x = "(({}*(X-{})-{}*(Y-{}))/{})".format(f(d),f(tx),f(b),f(ty),f(det))
            y = "(({}*(Y-{})-{}*(X-{}))/{})".format(f(a),f(ty),f(c0),f(tx),f(det))
            inside = "gte({0},0)*lt({0},W)*gte({1},0)*lt({1},H)".format(x,y)
            chain += ["pad={}:{}:(ow-iw)/2:(oh-ih)/2:color=black@0".format(self.w,self.h),
                      "format=gbrap", "geq=r={}:g={}:b={}:a={}".format(
                          *[quote("{}({},{})".format(k,x,y)) for k in ("r","g","b")],
                          quote("if({},alpha({},{}),0)".format(inside,x,y))), "format=yuva444p"]
            ox, oy = "0", "0"
        else:
            rot, _, rot_vals = animation(tr.get("rotation",0),"rotation","t",declared)
            if any(rot_vals):
                chain += ["rotate=a={}:ow='ceil(hypot(iw,ih))':oh=ow:c=none".format(quote("("+rot+")*PI/180"))]
            scale, animated, scale_vals = animation(tr.get("scale",1),"scale","t",declared,0.01,8)
            if animated or scale_vals[0] != 1:
                chain += ["scale=w={}:h={}:eval={}".format(
                    quote("max(1,round(iw*("+scale+")))"), quote("max(1,round(ih*("+scale+")))"),
                    "frame" if animated else "init")]
            ox = animation(tr.get("x",0.5),"transform.x","(t-"+f(at)+")",declared,-8,8)[0]
            oy = animation(tr.get("y",0.5),"transform.y","(t-"+f(at)+")",declared,-8,8)[0]
            ox, oy = "W*("+ox+")-w/2", "H*("+oy+")-h/2"
        chain += ["setpts=PTS-STARTPTS+"+str(tick)]
        label = "vclip"+str(j)
        self.add("[{}:v:{}]{}[{}]".format(i,stream,",".join(chain),label))
        out = "vstack"+str(j)
        self.add("[{}][{}]overlay=x={}:y={}:format=yuv444:eof_action=pass:repeatlast=0:enable={}[{}]".format(
            canvas,label,quote(ox),quote(oy),quote("gte(t,{})*lt(t,{})".format(f(at-0.00000001),f(at+duration-0.00000001))),out))
        return out

    def audio_clip(self,c,j):
        clip,path,kind,start,speed,stream,tick,count,at,duration,declared,track_gain,where = c
        i = self.input(path,kind,start,duration*speed)
        chain = ["atrim=duration="+f(duration*speed),"asetpts=PTS-STARTPTS"]
        remaining = speed
        while remaining > 2:
            chain += ["atempo=2"]
            remaining /= 2
        while remaining < 0.5:
            chain += ["atempo=0.5"]
            remaining *= 2
        if remaining != 1:
            chain += ["atempo="+f(remaining)]
        chain += ["aresample="+str(self.sr),"aformat=sample_fmts=fltp:channel_layouts="+self.layout,
                  "atrim=end_sample="+str(count),"asetpts=N/SR/TB"]
        if clip.get("denoise_db",0):
            chain += ["afftdn=nr="+f(num(clip["denoise_db"],"denoise_db",0.01,97))]
        else:
            num(clip.get("denoise_db",0),"denoise_db",0,97)
        chain += raw_filters(clip.get("filters",[]),where+".filters")
        chain += ["aresample="+str(self.sr),"aformat=sample_fmts=fltp:channel_layouts="+self.layout,"atrim=end_sample="+str(count),"asetpts=N/SR/TB"]
        gain, animated, _ = animation(clip.get("gain_db",0),"gain_db","t",declared,-120,60)
        chain += ["volume="+quote("pow(10,("+gain+"+"+f(track_gain)+")/20)")+":eval="+("frame" if animated else "once")]
        for k,direction in (("fade_in","in"),("fade_out","out")):
            length = clip.get(k,0)
            if length:
                chain += ["afade=t={}:st={}:d={}".format(direction,f(0 if direction=="in" else max(0,duration-length)),f(length))]
        label = "aclip"+str(j)
        content = "acontent"+str(j)
        # Concatenate sample-counted silence, rather than reliance on adelay
        # (whose timestamp handling varies with atempo and FFmpeg releases).
        self.add("[{}:a:{}]{}[{}]".format(i,stream,",".join(chain),content))
        if tick:
            silence = "asilence"+str(j)
            delayed = "adelayed"+str(j)
            self.add("anullsrc=r={}:cl={},atrim=end_sample={},aformat=sample_fmts=fltp,asetpts=N/SR/TB[{}]".format(
                self.sr,self.layout,tick,silence))
            self.add("[{}][{}]concat=n=2:v=0:a=1[{}]".format(silence,content,delayed))
            content = delayed
        self.add("[{}]apad,atrim=duration={},asetpts=N/SR/TB[{}]".format(content,f(self.duration),label))
        return label

    def command(self, output):
        self.graph, self.inputs, self.filters = [], [], set()
        self.add("color=c={}:s={}x{}:r={}:d={},format=yuv444p[vbase]".format(
            self.s.get("background","black"),self.w,self.h,self.rate,f(self.duration)))
        canvas = "vbase"
        for j,c in enumerate(self.clips["video"]):
            canvas = self.video_clip(c,j,canvas)
        self.add("[{}]trim=end_frame={},format={}[vout]".format(canvas,self.frames,self.v["pixel_format"]))
        self.add("anullsrc=r={}:cl={},atrim=duration={},aformat=sample_fmts=fltp[abase]".format(
            self.sr,self.layout,f(self.duration)))
        labels = ["abase"]
        for j,c in enumerate(self.clips["audio"]):
            labels.append(self.audio_clip(c,j))
        # Fixed-length padded inputs, default amix averaging compensated by N.
        # Avoid requiring the newer normalize option.
        self.add("{}amix=inputs={}:duration=first:dropout_transition=0,volume={},atrim=duration={}[aout]".format(
            "".join("["+l+"]" for l in labels),len(labels),
            f(len(labels)*10**(self.s.get("master_gain_db",0)/20)),f(self.duration)))
        cmd = [self.ffmpeg,"-hide_banner","-nostdin","-n","-filter_complex_threads",str(self.s.get("filter_threads",1))]
        for inp in self.inputs:
            cmd += inp
        cmd += ["-filter_complex",";\n".join(self.graph),"-map","[vout]","-map","[aout]",
                "-c:v",self.v["codec"],"-pix_fmt",self.v["pixel_format"],"-c:a",self.a["codec"],
                "-ar",str(self.sr),"-ac",str(self.channels),"-threads",str(self.s.get("threads",1))]
        for key,opt in (("bitrate","-b:v"),("crf","-crf"),("preset","-preset"),("gop","-g")):
            if key in self.v:
                cmd += [opt,str(self.v[key])]
        if "bitrate" in self.a:
            cmd += ["-b:a",self.a["bitrate"]]
        cmd += ["-t",f(self.duration),"-f",self.s["container"],str(output)]
        return cmd


def shell_script(cmd):
    return "#!/bin/sh\n# Generated by NLVC. Review paths and command before running.\nset -eu\nexec " + " \\\n  ".join(shlex.quote(s) for s in cmd) + "\n"


def inspect_catalog(args, ffmpeg, ffprobe):
    root = Path(args.asset_root).resolve()
    dest = Path(args.out).resolve()
    require(not dest.exists(), "catalog output directory already exists")
    paths = [Path(p).resolve() for p in args.files]
    for path in paths:
        require(path.is_file(), "missing file: "+str(path))
        require(root == path.parent or root in path.parents, "file outside --asset-root: "+str(path))
    require(len(set(paths))==len(paths), "duplicate catalog input file")
    dest.mkdir(parents=True)
    assets, media, notes = {}, {}, ["# Source notes", "",
        "Edit the descriptions and moments below, or paste notes into an agent conversation.",
        "Times are source-file seconds. Contact sheets read left to right, top to bottom.",
        "Frame times are requested seek times, not verified source PTS.", ""]
    for i,path in enumerate(paths,1):
        aid = "asset{:03d}".format(i)
        rel = str(path.relative_to(root))
        data = probe(path,ffprobe)
        streams = data.get("streams",[])
        vs = [s for s in streams if s.get("codec_type")=="video"]
        aud = [s for s in streams if s.get("codec_type")=="audio"]
        length = data.get("format",{}).get("duration")
        if length in (None,"N/A") and vs:
            length = vs[0].get("duration")
        try:
            length = float(length)
            require(math.isfinite(length) and length>0,"invalid media duration")
        except (TypeError,ValueError,Invalid):
            length = None
        image = bool(vs and length is None and path.suffix.lower() in (".png",".jpg",".jpeg",".bmp",".webp"))
        assets[aid] = {"path":rel,"kind":"image" if image else "media","description":"","moments":[]}
        meta = {"duration":length,"streams":[{k:s[k] for k in ("index","codec_type","codec_name","width","height","avg_frame_rate","sample_rate","channels","duration") if k in s} for s in streams],"sheets":[]}
        media[aid]=meta
        notes += ["## "+aid+" — "+rel,"","Duration: "+(f(length)+" s" if length else "unknown"),"","Description: ","","Key moments (e.g. 12.4–16.0 s: action):","","- ",""]
        folder = dest/aid
        folder.mkdir()
        if vs and (length or image):
            start = args.start
            end = min(length,args.end) if length and args.end is not None else length
            if image:
                times = [0.]
            elif end > start:
                # Spread a bounded number over full requested interval, without silently truncating.
                step = max(args.step,(end-start)/args.max_frames)
                times = [start+n*step for n in range(args.max_frames) if start+n*step < end-1e-8]
            else:
                times = []
            selected = []
            for t in times:
                name = "frame_{:04d}.png".format(len(selected)+1)
                framepath = folder/name
                cmd = [ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-n","-threads","1"]
                if t:
                    cmd += ["-ss",f(t)]
                cmd += ["-i",str(path),"-map","0:v:0","-frames:v","1","-vf",
                        "scale={}:{}:force_original_aspect_ratio=decrease,pad={}:{}:(ow-iw)/2:(oh-ih)/2,setsar=1".format(
                            args.width,args.height,args.width,args.height),"-threads","1",str(framepath)]
                run(cmd)
                if framepath.is_file():
                    selected.append({"time":t,"file":aid+"/"+name})
            for j in range(0,len(selected),12):
                cells=selected[j:j+12]
                sheet = "sheet_{:03d}.jpg".format(j//12+1)
                # tile emits final partial grid at EOF; each cell has identical dimensions.
                run([ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-n","-threads","1",
                     "-start_number",str(j+1),"-i",str(folder/"frame_%04d.png"),"-vf",
                     "tile=4x3:nb_frames=12:padding=3:margin=3","-frames:v","1",
                     "-threads","1",str(folder/sheet)])
                # Limit inputs for each sheet? first sheet consumes 12, subsequent last sheet at EOF.
                meta["sheets"].append({"file":aid+"/"+sheet,"columns":4,"cells":cells})
                notes += ["- "+aid+"/"+sheet+": "+", ".join("{}: {} s".format(n+1,f(c["time"])) for n,c in enumerate(cells))]
            notes += [""]
        if args.audio_proxy and aud:
            target = folder/"audio.wav"
            run([ffmpeg,"-hide_banner","-loglevel","error","-nostdin","-n","-i",str(path),
                 "-map","0:a:0","-vn","-ac","1","-ar","16000","-c:a","pcm_s16le",str(target)])
            meta["audio_proxy"] = aid+"/audio.wav"
    (dest/"catalog.json").write_text(dump({"version":1,"assets":assets,"media":media}),encoding="utf-8")
    (dest/"notes.md").write_text("\n".join(notes)+"\n",encoding="utf-8")
    print(str(dest/"catalog.json"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg",default=os.environ.get("FFMPEG","ffmpeg"))
    parser.add_argument("--ffprobe",default=os.environ.get("FFPROBE","ffprobe"))
    sub = parser.add_subparsers(dest="action")
    for action in ("validate","plan","compile","render"):
        s = sub.add_parser(action,help={"validate":"validate project and source streams",
            "plan":"print command argv and render metadata as JSON","compile":"write standalone POSIX shell script",
            "render":"invoke FFmpeg locally"}[action])
        s.add_argument("project")
        s.add_argument("--profile",required=True)
        s.add_argument("--asset-root",help="resolve relative paths here instead of project directory")
        if action != "render":
            s.add_argument("--no-probe",action="store_true",help="syntax-only planning without accessing media or installed FFmpeg")
        if action != "validate":
            s.add_argument("--output",required=True,help="movie output path")
        if action=="compile":
            s.add_argument("--script",required=True,help="new shell script path")
    sub.add_parser("doctor",help="list installed FFmpeg filters and encoders as JSON")
    s=sub.add_parser("catalog",help="produce an offline source inventory and optional visual/audio proxies")
    s.add_argument("files",nargs="+")
    s.add_argument("--out",required=True,help="new directory")
    s.add_argument("--asset-root",default=".")
    s.add_argument("--step",type=float,default=5,help="target sampling interval in seconds")
    s.add_argument("--max-frames",type=int,default=48,help="maximum thumbnails PER file")
    s.add_argument("--start",type=float,default=0,help="start sampling at this source time")
    s.add_argument("--end",type=float,help="stop sampling before this source time")
    s.add_argument("--width",type=int,default=320)
    s.add_argument("--height",type=int,default=180)
    s.add_argument("--audio-proxy",action="store_true")
    args=parser.parse_args(argv)
    if not args.action:
        parser.print_help()
        return 2
    try:
        if args.action=="doctor":
            print(dump(capabilities(args.ffmpeg)),end="")
            return 0
        if args.action=="catalog":
            num(args.step,"step",0.001)
            integer(args.max_frames,"max_frames",1,1000)
            time(args.start,"start")
            if args.end is not None:
                require(time(args.end,"end")>args.start,"end must exceed start")
            integer(args.width,"width",32,1920)
            integer(args.height,"height",32,1080)
            inspect_catalog(args,args.ffmpeg,args.ffprobe)
            return 0
        ppath=Path(args.project).resolve()
        profilepath=Path(args.profile).resolve()
        comp=Compiler(load(ppath),load(profilepath),args.asset_root or ppath.parent,
                      args.ffmpeg,args.ffprobe,not getattr(args,"no_probe",False))
        output=Path(getattr(args,"output","output.mkv")).resolve()
        if args.action!="validate":
            require(output not in [a[0] for a in comp.assets.values()]+[ppath,profilepath],"output is an input file")
        cmd=comp.command(output)
        if comp.inspect:
            caps=capabilities(args.ffmpeg)
            for e in (comp.v["codec"],comp.a["codec"]):
                require(e in caps["encoders"],"encoder unavailable: "+e+" (run doctor or select a different profile)")
            missing=comp.filters-set(caps["filters"])
            require(not missing,"filters unavailable: "+", ".join(sorted(missing))+" (run doctor)")
        result={"duration":comp.duration,"frames":comp.frames,"fps":comp.rate,
                "video_clips":len(comp.clips["video"]),"audio_clips":len(comp.clips["audio"])}
        if args.action=="validate":
            print(dump(result),end="")
        elif args.action=="plan":
            result["argv"]=cmd
            print(dump(result),end="")
        elif args.action=="compile":
            dest=Path(args.script).resolve()
            require(dest!=output,"script must not be the movie output")
            with dest.open("x",encoding="utf-8") as out:
                out.write(shell_script(cmd))
            print(str(dest))
        elif args.action=="render":
            run(cmd)
        return 0
    except subprocess.CalledProcessError as e:
        print("nlvc: command failed (exit {}) — inspect FFmpeg/FFprobe diagnostics above".format(e.returncode),file=sys.stderr)
        return 1
    except (Invalid, OSError, ValueError, OverflowError) as e:
        print("nlvc: "+str(e),file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
