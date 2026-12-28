import asyncio
import concurrent.futures
import os
import tempfile
import typing

from helpers.core.decorators import capture_response
from helpers.core.logger import logger
from helpers.core.registry import register_job
from helpers.core.requirements import Requirement


@register_job(
    module_name="shazam",
    requires=Requirement(
        pip_modules=["pyaudiowpatch", "shazamio", "soundfile", "numpy"],
        setup_hint="Run install.bat again and tick Song recognition.",
    ),
    summary="Identify the song currently playing",
)
@capture_response
def identify_song(queue: bool = False) -> str:
    """
    [STANDALONE JOB] Identifies the song currently playing through the computer's
    speakers or headphones by recording a few seconds of system audio and matching
    it against Shazam, and can add what it finds to the Spotify queue.

    Args:
        queue (bool): True to also queue the song on Spotify once it is named.

    Returns:
        str: "<title> by <artist>" or a not-found / error message.
    """
    wav_path = _record_loopback_wav(seconds=5)
    if wav_path is None:
        return "I couldn't capture system audio. Make sure something is playing."
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            track = pool.submit(asyncio.run, _recognize(wav_path)).result()
    finally:
        try:
            os.remove(wav_path)
        except OSError:
            pass
    if not track:
        return "I couldn't recognize that song. Try again during the chorus."

    named = f"This is {track['title']} by {track['artist']}."
    if not queue:
        return named
    return f"{named} {_queue_on_spotify(track)}"


def _queue_on_spotify(track: typing.Dict[str, str]) -> str:
    """The hand-off that made 'what is this, and queue it' one request."""
    from helpers.core.registry import ServiceRegistry

    spotify = ServiceRegistry.get_service_instance("spotify")
    if spotify is None:
        return "Spotify isn't running here, so I couldn't queue it."
    try:
        return spotify.add_to_queue(title=track["title"], artist=track["artist"])
    except Exception as e:
        logger.log_error(str(e), "shazam.queue")
        return f"I couldn't queue it: {e}"


def _record_loopback_wav(seconds: int) -> typing.Optional[str]:
    try:
        import soundfile as sf

        from helpers.voice import loopback

        heard = loopback.record(seconds)
        if heard is None:
            return None
        tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        tmp.close()
        sf.write(tmp.name, *heard)
        return tmp.name
    except Exception as e:
        logger.log_error(str(e), "shazam._record_loopback_wav")
        return None


async def _recognize(wav_path: str) -> typing.Optional[typing.Dict[str, str]]:
    try:
        from shazamio import Shazam

        out = await Shazam().recognize(wav_path)
        if not out.get("matches"):
            return None
        track = out.get("track", {})
        return {
            "title": track.get("title", "Unknown title"),
            "artist": track.get("subtitle", "Unknown artist"),
        }
    except Exception as e:
        logger.log_error(str(e), "shazam._recognize")
        return None
