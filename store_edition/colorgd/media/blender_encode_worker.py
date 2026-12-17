"""Encode ColorGD's graded frames into a video with Blender's movie writer.

Run by ColorGD in a background Blender (Blender Extensions edition):

    blender --background --factory-startup --python blender_encode_worker.py -- job.json

The frames are half-float EXR files ``f_000000.exr`` ... that ColorGD writes
into the job folder while this process runs.  Each frame is waited for right
before it is rendered and deleted once it is encoded, so the folder never
holds more than a few.  The frame values are the final display-encoded
values: they reach the encoder unchanged ("Non-Color" strip, "Raw" view).
If the job folder disappears (export cancelled, ColorGD closed) the process
quits.
"""
import json
import os
import sys
import time

import bpy

WAIT_LIMIT = 300.0  # seconds without a new frame before giving up


def log(msg):
    print("ColorGD encoder: %s" % msg, flush=True)


def main():
    job_path = sys.argv[sys.argv.index("--") + 1]
    with open(job_path, encoding="utf-8") as fh:
        job = json.load(fh)
    folder, count = job["frames"], int(job["count"])

    def frame_file(i):
        return os.path.join(folder, "f_%06d.exr" % i)

    sc = bpy.context.scene
    for ob in list(sc.objects):
        bpy.data.objects.remove(ob)
    se = sc.sequence_editor_create()
    strips = se.strips if hasattr(se, "strips") else se.sequences
    st = strips.new_image("graded", frame_file(0), channel=1, frame_start=1)
    for i in range(1, count):
        st.elements.append(os.path.basename(frame_file(i)))
    st.colorspace_settings.name = "Non-Color"
    sc.sequencer_colorspace_settings.name = "Non-Color"
    sc.view_settings.view_transform = "Raw"
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0.0
    sc.view_settings.gamma = 1.0
    if job.get("audio"):
        snd = strips.new_sound("audio", job["audio"], channel=2, frame_start=1)
        fps = job["fps"][0] / float(job["fps"][1])
        cut = int(round(float(job.get("audio_start", 0.0)) * fps))
        if cut > 0:
            snd.frame_start = 1 - cut
            if hasattr(snd, "frame_offset_start"):
                snd.frame_offset_start = cut
    sc.frame_start, sc.frame_end = 1, count
    r = sc.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = int(job["width"]), int(job["height"]), 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1.0
    r.fps, r.fps_base = int(job["fps"][0]), float(job["fps"][1])
    r.use_sequencer = True
    r.use_compositing = False
    r.use_file_extension = False
    r.filepath = job["output"]
    im = r.image_settings
    if hasattr(im, "media_type"):
        im.media_type = "VIDEO"
    im.file_format = "FFMPEG"
    im.color_mode = "RGB"
    ff = r.ffmpeg
    ff.format = job["container"]
    ff.codec = job["codec"]
    try:
        im.color_depth = job["depth"]
    except TypeError:
        if job["depth"] != "8":
            raise RuntimeError("this Blender cannot write %s-bit %s video" % (job["depth"], job["codec"]))
    for k, v in job.get("settings", {}).items():
        setattr(ff, k, v)
    if job["codec"] in ("H264", "H265"):
        if job["rate_mode"] == "CRF":
            crf = int(job["crf"])
            names = [e.identifier for e in ff.bl_rna.properties["constant_rate_factor"].enum_items]
            if "CUSTOM" in names and hasattr(ff, "custom_constant_rate_factor"):
                ff.constant_rate_factor = "CUSTOM"
                ff.custom_constant_rate_factor = crf
            else:   # older Blender: the nearest of its quality presets
                presets = {"LOSSLESS": 0, "PERC_LOSSLESS": 17, "HIGH": 20, "MEDIUM": 23, "LOW": 26,
                           "VERYLOW": 29, "LOWEST": 32}
                ff.constant_rate_factor = min((n for n in presets if n in names), key=lambda n: abs(presets[n] - crf))
        else:
            ff.constant_rate_factor = "NONE"
            ff.video_bitrate = ff.maxrate = int(job["bitrate_k"])
            ff.buffersize = int(job["bitrate_k"]) * 2
        ff.ffmpeg_preset = "GOOD"
    if job.get("audio"):
        ff.audio_codec = job["audio_codec"]
        if job["audio_codec"] == "AAC":
            ff.audio_bitrate = int(job["audio_bitrate"])
    else:
        ff.audio_codec = "NONE"

    def wait_for_frame(scene, *_args):
        i = scene.frame_current - 1
        path = frame_file(i)
        t0 = time.time()
        while not os.path.exists(path):
            if not os.path.isdir(folder):
                log("job folder removed, stopping")
                os._exit(4)
            if time.time() - t0 > WAIT_LIMIT:
                log("no frame %d after %d s, stopping" % (i, WAIT_LIMIT))
                os._exit(5)
            time.sleep(0.01)

    def drop_frame(scene, *_args):
        try:
            os.remove(frame_file(scene.frame_current - 1))
        except OSError:
            pass

    bpy.app.handlers.render_pre.append(wait_for_frame)
    bpy.app.handlers.render_post.append(drop_frame)
    log("encoding %d frames to %s" % (count, job["output"]))
    bpy.ops.render.render(animation=True)
    log("done")


try:
    main()
except Exception as exc:  # reported to ColorGD through the log and the exit code
    import traceback
    traceback.print_exc()
    log("error: %s" % exc)
    sys.stdout.flush()
    os._exit(3)
