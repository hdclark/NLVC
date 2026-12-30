"""Offline synthetic media tests. Run: python3 -m unittest discover -s tests -v"""
import copy
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import nlvc

FF = os.environ.get("FFMPEG", "ffmpeg")
FP = os.environ.get("FFPROBE", "ffprobe")


def ff(*args):
    return subprocess.check_output([FF, "-hide_banner", "-loglevel", "error", "-nostdin", *map(str,args)])


PROFILE = {
    "version": 1,
    "video": {"width": 96, "height": 64, "fps": 10, "codec": "ffv1", "pixel_format": "yuv444p"},
    "audio": {"codec": "pcm_s16le", "sample_rate": 16000, "channels": 1},
    "container": "matroska", "threads": 1, "filter_threads": 1,
}


class Syntax(unittest.TestCase):
    def test_filter_listing_legacy(self):
        listing = """Filters:
  T.. = Timeline support
  .S. = Slice threading
  ..C = Command support
  A = Audio input/output
 ... trim              V->V       Pick a portion of video.
 TSC scale             V->V       Scale the input video.
 ... anullsrc          |->A       Generate silent audio.
 ... split             V->N       Split video.
 ... nullsink          V->|       Discard video.
"""
        self.assertEqual(nlvc.parse_filter_names(listing),
                         ["anullsrc", "nullsink", "scale", "split", "trim"])

    def test_filter_listing_new(self):
        listing = """Filters:
  T.. = Timeline support
  .S. = Slice threading
  N = Dynamic number and/or type of input/output
  | = Source or sink filter
  ------
 .. trim              V->V       Pick a portion of video.
 TS scale             V->V       Scale the input video.
 .. anullsrc          |->A       Generate silent audio.
 .. concat            N->N       Concatenate audio and video.
 .. nullsink          V->|       Discard video.
"""
        self.assertEqual(nlvc.parse_filter_names(listing),
                         ["anullsrc", "concat", "nullsink", "scale", "trim"])

    def test_filter_listing_disabled(self):
        self.assertEqual(nlvc.parse_filter_names("No filters available: libavfilter disabled"), [])
        self.assertEqual(nlvc.parse_filter_names(""), [])

    def test_animation(self):
        expr, animated, values = nlvc.animation({"keys":[[0,1],[2,3]],"interpolation":"smooth"}, "scale","t",2)
        self.assertTrue(animated)
        self.assertEqual(values, [1,3])
        self.assertIn("clip", expr)
        with self.assertRaises(nlvc.Invalid):
            nlvc.animation({"keys":[[1,1],[0,2]]},"bad","t",2)

    def test_invalid(self):
        p = {"version":1,"assets":{},"duration":1,"video_tracks":[{"clips":[{"asset":"x","at":0,"duration":1}]}]}
        with self.assertRaises(nlvc.Invalid):
            nlvc.Compiler(p,PROFILE,".",inspect=False)
        p["assets"]["x"]={"path":"missing"}
        p["video_tracks"][0]["clips"][0]["typo"]=1
        with self.assertRaises(nlvc.Invalid):
            nlvc.Compiler(p,PROFILE,".",inspect=False)

    def test_rational_duration(self):
        settings = copy.deepcopy(PROFILE)
        settings["video"]["fps"] = "30000/1001"
        p = {"version":1,"assets":{"x":{"path":"missing"}},"video_tracks":[{"clips":[{"asset":"x","at":0,"duration":1}]}]}
        c = nlvc.Compiler(p,settings,".",inspect=False)
        self.assertEqual(c.frames,30)


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="nlvc test ")
        cls.dir = Path(cls.tmp.name)
        for name, color, hz in (("red ' clip", "red", 400), ("blue clip", "blue", 800)):
            ff("-f","lavfi","-i","color=c={}:s=96x64:r=10".format(color),
               "-f","lavfi","-i","sine=frequency={}:sample_rate=16000".format(hz),
               "-t","4","-c:v","ffv1","-c:a","pcm_s16le","-threads","1",cls.dir/(name+".mkv"))
        ff("-f","lavfi","-i","color=c=green:s=32x32:r=1","-frames:v","1","-threads","1",cls.dir/"still.png")
        cls.assets={"r":{"path":"red ' clip.mkv"},"b":{"path":"blue clip.mkv"},"s":{"path":"still.png","kind":"image"}}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def project(self, video=None, audio=None, duration=3):
        return {"version":1,"duration":duration,"assets":self.assets,
                "video_tracks":[{"clips":t} for t in (video or [])],
                "audio_tracks":[{"clips":t} for t in (audio or [])]}

    def render(self, p, name, via_script=False):
        c = nlvc.Compiler(p,PROFILE,self.dir,FF,FP)
        target = self.dir/(name+".mkv")
        cmd=c.command(target)
        cmd[cmd.index("-hide_banner")+1:cmd.index("-hide_banner")+1]=["-loglevel","error"]
        if via_script:
            script=self.dir/(name+".sh")
            script.write_text(nlvc.shell_script(cmd))
            subprocess.check_call(["sh",str(script)])
        else:
            subprocess.check_call(cmd)
        return target

    def pixels(self, path, t):
        raw=ff("-ss",str(t),"-i",path,"-map","0:v:0","-frames:v","1","-pix_fmt","rgb24","-f","rawvideo","-threads","1","-")
        self.assertEqual(len(raw),96*64*3)
        def pixel(x,y):
            i=(y*96+x)*3
            return tuple(raw[i:i+3])
        return pixel

    def color(self, rgb, name):
        r,g,b=rgb
        if name=="red":
            self.assertGreater(r,180,rgb); self.assertLess(b,50,rgb)
        elif name=="blue":
            self.assertGreater(b,180,rgb); self.assertLess(r,50,rgb)
        elif name=="green":
            self.assertGreater(g,90,rgb); self.assertLess(r,50,rgb)
        else:
            self.assertLess(max(rgb),35,rgb)

    def test_cuts_layers_gaps_stills_and_shell_escaping(self):
        p=self.project([[{"asset":"r","at":0.5,"in":1,"duration":1},
                         {"asset":"b","at":1.5,"duration":1}],
                        [{"asset":"s","at":1,"duration":0.5,"transform":{"scale":0.5}}]])
        out=self.render(p,"cuts",True)
        for t,xy,expected in ((0,(48,32),"black"),(.5,(48,32),"red"),
                               (1.1,(48,32),"green"),(1.1,(5,5),"red"),
                               (1.5,(48,32),"blue"),(2.5,(48,32),"black")):
            self.color(self.pixels(out,t)(*xy),expected)
        info=nlvc.probe(out,FP)
        self.assertAlmostEqual(float(info["format"]["duration"]),3,places=2)
        self.assertEqual(len(info["streams"]),2)

    def test_motion_crop_rotation_opacity_fade(self):
        p=self.project([[{"asset":"r","at":0,"duration":3}],
                        [{"asset":"b","at":0,"duration":3,"crop":{"width":64,"height":48,"x":{"keys":[[0,0],[3,24]]},"y":4},
                          "transform":{"x":{"keys":[[0,.2],[3,.8]]},"scale":{"keys":[[0,.25],[3,.55]]},
                                       "rotation":{"keys":[[0,0],[3,15]]}},
                          "opacity":{"keys":[[0,1],[2,1],[3,.25]]},"fade_in":.2,"fade_out":.3}]])
        out=self.render(p,"motion")
        self.color(self.pixels(out,.5)(29,32),"blue")
        self.color(self.pixels(out,.5)(80,32),"red")
        self.color(self.pixels(out,2)(58,32),"blue")
        self.color(self.pixels(out,2)(5,32),"red")

    def test_affine(self):
        p=self.project([[{"asset":"r","at":0,"duration":3}],
                        [{"asset":"b","at":0,"duration":3,"matrix":[.5,0,0,0,.5,0]}]])
        out=self.render(p,"matrix")
        px=self.pixels(out,1)
        self.color(px(10,10),"blue")
        self.color(px(60,50),"red")

    def test_audio_delays_mix_speed_noise(self):
        p=self.project(audio=[[{"asset":"r","at":.5,"duration":1.5,"speed":2,"gain_db":-3}],
                              [{"asset":"b","at":1,"duration":1,"denoise_db":3,"gain_db":-12,"fade_in":.1}]])
        out=self.render(p,"audio")
        raw=ff("-i",out,"-map","0:a:0","-ac","1","-ar","16000","-f","s16le","-")
        vals=struct.unpack("<"+"h"*(len(raw)//2),raw)
        self.assertGreaterEqual(len(vals),47900)
        self.assertLess(max(abs(x) for x in vals[:6000]),10)
        self.assertGreater(max(abs(x) for x in vals[10000:14000]),100)
        self.assertGreater(max(abs(x) for x in vals[22000:26000]),100)
        self.assertLess(max(abs(x) for x in vals[36000:]),10)

    def test_catalog(self):
        target=self.dir/"catalog"
        cmd=[sys.executable,str(ROOT/"nlvc.py"),"--ffmpeg",FF,"--ffprobe",FP,"catalog",
             str(self.dir/"red ' clip.mkv"),str(self.dir/"still.png"),"--asset-root",str(self.dir),
             "--out",str(target),"--step",".2","--max-frames","14","--audio-proxy"]
        subprocess.check_call(cmd)
        data=json.loads((target/"catalog.json").read_text())
        self.assertEqual(data["assets"]["asset002"]["kind"],"image")
        self.assertEqual(len(data["media"]["asset001"]["sheets"]),2)
        self.assertEqual(len(data["media"]["asset001"]["sheets"][1]["cells"]),2)
        for m in data["media"].values():
            for sheet in m["sheets"]:
                self.assertTrue((target/sheet["file"]).is_file())
        self.assertTrue((target/"asset001/audio.wav").is_file())
        self.assertTrue((target/"notes.md").is_file())

    def test_missing_stream_and_no_overwrite(self):
        p=self.project(audio=[[{"asset":"s","at":0,"duration":1}]])
        with self.assertRaises(nlvc.Invalid):
            nlvc.Compiler(p,PROFILE,self.dir,FF,FP)


if __name__=="__main__":
    unittest.main()
