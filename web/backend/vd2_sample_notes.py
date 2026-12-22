"""VD2 sample notes and export labels, bound to the individual capture."""
import base64
import hashlib
import json
import math
import re

import numpy as np


MAX_AUDIO = 1024 * 1024


def validate_voice(note):
    if note is None:
        return None
    if not isinstance(note, dict) or set(note) != {"mime", "data", "transcript"}:
        raise ValueError("Invalid sample voice note")
    mime, data, text = note["mime"], note["data"], note["transcript"]
    if not all(isinstance(s, str) for s in (mime, data, text)) or len(text) > 4000 or "\0" in text:
        raise ValueError("Invalid sample note text")
    if len(data) > 4 * ((MAX_AUDIO + 2) // 3):
        raise ValueError("Voice note exceeds 1 MiB")
    audio = base64.b64decode(data, validate=True)
    valid = {"audio/webm": audio.startswith(b"\x1aE\xdf\xa3"), "audio/ogg": audio.startswith(b"OggS"),
             "audio/mp4": audio[4:8] == b"ftyp", "audio/wav": audio.startswith(b"RIFF") and audio[8:12] == b"WAVE"}
    if not valid.get(mime) or len(audio) > MAX_AUDIO:
        raise ValueError("Use a WebM, Ogg, MP4 or WAV voice note up to 1 MiB")
    return dict(note)


def note_metadata(note):
    if not note:
        return {}
    audio = base64.b64decode(note["data"], validate=True)
    return {"voice_note": {"dataset": "/metadata/voice_note", "mime": note["mime"],
                           "size_bytes": len(audio), "sha256": hashlib.sha256(audio).hexdigest(),
                           "transcript": note["transcript"]}}


def write_sample_notes(group, description, note):
    if description:
        group.attrs["sample_description"] = description
    if note:
        attrs = note_metadata(note)["voice_note"]
        audio = base64.b64decode(note["data"], validate=True)
        dataset = group.create_dataset("voice_note", data=np.frombuffer(audio, dtype=np.uint8))
        dataset.attrs.update({k: v for k, v in attrs.items() if k != "dataset"})


def export_stem(sample, handle):
    """Use actual pre-run readings. Preserve the legacy stem if unavailable."""
    if "metadata" not in handle:
        return sample
    attrs = handle["metadata"].attrs
    try:
        machine = json.loads(attrs.get("machine_before", "{}"))
        direct = machine.get("direct_tango") or {}
        values = (machine.get("streak_control") or {}).get("values") or {}
        optics = direct.get("optics") or json.loads(attrs.get("kymera_settings", "{}"))
        camera = direct.get("camera") or json.loads(attrs.get("streak_camera_settings", "{}"))
        centre = float(optics.get("wavelength_nm", values.get("wavelength_nm")))
        grating = float(optics.get("grating_index") or optics.get("grating", values.get("grating")))
        gain = float(camera.get("mcp_gain", values.get("mcp_gain")))
        sweep = str(direct.get("time_range") or attrs.get("time_range") or values.get("time_range"))
        sweep = sweep.lower().replace("µ", "u").replace("μ", "u").replace(" ", "")
        if (not re.fullmatch(r"\d+(?:\.\d+)?(?:ps|ns|us|ms|s)", sweep)
                or not math.isfinite(centre) or centre <= 0 or not grating.is_integer() or grating < 1
                or not gain.is_integer() or gain < 0):
            return sample
        from vd2_tango_optics import VD2_GRATING_BLAZE_NM
        blaze = optics.get("blaze_wavelength_nm") or VD2_GRATING_BLAZE_NM.get(int(grating))
        tag = f"G{grating:g}"
        if blaze and math.isfinite(float(blaze)) and float(blaze) > 0:
            tag += f"_Blaze{float(blaze):g}"
        return f"{sample}_{centre:.8g}nm_{tag}_{sweep}_X{gain:g}"
    except (AttributeError, TypeError, ValueError):
        return sample

