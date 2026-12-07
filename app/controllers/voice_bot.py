"""Voice bot controller for managing conversation flow."""

import logging
import queue
import re
import sys
from datetime import datetime
from typing import Dict, List, Tuple

from app.configuration import Configuration, load_config
from app.services._core import close_http_session
from app.services.audio_io import AudioInput, AudioOutput
from app.services.llm import LLMService
from app.services.stt import STTService
from app.services.tts import TTSService
from app.services.vad import VADService

logger = logging.getLogger(__name__)

AUDIO_QUEUE_MAXSIZE = 250  # ~5s of 20ms audio frames
MAX_HISTORY_MESSAGES = 20
THAI_COMBINING_MARKS = frozenset(
    "\u0e31\u0e34\u0e35\u0e36\u0e37\u0e38\u0e39\u0e3a"
    "\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e"
)


def split_sentences(buffer: str, pattern: str, max_length: int) -> Tuple[List[str], str]:
    """Split streaming text buffer into TTS-ready chunks without breaking Thai marks."""
    matches = list(re.finditer(pattern, buffer))
    if matches:
        last_match_end = matches[-1].end()
        complete = buffer[:last_match_end].strip()
        remain = buffer[last_match_end:].strip()
        return ([complete] if complete else []), remain

    if len(buffer) >= max_length:
        # Prefer splitting on whitespace so words are not cut in half.
        space_idx = buffer.rfind(" ", 0, max_length + 1)
        if space_idx > 0:
            complete = buffer[:space_idx].strip()
            remain = buffer[space_idx:].strip()
            return ([complete] if complete else []), remain

        # No whitespace: leave the trailing consonant/combining cluster in remain
        # so an incoming or adjacent Thai vowel/tone mark is never orphaned.
        cut = max_length - 1 if len(buffer) == max_length and max_length > 1 else max_length
        while cut > 1 and cut < len(buffer) and buffer[cut] in THAI_COMBINING_MARKS:
            cut -= 1
        return [buffer[:cut]], buffer[cut:]

    return [], buffer


def llm_to_tts(
    messages: List[Dict[str, str]],
    llm: LLMService,
    tts: TTSService,
    audio_output: AudioOutput,
    sentence_pattern: str,
    max_buffer_length: int,
) -> str:
    """Stream LLM response and enqueue synthesized speech clips."""
    full_text = ""
    buffer = ""

    try:
        for chunk in llm.stream(messages):
            logger.debug("LLM chunk: %s", chunk)
            full_text += chunk
            buffer += chunk

            sentences, buffer = split_sentences(buffer, sentence_pattern, max_buffer_length)
            for sentence in sentences:
                sentence = sentence.strip()
                if not sentence:
                    continue
                mp3 = tts.fetch_mp3(sentence)
                if mp3:
                    audio_output.enqueue(mp3)

        if buffer.strip():
            mp3 = tts.fetch_mp3(buffer)
            if mp3:
                audio_output.enqueue(mp3)

    except Exception as exc:
        logger.error("Error in LLM to TTS pipeline: %s", exc)

    return full_text


def build_system_prompt(today: str, payment_due_day: int) -> str:
    """Build system prompt for the AI call center bot."""
    return f"""
วันนี้วันที่ {today}

คุณคือ AI Call Center ภาษาไทย

หน้าที่:
โทรแจ้งเตือนค่าบริการอินเทอร์เน็ต

ลักษณะการพูด:
- สุภาพ
- ตอบสั้น
- เหมือนพนักงาน Call Center จริง
- ไม่เกิน 1-2 ประโยค
- ห้ามตอบยาว
- ห้ามใช้ markdown

ข้อมูล:
- ครบกำหนดชำระทุกวันที่ {payment_due_day} ของเดือน
- หากลูกค้าถามยอด ให้ตอบว่ากรุณาตรวจสอบผ่าน SMS หรือแอปพลิเคชันครับ
- หากลูกค้าบอกว่าจะจ่ายแล้ว ให้กล่าวขอบคุณ
- หากลูกค้าไม่สะดวก ให้ถามเวลาที่สะดวกติดต่อกลับ
"""


def process_transcript(
    transcript: str,
    messages: List[Dict[str, str]],
    llm: LLMService,
    tts: TTSService,
    audio_output: AudioOutput,
    config: Configuration,
    max_history: int = MAX_HISTORY_MESSAGES,
) -> str:
    """Run one conversation turn and keep history valid and bounded."""
    today = datetime.now().strftime("%d/%m/%Y")
    messages[0]["content"] = build_system_prompt(today, config.business.payment_due_day)
    messages.append({"role": "user", "content": transcript})

    reply = llm_to_tts(
        messages,
        llm,
        tts,
        audio_output,
        config.text_processing.sentence_pattern,
        config.text_processing.max_buffer_length,
    )

    if reply.strip():
        messages.append({"role": "assistant", "content": reply})
    else:
        # Roll back unanswered user message so failed LLM turns do not corrupt history.
        messages.pop()

    if len(messages) > max_history + 1:
        messages[1:] = messages[-max_history:]

    return reply


def _drain_queue(q: queue.Queue) -> None:
    """Discard any buffered frames from queue without blocking."""
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return


def main() -> None:
    """Main entry point for the voice bot application."""
    audio_input = None
    audio_output = None

    try:
        config = load_config()
        logger.info("Configuration loaded successfully")

        today = datetime.now().strftime("%d/%m/%Y")
        messages: List[Dict[str, str]] = [
            {
                "role": "system",
                "content": build_system_prompt(today, config.business.payment_due_day),
            }
        ]

        audio_input_q: queue.Queue = queue.Queue(maxsize=AUDIO_QUEUE_MAXSIZE)
        vad = VADService(config)
        audio_output = AudioOutput(config)
        audio_input = AudioInput(config, audio_input_q)
        stt = STTService(config)
        llm = LLMService(config)
        tts = TTSService(config)

        audio_input.start()

        logger.info("=" * 50)
        logger.info("Realtime Thai Voice Call Bot")
        logger.info("=" * 50)
        logger.info("Press Ctrl+C to stop")
        logger.info("=" * 50)

        while True:
            frame = audio_input_q.get()
            segment = vad.process(frame)

            if not segment:
                continue

            if len(segment) < config.audio.min_audio_bytes:
                logger.debug("Segment too short: %d bytes", len(segment))
                continue

            # Mute mic while processing and playing reply to prevent self-talk feedback loops.
            audio_input.set_muted(True)
            try:
                logger.info("Transcribing user audio...")
                transcript = stt.transcribe(segment)

                if not transcript:
                    logger.info("No speech detected")
                    continue

                logger.info("User: %s", transcript)
                logger.info("Generating bot response...")
                process_transcript(transcript, messages, llm, tts, audio_output, config)
                audio_output.wait_until_done()
            finally:
                _drain_queue(audio_input_q)
                vad.reset()
                audio_input.set_muted(False)

    except KeyboardInterrupt:
        logger.info("Shutting down voice bot")
        sys.exit(0)
    except Exception as exc:
        logger.error("Fatal error: %s", exc, exc_info=True)
        sys.exit(1)
    finally:
        if audio_input is not None:
            audio_input.stop()
        if audio_output is not None:
            audio_output.close()
        close_http_session()
        logger.info("Voice bot stopped")
