"""Voice, fully local (faster-whisper on the CPU). Nothing leaves the PC.
Optional: needs install-voice.cmd run once (adds faster-whisper + sounddevice, ~150 MB,
and the speech model downloads on first use, ~140 MB for base.en).

Two modes:
  PushToTalk   - hold the mic button (0.1.0 behaviour, kept).
  LiveListener - always on after Start. Cuts speech into sentences by itself (energy endpointing,
                 then Silero VAD inside faster-whisper drops noise), so there is no box to click.
                 Ends on "dismiss Jarvis" or "you are dismissed" (also "you're dismissed").
"""
import collections
import queue
import re
import threading
import time

LEVEL = [0.0, 0.0, False]   # rms, when, talking: drives the pill's voice meter
EARLY_MIN_FRAMES = 10 ** 6  # 0.3.2: early start OFF. It cut "open ... Claude Duet" in two (17 Dec); instant commands made it unneeded
EARLY_GAP_FRAMES = 8        # ... a 240 ms pause hands that much over, the rest follows

RATE = 16000
FRAME = 480                 # 30 ms
PREROLL_FRAMES = 10         # keep 300 ms before speech starts, so first word isn't clipped
START_FRAMES = 3            # 90 ms of speech opens a sentence
END_SILENCE_FRAMES = 18     # ~540 ms of quiet closes it (0.3.2: was 700 ms)
MAX_FRAMES = 15 * RATE // FRAME   # a sentence is cut at 15 s
MIN_SPEECH_S = 0.35
import os
MODEL_NAME = "base.en"      # fast + accurate for English on a laptop CPU; "small.en" if it mishears
HINT = ("Jarvis. Open Claude. Open Claude Duet. Close tab. Close two tabs. Reopen the tabs. New tab. Next tab. "
        "Open Chrome, Edge, Outlook, Excel, Word, Notepad, WhatsApp, Spotify. Go back. Refresh. Scroll down. "
        "Dismiss Jarvis. You are dismissed.")

# Whisper's well-known "heard nothing" outputs on silence/noise.
JUNK = {"", "you", "thank you", "thanks for watching", "bye", "uh", "um", "hmm", "so", "okay"}

_DISMISS = [
    re.compile(r"\bdismiss(ed)?\W+(j[ae]r\W*v[aeiu]s|jarvis|jervis|travis|charvis)\b"),
    re.compile(r"\bdismiss(ed)?\W+(sky\W*dive|skydive|sky ?drive|sky ?die)\b"),   # old name, kept as a fallback
    re.compile(r"\b(you\W*re|you are|your)\W+dismissed\b"),
]
_STOP = re.compile(r"^(stop|cancel|stop stop|stop it|stop now|abort|halt|pause|pause it|pause that|pause jarvis|stop jarvis|jarvis stop|jarvis pause)\W*$")


def norm(text):
    t = text.lower().replace("’", "'")
    t = re.sub(r"[^a-z' ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def is_dismiss(text):
    t = norm(text)
    return any(p.search(t) for p in _DISMISS)


def is_stop(text):
    return bool(_STOP.match(norm(text)))


def is_junk(text):
    return norm(text).replace("'", "") in JUNK


def model_source():
    """0.3: the base.en speech model ships inside the zip (Jarvis\\models\\base.en), so there is no download.
    Falls back to the model name (downloads once) only if that folder is missing."""
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.environ.get("JARVIS_MODEL_DIR"), os.path.join(os.path.dirname(here), "models", MODEL_NAME)):
        if p and os.path.isfile(os.path.join(p, "model.bin")) and os.path.isfile(os.path.join(p, "config.json")):
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            return p
    return MODEL_NAME


def available():
    try:
        import sounddevice  # noqa: F401
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


class Transcriber:
    """One shared model, loaded once (first load ~2-4 s, then each sentence ~0.3-1 s on CPU)."""
    def __init__(self, model_name=MODEL_NAME):
        self.model_name, self.model = model_name, None
        self.lock = threading.Lock()

    def load(self):
        with self.lock:
            if self.model is None:
                from faster_whisper import WhisperModel
                self.model = WhisperModel(model_source() if self.model_name == MODEL_NAME else self.model_name,
                                          device="cpu", compute_type="int8")

    def __call__(self, audio):
        self.load()
        with self.lock:
            # 0.3.7 speed: the endpointer already cut out the silence, so no second VAD pass; greedy decode, no timestamps
            segs, _ = self.model.transcribe(audio, language="en", vad_filter=False, beam_size=1, without_timestamps=True,
                                            initial_prompt=HINT, condition_on_previous_text=False)
            return " ".join(s.text.strip() for s in segs).strip()


_shared = None


def shared_transcriber():
    global _shared
    if _shared is None:
        _shared = Transcriber()
    return _shared


