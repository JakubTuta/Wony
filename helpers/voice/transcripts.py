"""A recorded meeting to text, on this computer.

Its own copy of the speech model, multilingual and loaded only for this, so voice
commands (helpers/voice/recognizer.py, English) are not held up. The two tracks are
read apart, which is what says whether a line is yours or the others'; on
speakers the microphone hears the others too, and those doubled lines go.
"""
import difflib
import re
import typing

import numpy as np

from helpers.core.logger import logger
from helpers.voice import recorder

YOU, OTHERS = "You", "Others"
# Meetings are cut into pieces this long, so hours of audio fit in memory.
_PIECE_SECONDS = 600
_CUT_SEARCH_SECONDS = 15
# The same words within this many seconds on both tracks are one voice, heard twice.
_ECHO_SECONDS = 3.0
_ECHO_LIKENESS = 0.6


class Line(typing.NamedTuple):
    start: float
    end: float
    who: str
    text: str


def model_choice() -> typing.Tuple[str, str, str]:
    """(model, device, compute type). Also what setup downloads."""
    from helpers.system.compute import stt_device

    device, compute_type = stt_device()
    return ("large-v3-turbo" if device == "cuda" else "small"), device, compute_type


def _load_model() -> typing.Any:
    from helpers.voice.recognizer import _load_whisper

    name, device, compute_type = model_choice()
    try:
        return _load_whisper(name, device, compute_type)
    except Exception as e:
        if device == "cpu":
            raise
        logger.log_error(str(e), "transcripts.gpu")
        return _load_whisper("small", "cpu", "int8")


def transcribe(you_path: str, others_path: str) -> typing.Tuple[typing.List[Line], str]:
    """(what was said, in order, the language's code). Raises when the speech
    model cannot run."""
    tracks = [(YOU, recorder.read_track(you_path)), (OTHERS, recorder.read_track(others_path))]
    tracks = [(who, samples) for who, samples in tracks if samples.size and np.abs(samples).max() > 0.001]
    if not tracks:
        return [], ""

    model = _load_model()
    # The language of whoever spoke most, heard over the start of each, decides both.
    heard = [(_speech(model, samples), who, samples) for who, samples in tracks]
    language = max(heard, key=lambda h: h[0][0])[0][1]

    lines: typing.List[Line] = []
    for _found, who, samples in heard:
        for offset, piece in _pieces(samples):
            segments, _info = model.transcribe(
                piece, language=language or None, beam_size=5, vad_filter=True,
                condition_on_previous_text=False,
            )
            lines += [
                Line(offset + s.start, offset + s.end, who, s.text.strip()) for s in segments if _sure(s)
            ]
    return _without_echo(sorted(lines)), language


def _speech(model: typing.Any, samples: np.ndarray) -> typing.Tuple[float, str]:
    """(seconds of speech near the start, its language)."""
    _segments, info = model.transcribe(samples[: _PIECE_SECONDS * recorder.RATE], beam_size=1, vad_filter=True)
    return float(getattr(info, "duration_after_vad", 0.0) or 0.0), str(info.language or "")


def _sure(segment: typing.Any) -> bool:
    """Not Whisper filling silence with fluent words (helpers/voice/recognizer.py)."""
    return bool((segment.text or "").strip()) and not (
        float(getattr(segment, "no_speech_prob", 0.0) or 0.0) > 0.6
        or float(getattr(segment, "avg_logprob", 0.0) or 0.0) < -1.0
    )


def _pieces(samples: np.ndarray) -> typing.Iterator[typing.Tuple[float, np.ndarray]]:
    """(seconds in, samples), cut at the quietest moment near every ten minutes."""
    step, search, window = _PIECE_SECONDS * recorder.RATE, _CUT_SEARCH_SECONDS * recorder.RATE, recorder.RATE // 10
    start = 0
    while len(samples) - start > step + search:
        near = samples[start + step - search : start + step + search]
        loudness = [float(np.abs(near[i : i + window]).mean()) for i in range(0, len(near) - window, window)]
        cut = start + step - search + int(np.argmin(loudness)) * window + window // 2
        yield start / recorder.RATE, samples[start:cut]
        start = cut
    yield start / recorder.RATE, samples[start:]


def _words(text: str) -> typing.List[str]:
    return re.findall(r"\w+", text.lower())


def _without_echo(lines: typing.List[Line]) -> typing.List[Line]:
    """Your lines that only repeat what the others' track has at that moment."""
    others = [line for line in lines if line.who == OTHERS]

    def echoed(line: Line) -> bool:
        said = _words(line.text)
        near = [
            word for other in others
            if other.start <= line.end + _ECHO_SECONDS and other.end >= line.start - _ECHO_SECONDS
            for word in _words(other.text)
        ]
        if not said or not near:
            return False
        shared = sum(block.size for block in difflib.SequenceMatcher(None, said, near, autojunk=False).get_matching_blocks())
        return shared / len(said) >= _ECHO_LIKENESS

    return [line for line in lines if line.who != YOU or not echoed(line)]


def as_text(lines: typing.Sequence[Line]) -> str:
    """"[00:01:23] You: …", one paragraph for each turn of speaking."""
    turns: typing.List[typing.List[typing.Any]] = []
    for line in lines:
        if turns and turns[-1][1] == line.who and line.start - turns[-1][3] < 30:
            turns[-1][2].append(line.text)
            turns[-1][3] = line.end
        else:
            turns.append([line.start, line.who, [line.text], line.end])
    return "\n".join(
        f"[{int(start) // 3600:02d}:{int(start) // 60 % 60:02d}:{int(start) % 60:02d}] {who}: {' '.join(said)}"
        for start, who, said, _end in turns
    )
