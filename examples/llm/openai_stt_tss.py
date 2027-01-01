"""Run a spoken process-mining query.

Install `openai[realtime]`, `requests`, PyAudio, and FFmpeg to run the example.
Set `PM4PY_OPENAI_API_KEY` or `OPENAI_API_KEY` before running it.
"""

import base64
import importlib.util
import os
import shutil
import subprocess
import sys
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

import pm4py
from pm4py.util import constants, exec_utils


class Parameters(Enum):
    API_KEY: str = "api_key"
    MODEL: str = "openai_model"
    RECORDING_DURATION: str = "recording_duration"
    VOICE: str = "voice"
    PLAY_SOUND: str = "play_sound"
    MAX_LEN: str = "max_len"


def check_ffmpeg_installed():
    return shutil.which("ffmpeg") is not None


def _pcm_to_mp3(pcm: bytes | bytearray, sample_rate: int) -> bytes:
    return subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-f",
            "mp3",
            "pipe:1",
        ],
        input=pcm,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def _record_mp3(recording_duration: int) -> bytes:
    import pyaudio

    sample_rate = 44100
    chunk_size = 1024
    audio = pyaudio.PyAudio()
    try:
        stream = audio.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=sample_rate,
            input=True,
            frames_per_buffer=chunk_size,
        )
        try:
            print("Recording...")
            frames = [
                stream.read(chunk_size)
                for _ in range(int(sample_rate / chunk_size * recording_duration))
            ]
            print("Finished recording.")
        finally:
            stream.close()
    finally:
        audio.terminate()

    return _pcm_to_mp3(b"".join(frames), sample_rate)


def speech_to_text(
    sound_file_path: str | None = None,
    parameters: dict[Any, Any] | None = None,
) -> str:
    """Transcribe an audio file or record from the microphone and transcribe it.

    Parameters can override the API key, the model (gpt-transcribe by default),
    and the microphone recording duration (10 seconds by default).
    """
    from openai import OpenAI

    parameters = {} if parameters is None else parameters
    api_key = exec_utils.get_param_value(
        Parameters.API_KEY, parameters, constants.OPENAI_API_KEY
    )
    model = exec_utils.get_param_value(
        Parameters.MODEL, parameters, constants.OPENAI_DEFAULT_STT_MODEL
    )
    recording_duration = exec_utils.get_param_value(
        Parameters.RECORDING_DURATION, parameters, 10
    )

    if sound_file_path is None:
        audio_file = ("recording.mp3", _record_mp3(recording_duration), "audio/mpeg")
    else:
        audio_file = Path(sound_file_path)

    with OpenAI(api_key=api_key) as client:
        return client.audio.transcriptions.create(model=model, file=audio_file).text


def _realtime_speech(client, text: str, model: str, voice: str) -> bytes:
    sample_rate = 24000
    pcm = bytearray()

    with client.realtime.connect(model=model) as connection:
        connection.response.create(
            response={
                "output_modalities": ["audio"],
                "audio": {
                    "output": {
                        "format": {"type": "audio/pcm", "rate": sample_rate},
                        "voice": voice,
                    }
                },
                "instructions": "Read the supplied text aloud exactly as written.",
                "input": [
                    {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": text}],
                    }
                ],
            }
        )

        while True:
            event = connection.recv()
            if event.type == "response.output_audio.delta":
                pcm.extend(base64.b64decode(event.delta))
            elif event.type == "error":
                raise RuntimeError(event.error.message)
            elif event.type == "response.done":
                if event.response.status != "completed":
                    raise RuntimeError(
                        f"Speech generation ended with status {event.response.status}."
                    )
                break

    if not pcm or len(pcm) % 2:
        raise RuntimeError("The response did not contain complete PCM audio.")

    return _pcm_to_mp3(pcm, sample_rate)


def text_to_speech(stri: str, parameters: dict[Any, Any] | None = None) -> str:
    """Generate an MP3 and return its path. Playback is enabled by default.

    Parameters can override the API key, model, voice, playback, and input
    length limit. The defaults are gpt-realtime-2.1-mini, alloy, and 4096
    characters. Realtime models require the SDK's realtime extra and FFmpeg.
    """
    from openai import OpenAI

    parameters = {} if parameters is None else parameters
    api_key = exec_utils.get_param_value(
        Parameters.API_KEY, parameters, constants.OPENAI_API_KEY
    )
    model = exec_utils.get_param_value(
        Parameters.MODEL, parameters, constants.OPENAI_DEFAULT_TTS_MODEL
    )
    voice = exec_utils.get_param_value(
        Parameters.VOICE, parameters, constants.OPENAI_DEFAULT_TTS_VOICE
    )
    max_len = exec_utils.get_param_value(Parameters.MAX_LEN, parameters, 4096)
    play_sound = exec_utils.get_param_value(Parameters.PLAY_SOUND, parameters, True)

    if len(stri) > max_len:
        stri = stri[:max_len]

    with OpenAI(api_key=api_key) as client:
        if model.startswith("gpt-realtime"):
            audio = _realtime_speech(client, stri, model, voice)
        else:
            audio = client.audio.speech.create(
                model=model, voice=voice, input=stri, response_format="mp3"
            ).content

    with NamedTemporaryFile(suffix=".mp3", delete=False) as speech_file:
        speech_file.write(audio)
        speech_file_path = speech_file.name

    if play_sound:
        if importlib.util.find_spec("pygame"):
            import pygame

            pygame.mixer.init()
            pygame.mixer.music.load(speech_file_path)
            pygame.mixer.music.play()
            clock = pygame.time.Clock()

            while pygame.mixer.music.get_busy():
                clock.tick(10)
        elif sys.platform == "darwin":
            subprocess.call(("open", speech_file_path))
        elif os.name == "nt":
            os.startfile(speech_file_path)
        elif os.name == "posix":
            subprocess.call(("xdg-open", speech_file_path))

    return speech_file_path


if __name__ == "__main__":
    if not check_ffmpeg_installed():
        raise SystemExit("Install FFmpeg and add it to PATH.")

    if not importlib.util.find_spec("pyaudio"):
        raise SystemExit("Install PyAudio to record from the microphone.")

    api_key = constants.OPENAI_API_KEY or os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise SystemExit("Set PM4PY_OPENAI_API_KEY or OPENAI_API_KEY.")

    log_path = (
        Path(__file__).resolve().parents[2]
        / "tests/compressed_input_data/15_bpic2020_permit_log_1t_per_variant.xes.gz"
    )
    log = pm4py.read_xes(str(log_path))
    var_abstr = pm4py.llm.abstract_variants(log)
    parameters = {Parameters.API_KEY: api_key, Parameters.RECORDING_DURATION: 6}

    print("Please say your question:")
    user_inquiry = speech_to_text(parameters=parameters)
    print("This is your question:", user_inquiry)

    print(
        "The example reads the question and answer aloud using an AI-generated voice."
    )
    text_to_speech(user_inquiry, parameters=parameters)

    prompt = var_abstr + "\n\n" + user_inquiry
    response = pm4py.llm.openai_query(prompt, api_key=api_key)
    print("This is the response of the OpenAI model:", response)
    text_to_speech(response, parameters=parameters)