class PushToTalk:
    def __init__(self, transcriber=None):
        self.frames, self.stream = [], None
        self.tr = transcriber or shared_transcriber()

    def start(self):
        import sounddevice as sd
        self.frames = []
        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                     callback=lambda d, n, t, s: self.frames.append(d.copy()))
        self.stream.start()

    def stop_and_transcribe(self):
        import numpy as np
        if self.stream:
            self.stream.stop()
            self.stream.close()
            self.stream = None
        if not self.frames:
            return ""
        audio = np.concatenate(self.frames)[:, 0]
        if len(audio) < RATE * 0.4:
            return ""
        return self.tr(audio)


class Endpointer:
    """Feeds 30 ms frames, returns a finished sentence (float32 array) when the speaker pauses."""
    def __init__(self):
        import numpy as np
        self.np = np
        self.floor = 0.004
        self.pre = collections.deque(maxlen=PREROLL_FRAMES)
        self.cur, self.speech_run, self.quiet_run, self.talking = [], 0, 0, False

    def feed(self, frame):
        np = self.np
        rms = float(np.sqrt(np.mean(frame * frame))) if len(frame) else 0.0
        loud = rms > max(self.floor * 3.0, 0.006)
        LEVEL[0], LEVEL[1], LEVEL[2] = rms, time.time(), self.talking or loud
        if not self.talking:
            if not loud:   # learn the room's noise level only while nobody is talking
                self.floor = 0.95 * self.floor + 0.05 * rms
            self.pre.append(frame)
            self.speech_run = self.speech_run + 1 if loud else 0
            if self.speech_run >= START_FRAMES:
                self.talking, self.cur, self.quiet_run = True, list(self.pre), 0
            return None
        self.cur.append(frame)
        self.quiet_run = 0 if loud else self.quiet_run + 1
        if self.quiet_run >= END_SILENCE_FRAMES or len(self.cur) >= MAX_FRAMES or \
                (len(self.cur) >= EARLY_MIN_FRAMES and self.quiet_run >= EARLY_GAP_FRAMES):
            audio = np.concatenate(self.cur)
            self.talking, self.cur, self.speech_run = False, [], 0
            self.pre.clear()
            if len(audio) - self.quiet_run * FRAME < RATE * MIN_SPEECH_S:
                return None
            return audio
        return None


class LiveListener:
    """Always-on listening. on_text(text) gets each sentence; on_dismiss() fires once on the
    dismiss phrase, then the mic closes. source=None uses the real mic (sounddevice)."""
    def __init__(self, on_text, on_dismiss, on_state=None, transcriber=None):
        self.on_text, self.on_dismiss = on_text, on_dismiss
        self.on_state = on_state or (lambda s: None)
        self.tr = transcriber or shared_transcriber()
        self.q = queue.Queue(maxsize=8)
        self.running = False
        self.stream = None
        self.ep = Endpointer()
        self.worker = None

    # -- audio in --
    def _frames(self, block):
        mono = block[:, 0] if getattr(block, "ndim", 1) > 1 else block
        for i in range(0, len(mono) - FRAME + 1, FRAME):
            yield mono[i:i + FRAME]

    def feed_block(self, block):
        for f in self._frames(block):
            sent = self.ep.feed(f)
            if sent is not None:
                try:
                    self.q.put_nowait(sent)
                except queue.Full:   # never block the audio thread; drop the oldest
                    try:
                        self.q.get_nowait()
                    except queue.Empty:
                        pass
                    self.q.put_nowait(sent)

    # -- sentences out --
    def _work(self):
        while self.running:
            try:
                audio = self.q.get(timeout=0.2)
            except queue.Empty:
                continue
            if audio is None:
                break
            self.on_state("thinking")
            try:
                text = self.tr(audio)
            except Exception as e:
                self.on_state(f"error: {e}")
                continue
            if not self.running:
                break
            if is_junk(text):
                self.on_state("listening")
                continue
            if is_dismiss(text):
                self.stop()
                self.on_dismiss()
                return
            try:
                self.on_text(text)
            except Exception as e:   # 0.3.3: a fault after hearing never kills listening (0.3.2 went deaf this way)
                self.on_state(f"error: {type(e).__name__}: {e}")
            self.on_state("listening")

    def start(self, use_mic=True):
        if self.running:
            return
        self.running = True
        self.ep = Endpointer()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()
        if use_mic:
            import sounddevice as sd
            self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                         blocksize=FRAME * 4,
                                         callback=lambda d, n, t, s: self.feed_block(d.copy()))
            self.stream.start()
        threading.Thread(target=self.tr.load, daemon=True).start()   # warm the model now
        self.on_state("listening")

    def stop(self):
        self.running = False
        if self.stream:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass
        self.on_state("off")
